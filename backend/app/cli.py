"""命令行入口：采集目录维护与手工采集（spec DR-012）。

用法（宿主机在 backend/ 下执行，或容器内 `docker compose exec api python -m app.cli ...`）:
    python -m app.cli products seed
    python -m app.cli products list [--json]
    python -m app.cli products add <track_id> [--category CODE] [--alias NAME ...]
    python -m app.cli products disable <track_id>
    python -m app.cli products enable <track_id>
    python -m app.cli collect reviews [--track-id ID ...]
    python -m app.cli evidence normalize [--limit N]
    python -m app.cli evidence embed [--limit N]
    python -m app.cli evidence run [--limit N]
    python -m app.cli themes seed
    python -m app.cli themes list [--json]
    python -m app.cli themes classify [--limit N] [--all]
    python -m app.cli clusters generate
    python -m app.cli clusters list [--status draft] [--json]
    python -m app.cli clusters merge <source_id> <target_id>
    python -m app.cli clusters split <cluster_id> --evidence 1,2
    python -m app.cli clusters one-liners [--limit N] [--cluster-id ID]
    python -m app.cli clusters set-counter-evidence <cluster_id> --text "..."
    python -m app.cli clusters publish <id> [<id> ...] [--dry-run] [--json]
    python -m app.cli metrics compute [--json]
    python -m app.cli search seed-terms
    python -m app.cli tags extract [--limit N] [--no-llm]
    python -m app.cli users ensure-admin
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict

import httpx

from app.collector.appstore import AppStoreReviewSource
from app.collector.base import FetchError
from app.collector.config import get_collector_config
from app.db import get_engine, get_session_factory, reset_engine
from app.embedding import EmbeddingClient, create_embedding_client
from app.llm import LLMClient, create_llm_client
from app.services import catalog as catalog_service
from app.services.cluster_review import (
    ClusterReviewError,
    OperatorConfigError,
    publish_clusters,
    resolve_operator_admin,
    set_counter_evidence,
)
from app.services.clusters import (
    generate_clusters,
    generate_one_liners,
    list_clusters,
    merge_clusters,
    split_cluster,
)
from app.services.collection import collect_appstore_reviews
from app.services.evidence import embed_pending, normalize_pending
from app.services.evidence_tags import extract_evidence_tags
from app.services.metrics import compute_metrics
from app.services.products import seed_products
from app.services.search_terms import seed_intent_terms
from app.services.themes import classify_pending as classify_themes_pending
from app.services.themes import list_themes, seed_themes


def build_parser() -> argparse.ArgumentParser:
    """构建 CLI 参数解析器。"""
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="需求雷达命令行")
    sub = parser.add_subparsers(dest="command", required=True)

    products = sub.add_parser("products", help="采集目录（品类与产品）维护")
    p_sub = products.add_subparsers(dest="products_command", required=True)
    p_sub.add_parser("seed", help="从 config/products.seed.yaml 幂等导入种子目录")
    p_list = p_sub.add_parser("list", help="列出产品（含采集开关与覆盖区间）")
    p_list.add_argument("--json", action="store_true", dest="as_json")
    p_add = p_sub.add_parser("add", help="用 iTunes lookup 拉元数据并新增一款产品")
    p_add.add_argument("track_id", type=int)
    p_add.add_argument("--category", required=True, help="品类 code（必须启用）")
    p_add.add_argument("--alias", action="append", default=[])
    p_add.add_argument("--note", default=None)
    p_add.add_argument("--confirm-sparse", action="store_true", dest="confirm_sparse")
    p_add.add_argument("--no-backfill", action="store_true", dest="no_backfill")
    p_disable = p_sub.add_parser("disable", help="停用某产品的采集（不删历史）")
    p_disable.add_argument("track_id", type=int)
    p_enable = p_sub.add_parser("enable", help="重新启用某产品的采集")
    p_enable.add_argument("track_id", type=int)
    p_category = p_sub.add_parser("set-category", help="修改某产品的品类")
    p_category.add_argument("track_id", type=int)
    p_category.add_argument("category", help="品类 code（必须启用）")

    collect = sub.add_parser("collect", help="手工触发采集")
    c_sub = collect.add_subparsers(dest="collect_command", required=True)
    c_reviews = c_sub.add_parser("reviews", help="采集 App Store 评论")
    c_reviews.add_argument(
        "--track-id",
        type=int,
        action="append",
        dest="track_ids",
        default=[],
        help="只采这些产品（可重复）",
    )

    evidence = sub.add_parser("evidence", help="证据管线：清洗去重入库与向量补齐")
    e_sub = evidence.add_subparsers(dest="evidence_command", required=True)
    e_norm = e_sub.add_parser("normalize", help="把 raw_review 清洗去重写入 evidence（不调嵌入）")
    e_norm.add_argument("--limit", type=int, default=None, help="最多扫描多少条 raw_review")
    e_emb = e_sub.add_parser("embed", help="为 embedding 为空的行补向量（已有向量不重算）")
    e_emb.add_argument("--limit", type=int, default=None, help="本次最多处理多少条待嵌入行")
    e_run = e_sub.add_parser("run", help="先 normalize 再 embed")
    e_run.add_argument("--limit", type=int, default=None, help="两段各自的最多条数上限")

    themes = sub.add_parser("themes", help="主题词表与归类")
    t_sub = themes.add_subparsers(dest="themes_command", required=True)
    t_sub.add_parser("seed", help="从 config/themes.seed.yaml 幂等导入初始词表（不覆盖已存在）")
    t_list = t_sub.add_parser("list", help="列出库里的主题词表")
    t_list.add_argument("--json", action="store_true", dest="as_json")
    t_cls = t_sub.add_parser("classify", help="给待归类证据打主题标签（未命中进候选池）")
    t_cls.add_argument("--limit", type=int, default=None, help="本次最多处理多少条证据")
    t_cls.add_argument(
        "--all", action="store_true", dest="reclassify", help="无视已归类标记全量重算"
    )

    clusters = sub.add_parser("clusters", help="需求簇：归簇、合并、拆分与一句话定义候选")
    cl_sub = clusters.add_subparsers(dest="clusters_command", required=True)
    cl_sub.add_parser("generate", help="增量归簇：把未入簇的已归类证据聚成草稿簇")
    cl_list = cl_sub.add_parser("list", help="列出簇（默认全部状态）")
    cl_list.add_argument(
        "--status",
        choices=("draft", "published", "archived"),
        default=None,
        help="只列出指定状态",
    )
    cl_list.add_argument("--json", action="store_true", dest="as_json")
    cl_merge = cl_sub.add_parser("merge", help="合并两个草稿簇（source 归档，target 版本 +1）")
    cl_merge.add_argument("source_id", type=int)
    cl_merge.add_argument("target_id", type=int)
    cl_split = cl_sub.add_parser("split", help="从草稿簇拆出真子集为新草稿簇")
    cl_split.add_argument("cluster_id", type=int)
    cl_split.add_argument(
        "--evidence",
        required=True,
        help="要拆出的证据 ID，逗号分隔，如 1,2,3",
    )
    cl_one = cl_sub.add_parser("one-liners", help="为达标草稿簇生成一句话定义候选")
    cl_one.add_argument("--limit", type=int, default=None, help="本次最多处理多少个达标簇")
    cl_one.add_argument("--cluster-id", type=int, default=None, help="只处理指定簇 ID")
    cl_ce = cl_sub.add_parser("set-counter-evidence", help="为草稿簇填写/修改反证")
    cl_ce.add_argument("cluster_id", type=int)
    cl_ce.add_argument("--text", required=True, help="反证正文（去首尾空白后 ≤200 字）")
    cl_pub = cl_sub.add_parser("publish", help="按显式簇 ID 批量发布达标草稿簇")
    cl_pub.add_argument(
        "cluster_ids",
        nargs="+",
        type=int,
        metavar="CLUSTER_ID",
        help="要发布的簇 ID 列表（只发布显式列出的簇）",
    )
    cl_pub.add_argument(
        "--dry-run",
        action="store_true",
        dest="dry_run",
        help="只做门禁与状态校验，不写库、不创建管理员",
    )
    cl_pub.add_argument("--json", action="store_true", dest="as_json")

    metrics = sub.add_parser("metrics", help="指标与每日快照（DR-023）")
    m_sub = metrics.add_subparsers(dest="metrics_command", required=True)
    m_compute = m_sub.add_parser("compute", help="计算产品/簇指标并 upsert 每日快照（不调用模型）")
    m_compute.add_argument(
        "--json", action="store_true", dest="as_json", help="输出 JSON 摘要（默认即为 JSON）"
    )

    search = sub.add_parser("search", help="搜索意图词表维护")
    s_sub = search.add_subparsers(dest="search_command", required=True)
    s_sub.add_parser(
        "seed-terms",
        help="从 config/intent_terms.seed.yaml 幂等导入意图词表（不覆盖已存在行）",
    )

    logs = sub.add_parser("logs", help="每日更新日志（DR-045）")
    l_sub = logs.add_subparsers(dest="logs_command", required=True)
    l_gen = l_sub.add_parser("generate", help="生成/覆盖指定业务日更新日志并失效公共缓存")
    l_gen.add_argument("--date", default=None, help="业务日 YYYY-MM-DD，缺省今天")

    daily = sub.add_parser("daily", help="每日调度（DR-046）")
    d_sub = daily.add_subparsers(dest="daily_command", required=True)
    d_run = d_sub.add_parser("run", help="同步执行指定业务日每日流水线（缺省今天）")
    d_run.add_argument("--date", default=None, help="业务日 YYYY-MM-DD，缺省今天")
    d_run.add_argument(
        "--steps",
        default=None,
        help=(
            "只执行指定步骤（逗号分隔，调试/补跑用；未列步骤不算完成，"
            "父任务保持 running 并释放租约，可后续续跑）"
        ),
    )
    d_status = d_sub.add_parser("status", help="查看指定业务日父任务/步骤状态")
    d_status.add_argument("--date", default=None, help="业务日 YYYY-MM-DD，缺省今天")

    tags = sub.add_parser("tags", help="结构化需求标签（DR-053）")
    t_sub = tags.add_subparsers(dest="tags_command", required=True)
    t_extract = t_sub.add_parser(
        "extract", help="对已发布簇冻结成员证据做规则+LLM 抽取（写 pending）"
    )
    t_extract.add_argument("--limit", type=int, default=50, help="最多处理多少条证据")
    t_extract.add_argument("--no-llm", action="store_true", help="只跑规则预筛，不调用模型")

    users = sub.add_parser("users", help="用户与管理员维护")
    u_sub = users.add_subparsers(dest="users_command", required=True)
    u_sub.add_parser(
        "ensure-admin",
        help="按 .env 的 ADMIN_EMAIL / ADMIN_INIT_PASSWORD 幂等创建或校验启用管理员",
    )
    return parser


async def _cmd_products(args: argparse.Namespace) -> int:
    """执行 products 子命令。返回进程退出码。"""
    factory = get_session_factory()
    cmd = args.products_command
    if cmd == "seed":
        async with factory() as session:
            summary = await seed_products(session)
        print(json.dumps(asdict(summary), ensure_ascii=False))
        return 0
    if cmd == "list":
        async with factory() as session:
            first = await catalog_service.list_catalog(session, page=1, size=100)
            all_items = list(first.items)
            for page in range(2, first.total_pages + 1):
                page_data = await catalog_service.list_catalog(session, page=page, size=100)
                all_items.extend(page_data.items)
        if args.as_json:
            print(
                json.dumps(
                    [item.model_dump(mode="json") for item in all_items],
                    ensure_ascii=False,
                )
            )
        else:
            for item in all_items:
                cov = f"{item.coverage_start or '-'}~{item.coverage_end or '-'}"
                flag = "ON " if item.collect_enabled else "OFF"
                print(
                    f"{item.id:>4} {item.track_id:<12} {flag} "
                    f"{item.category_code or '-':<18} {item.name} "
                    f"[{cov}] {item.last_collect_status}"
                )
        return 0
    if cmd == "add":
        async with factory() as session:
            result = await catalog_service.add_catalog_product(
                session,
                track_id=args.track_id,
                category_code=args.category,
                aliases=args.alias or None,
                note=args.note,
                confirm_sparse=args.confirm_sparse,
                actor_id=None,
                actor_role="cli",
                path="cli:products add",
                trigger_backfill=not args.no_backfill,
            )
            product_id = result.product.id
            task_id = result.backfill_task_id
        if task_id is not None:
            await catalog_service.run_catalog_backfill(product_id, task_id)
            async with factory() as session:
                refreshed = await catalog_service.product_by_track(session, args.track_id)
                result = result.model_copy(
                    update={"product": await catalog_service.catalog_item(session, refreshed)}
                )
        print(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, default=str))
        return 0
    if cmd == "set-category":
        async with factory() as session:
            product = await catalog_service.product_by_track(session, args.track_id)
            item = await catalog_service.update_catalog_product(
                session,
                product_id=int(product.id),
                category_code=args.category,
                actor_id=None,
                actor_role="cli",
                path="cli:products set-category",
            )
        print(item.model_dump_json())
        return 0
    # disable / enable
    async with factory() as session:
        product = await catalog_service.product_by_track(session, args.track_id)
        item = await catalog_service.update_catalog_product(
            session,
            product_id=int(product.id),
            collect_enabled=(cmd == "enable"),
            actor_id=None,
            actor_role="cli",
            path=f"cli:products {cmd}",
        )
    print(item.model_dump_json())
    return 0


async def _cmd_collect(args: argparse.Namespace) -> int:
    """执行 collect reviews：跑一次采集并打印摘要。status=degraded 时退出码 1。"""
    appstore = get_collector_config().appstore
    source = AppStoreReviewSource(appstore)
    async with httpx.AsyncClient(timeout=appstore.request_timeout_seconds) as client:
        async with get_session_factory()() as session:
            summary = await collect_appstore_reviews(
                session, source, client=client, only_track_ids=args.track_ids or None
            )
    print(
        json.dumps(
            {
                "task_run_id": summary.task_run_id,
                "status": summary.status,
                "run_date": summary.run_date.isoformat(),
                "added_count": summary.added_count,
                "failed_pages": summary.failed_pages,
                "products_total": summary.products_total,
                "products_partial": summary.products_partial,
                "products_failed": summary.products_failed,
            },
            ensure_ascii=False,
        )
    )
    return 0 if summary.status in ("success", "partial") else 1


def create_embedder() -> EmbeddingClient:
    """构造默认嵌入客户端（测试用 monkeypatch 替换本函数）。"""
    return create_embedding_client()


async def _cmd_evidence(args: argparse.Namespace) -> int:
    """执行 evidence normalize / embed / run，打印 JSON 摘要；embed degraded 时返回退出码 1。"""
    cmd = args.evidence_command
    factory = get_session_factory()
    payload: dict[str, object] = {}
    exit_code = 0
    if cmd in ("normalize", "run"):
        async with factory() as session:
            norm = await normalize_pending(session, limit=args.limit)
        payload.update(asdict(norm))
    if cmd in ("embed", "run"):
        embedder = create_embedder()
        try:
            async with factory() as session:
                emb = await embed_pending(session, embedder, limit=args.limit)
        finally:
            await embedder.aclose()
        payload["embed"] = asdict(emb)
        if emb.status != "success":
            exit_code = 1
    print(json.dumps(payload, ensure_ascii=False))
    return exit_code


async def _cmd_themes(args: argparse.Namespace) -> int:
    """执行 themes seed / list / classify，打印 JSON 摘要；classify 失败返回退出码 1。"""
    factory = get_session_factory()
    cmd = args.themes_command
    if cmd == "seed":
        async with factory() as session:
            seed_summary = await seed_themes(session)
        print(json.dumps(asdict(seed_summary), ensure_ascii=False))
        return 0
    if cmd == "list":
        async with factory() as session:
            views = await list_themes(session)
        if args.as_json:
            print(json.dumps([asdict(v) for v in views], ensure_ascii=False))
        else:
            for v in views:
                flag = "ON " if v.is_active else "OFF"
                print(
                    f"{v.id:>3} {v.code:<18} {flag} p={v.priority:<3} "
                    f"{v.name}  kw={len(v.keywords)} re={len(v.regex_patterns)}"
                )
        return 0
    try:
        async with factory() as session:
            cls_summary = await classify_themes_pending(
                session, limit=args.limit, reclassify=args.reclassify
            )
    except Exception as exc:  # noqa: BLE001 - CLI 统一兜底为非零退出码
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(asdict(cls_summary), ensure_ascii=False))
    return 0 if cls_summary.status == "success" else 1


def create_cluster_llm() -> LLMClient:
    """构造默认大模型客户端（测试用 monkeypatch 替换本函数）。"""
    return create_llm_client()


def _parse_evidence_ids(raw: str) -> list[int]:
    """解析 `--evidence 1,2,3`；空段/非整数由 ValueError 统一报业务错误退出码 2。"""
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    if not parts:
        raise ValueError("--evidence 不能为空")
    try:
        return [int(part) for part in parts]
    except ValueError as exc:
        raise ValueError(f"--evidence 必须是逗号分隔的整数: {raw!r}") from exc


async def _cmd_clusters(args: argparse.Namespace) -> int:
    """执行 clusters generate / list / merge / split / one-liners。"""
    factory = get_session_factory()
    cmd = args.clusters_command
    if cmd == "generate":
        try:
            async with factory() as session:
                summary = await generate_clusters(session)
        except Exception as exc:  # noqa: BLE001 - CLI 统一兜底为非零退出码
            print(f"错误: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(asdict(summary), ensure_ascii=False))
        return 0 if summary.status == "success" else 1
    if cmd == "list":
        async with factory() as session:
            views = await list_clusters(session, status=args.status)
        if args.as_json:
            print(json.dumps([asdict(v) for v in views], ensure_ascii=False, default=str))
        else:
            for v in views:
                print(
                    f"{v.id:>4} {v.status:<9} v{v.version:<3} "
                    f"{v.theme_name or '-':<10} {v.category_name or '-':<8} "
                    f"ev={v.evidence_count:<4} prod={v.product_count:<3} {v.title}"
                )
        return 0
    if cmd == "merge":
        async with factory() as session:
            merge_summary = await merge_clusters(session, args.source_id, args.target_id)
        print(json.dumps(asdict(merge_summary), ensure_ascii=False))
        return 0
    if cmd == "split":
        evidence_ids = _parse_evidence_ids(args.evidence)
        async with factory() as session:
            split_summary = await split_cluster(session, args.cluster_id, evidence_ids)
        print(json.dumps(asdict(split_summary), ensure_ascii=False))
        return 0
    if cmd == "set-counter-evidence":
        try:
            async with factory() as session:
                counter_summary = await set_counter_evidence(session, args.cluster_id, args.text)
        except ClusterReviewError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 2
        except Exception as exc:  # noqa: BLE001 - CLI 统一兜底为非零退出码
            print(f"错误: {exc}", file=sys.stderr)
            return 1
        if counter_summary.changed:
            print(
                f"反证已写入簇 {counter_summary.cluster_id}"
                f"（{counter_summary.chars} 字，任务记录 #{counter_summary.task_run_id}）"
            )
        else:
            print(f"反证内容未变化（簇 {counter_summary.cluster_id}，{counter_summary.chars} 字）")
        return 0
    if cmd == "publish":
        try:
            async with factory() as session:
                publish_summary = await publish_clusters(
                    session, args.cluster_ids, dry_run=args.dry_run
                )
        except ClusterReviewError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 2
        except Exception as exc:  # noqa: BLE001 - CLI 统一兜底为非零退出码
            print(f"错误: {exc}", file=sys.stderr)
            return 1
        if args.as_json:
            print(json.dumps(asdict(publish_summary), ensure_ascii=False, default=str))
        elif publish_summary.published:
            verb = "可发布" if publish_summary.dry_run else "已发布"
            listing = ", ".join(f"{item.id}(v{item.version})" for item in publish_summary.published)
            print(f"{verb} {len(publish_summary.published)} 个簇：{listing}")
        if publish_summary.blocked:
            for blocked_item in publish_summary.blocked:
                reasons = "；".join(blocked_item.reasons)
                print(
                    f"簇 {blocked_item.cluster_id} 校验未通过：{reasons}",
                    file=sys.stderr,
                )
            return 2
        return 0
    try:
        llm = create_cluster_llm()
    except ValueError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    try:
        async with factory() as session:
            one_summary = await generate_one_liners(
                session,
                llm=llm,
                limit=args.limit,
                cluster_ids=[args.cluster_id] if args.cluster_id is not None else None,
            )
    except Exception as exc:  # noqa: BLE001 - CLI 统一兜底为非零退出码
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    finally:
        await llm.aclose()
    print(json.dumps(asdict(one_summary), ensure_ascii=False))
    return 0 if one_summary.status == "success" else 1


async def _cmd_metrics(args: argparse.Namespace) -> int:
    """执行 metrics compute：成功打印 JSON 摘要并退出 0，失败退出 1。"""
    factory = get_session_factory()
    if args.metrics_command == "compute":
        try:
            async with factory() as session:
                summary = await compute_metrics(session)
        except Exception as exc:  # noqa: BLE001 - CLI 统一兜底为非零退出码
            print(f"错误: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(asdict(summary), ensure_ascii=False, default=str))
        return 0 if summary.status == "success" else 1
    return 1


async def _cmd_search(args: argparse.Namespace) -> int:
    """执行 search 子命令：幂等灌入意图词表并输出计数 JSON。"""
    factory = get_session_factory()
    if args.search_command == "seed-terms":
        async with factory() as session:
            summary = await seed_intent_terms(session)
        print(json.dumps(asdict(summary), ensure_ascii=False))
        return 0
    return 1


async def _cmd_users(args: argparse.Namespace) -> int:
    """执行 users 子命令：按 .env 的初始管理员配置幂等创建/校验启用管理员。"""
    factory = get_session_factory()
    if args.users_command == "ensure-admin":
        try:
            async with factory() as session:
                admin = await resolve_operator_admin(session)
                await session.commit()
        except OperatorConfigError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 1
        except ClusterReviewError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 2
        print(json.dumps({"user_id": admin.id, "role": admin.role}, ensure_ascii=False))
        return 0
    return 1


async def _cmd_logs(args: argparse.Namespace) -> int:
    """执行 logs generate，打印更新日志 JSON；非法日期返回退出码 2。"""
    from app.services.update_log import UpdateLogInputError, parse_log_date, write_daily_update_log

    try:
        target_date = parse_log_date(args.date)
    except UpdateLogInputError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    async with get_session_factory()() as session:
        item = await write_daily_update_log(session, target_date, invalidate=True)
    from app.audit import write_audit_event
    from app.auth_config import get_auth_config

    write_audit_event(
        "update_log_generated",
        result="success",
        user_id=None,
        role="cli",
        method="CLI",
        path="cli:logs generate",
        reason=(
            f"log_date={item.log_date.isoformat()};new_clusters={item.new_clusters};"
            f"published_clusters={item.published_clusters}"
        ),
        config=get_auth_config(),
    )
    print(json.dumps(item.model_dump(mode="json"), ensure_ascii=False))
    return 0


async def _cmd_daily(args: argparse.Namespace) -> int:
    """执行 daily run/status；失败返回退出码 1，非法日期/参数返回 2。"""
    from app.services.daily_pipeline import load_daily_status, run_daily_manual
    from app.services.update_log import UpdateLogInputError, parse_log_date

    try:
        target_date = parse_log_date(args.date)
    except UpdateLogInputError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    async with get_session_factory()() as session:
        if args.daily_command == "status":
            state = await load_daily_status(session, target_date)
            print(json.dumps(state, ensure_ascii=False, default=str))
            return 0 if state is not None else 1
        if args.daily_command != "run":
            return 2
        selected = None
        if args.steps:
            from app.daily_config import get_daily_config

            allowed = list(get_daily_config().steps)
            selected = []
            for part in args.steps.split(","):
                name = part.strip()
                if not name:
                    continue
                if name not in allowed:
                    print(f"错误: 未知每日步骤 {name}；可选: {', '.join(allowed)}", file=sys.stderr)
                    return 2
                if name not in selected:
                    selected.append(name)
            if not selected:
                print("错误: --steps 不能为空", file=sys.stderr)
                return 2
        summary = await run_daily_manual(session, target_date, only_steps=selected)
    print(json.dumps(asdict(summary), ensure_ascii=False, default=str))
    # skipped（已完成/正被其它执行器持有）不算失败；只有 failed 返回 1。
    return 1 if summary.status == "failed" else 0


async def _cmd_tags(args: argparse.Namespace) -> int:
    """执行 tags extract：规则预筛 + 离线 LLM；无模型配置时仍跑规则。"""
    factory = get_session_factory()
    if args.tags_command != "extract":
        return 1
    if args.limit < 1 or args.limit > 1000:
        print("错误: --limit 必须在 1–1000 之间", file=sys.stderr)
        return 2
    llm: LLMClient | None = None
    if not args.no_llm:
        try:
            llm = create_cluster_llm()
        except ValueError as exc:
            print(f"提示: 未配置模型，仅跑规则预筛（{exc}）", file=sys.stderr)
    try:
        async with factory() as session:
            summary = await extract_evidence_tags(session, llm=llm, limit=args.limit)
    finally:
        if llm is not None:
            await llm.aclose()
    print(json.dumps(asdict(summary), ensure_ascii=False))
    return 0 if summary.status == "success" else 1


async def _dispatch(args: argparse.Namespace) -> int:
    """按子命令分发，结束时释放数据库引擎。"""
    try:
        if args.command == "products":
            return await _cmd_products(args)
        if args.command == "evidence":
            return await _cmd_evidence(args)
        if args.command == "themes":
            return await _cmd_themes(args)
        if args.command == "clusters":
            return await _cmd_clusters(args)
        if args.command == "metrics":
            return await _cmd_metrics(args)
        if args.command == "search":
            return await _cmd_search(args)
        if args.command == "users":
            return await _cmd_users(args)
        if args.command == "logs":
            return await _cmd_logs(args)
        if args.command == "daily":
            return await _cmd_daily(args)
        if args.command == "tags":
            return await _cmd_tags(args)
        return await _cmd_collect(args)
    finally:
        await get_engine().dispose()
        reset_engine()


def main(argv: list[str] | None = None) -> int:
    """CLI 主入口：解析参数并执行，返回退出码。"""
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(_dispatch(args))
    except (FetchError, LookupError, ValueError, catalog_service.CatalogError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
