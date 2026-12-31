"""需求簇生成、合并、拆分与一句话定义候选服务（DR-022）。

- `generate_clusters`：种子锚定贪心把待归簇证据聚成 `status='draft'`、`version=0` 的草稿簇；
- `merge_clusters` / `split_cluster`：仅草稿簇、同品类同主题的合并与拆分，变更版本号并重算统计；
- `list_clusters`：CLI / 后续后台复用的只读列表；前台只能走 `list_published_clusters`；
- `generate_one_liners`：为达到发布门槛的草稿簇调用模型生成一句话候选，引用校验失败重试 1 次，
  仍失败保持 `one_liner=NULL`，不阻塞归簇。
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.llm import LLMClient, append_trace_line, create_llm_client
from app.models.catalog import Category, Evidence
from app.models.tasks import TaskRun
from app.models.theme import Cluster, ClusterEvidence, Theme
from app.paths import find_prompt_file, resolve_runtime_path
from app.pipeline.cluster_config import ClusterConfig, get_cluster_config
from app.pipeline.clustering import (
    EvidencePoint,
    assign_clusters,
    build_rule_title,
)
from app.pipeline.one_liner import (
    OneLinerValidationError,
    build_evidence_snippets,
    format_evidence_block,
    parse_one_liner_response,
    render_one_liner_prompt,
)
from app.repositories.clusters import (
    fetch_pair_edges,
    fetch_pending_evidences,
    get_pipeline_counts,
)

logger = logging.getLogger(__name__)

TASK_CLUSTER_GENERATE = "cluster_generate"
SOURCE_CLUSTER_ENGINE = "cluster_engine"
TASK_CLUSTER_ONE_LINERS = "cluster_one_liners"
SOURCE_LLM = "llm"

PROMPT_VERSION = "v1"
PROMPT_FILENAME = "cluster_one_liner.md"
CLUSTER_STATUSES = ("draft", "published", "archived")


@dataclass(slots=True)
class GenerateSummary:
    """一次 `generate_clusters` 的结果摘要。"""

    task_run_id: int
    status: str
    scanned: int
    eligible: int
    already_clustered: int
    skipped_no_theme: int
    skipped_no_embedding: int
    skipped_no_category: int
    groups: int
    edges: int
    created_clusters: int
    assigned_evidence: int


@dataclass(slots=True)
class ClusterView:
    """簇的只读列表视图（CLI 输出与后续后台共用）。"""

    id: int
    title: str
    one_liner: str | None
    category_id: int | None
    category_code: str | None
    category_name: str | None
    theme_id: int | None
    theme_code: str | None
    theme_name: str | None
    status: str
    version: int
    evidence_count: int
    product_count: int
    coverage_start: date | None
    coverage_end: date | None


@dataclass(slots=True)
class MergeSummary:
    """一次 `merge_clusters` 的结果摘要。"""

    source_id: int
    target_id: int
    source_status: str
    target_status: str
    target_version: int
    target_evidence_count: int
    target_product_count: int
    moved_evidence: int
    deduplicated_evidence: int


@dataclass(slots=True)
class SplitSummary:
    """一次 `split_cluster` 的结果摘要。"""

    cluster_id: int
    new_cluster_id: int
    cluster_status: str
    cluster_version: int
    new_cluster_version: int
    moved_evidence: int
    remaining_evidence: int


@dataclass(slots=True)
class OneLinerSummary:
    """一次 `generate_one_liners` 的结果摘要。"""

    task_run_id: int
    status: str
    selected: int
    generated: int
    failed: int
    attempts: int
    validation_failures: int
    llm_errors: int


async def _rule_title_for_evidence(
    session: AsyncSession,
    *,
    theme_id: int | None,
    category_id: int | None,
    anchor_evidence_id: int | None,
    anchor_summary: str | None = None,
) -> str:
    """按「主题名｜品类名｜锚点摘要前 20 字」拼规则标题（缺失时用占位文本）。"""
    theme_name = (
        await session.scalar(select(Theme.name).where(Theme.id == theme_id))
        if theme_id is not None
        else None
    )
    category_name = (
        await session.scalar(select(Category.name).where(Category.id == category_id))
        if category_id is not None
        else None
    )
    summary = anchor_summary
    if summary is None and anchor_evidence_id is not None:
        summary = await session.scalar(
            select(Evidence.summary_60).where(Evidence.id == anchor_evidence_id)
        )
    return build_rule_title(theme_name or "未分类主题", category_name or "未分类品类", summary)


async def _refresh_cluster_stats(
    session: AsyncSession,
    cluster: Cluster,
    *,
    recompute_title: bool,
) -> int:
    """按 `cluster_evidence` 重算簇的统计字段；返回当前最小证据 ID（无成员返回 0）。"""
    row = (
        await session.execute(
            select(
                func.count(ClusterEvidence.evidence_id),
                func.count(func.distinct(Evidence.product_id)),
                func.min(Evidence.review_date),
                func.max(Evidence.review_date),
                func.min(Evidence.id),
            )
            .join(Evidence, Evidence.id == ClusterEvidence.evidence_id)
            .where(ClusterEvidence.cluster_id == cluster.id)
        )
    ).one()
    cluster.evidence_count = int(row[0] or 0)
    cluster.product_count = int(row[1] or 0)
    cluster.coverage_start = row[2]
    cluster.coverage_end = row[3]
    anchor_id = int(row[4]) if row[4] is not None else None
    cluster.updated_at = datetime.now(UTC)
    if recompute_title and anchor_id is not None:
        cluster.title = await _rule_title_for_evidence(
            session,
            theme_id=cluster.theme_id,
            category_id=cluster.category_id,
            anchor_evidence_id=anchor_id,
        )
    return anchor_id or 0


async def generate_clusters(
    session: AsyncSession,
    *,
    min_similarity: float | None = None,
    config: ClusterConfig | None = None,
    trace_id: str | None = None,
) -> GenerateSummary:
    """增量归簇：把尚未入簇的已归类证据聚成草稿态需求簇（整批单事务）。

    参数:
        session: 异步会话（函数结束 commit；异常回滚并把 task_run 标 failed）。
        min_similarity: 显式覆盖阈值（测试用）；默认取 `config/cluster.yaml`。
        config: 显式注入配置（测试用）。
    返回:
        GenerateSummary。
    异常:
        Exception: 处理失败时记 task_run=failed 后原样上抛。
    """
    cfg = config or get_cluster_config()
    threshold = cfg.similarity_threshold if min_similarity is None else float(min_similarity)
    if not 0.0 <= threshold <= 1.0:
        raise ValueError(f"min_similarity 必须在 0..1 之间，收到 {threshold}")

    run = TaskRun(
        task_name=TASK_CLUSTER_GENERATE,
        source=SOURCE_CLUSTER_ENGINE,
        trace_id=trace_id,
        status="running",
    )
    session.add(run)
    await session.commit()
    run_id = int(run.id)

    try:
        counts = await get_pipeline_counts(session)
        rows = await fetch_pending_evidences(session)
        by_id = {row.evidence_id: row for row in rows}
        groups = len({(row.category_id, row.theme_id) for row in rows})
        edges = await fetch_pair_edges(session, threshold) if rows else []
        plans = assign_clusters(
            [EvidencePoint(row.evidence_id) for row in rows],
            edges,
            threshold,
        )

        created_clusters: list[Cluster] = []
        for plan in plans:
            members = [by_id[i] for i in plan.member_ids]
            anchor = by_id[plan.anchor_evidence_id]
            title = build_rule_title(
                anchor.theme_name,
                anchor.category_name,
                anchor.summary_60,
            )
            cluster = Cluster(
                title=title,
                one_liner=None,
                category_id=anchor.category_id,
                theme_id=anchor.theme_id,
                status="draft",
                version=0,
                evidence_count=len(members),
                product_count=len({m.product_id for m in members}),
                coverage_start=min(m.review_date for m in members),
                coverage_end=max(m.review_date for m in members),
            )
            created_clusters.append(cluster)
        session.add_all(created_clusters)
        await session.flush()

        cluster_evidence_rows: list[ClusterEvidence] = []
        for cluster, plan in zip(created_clusters, plans, strict=True):
            cluster_evidence_rows.extend(
                ClusterEvidence(cluster_id=int(cluster.id), evidence_id=evidence_id)
                for evidence_id in plan.member_ids
            )
        session.add_all(cluster_evidence_rows)
        await session.commit()
        created_count = len(created_clusters)
        assigned_count = len(cluster_evidence_rows)
    except Exception as exc:
        await session.rollback()
        logger.warning("generate_clusters failed: %s", exc)
        failed_run = await session.get(TaskRun, run_id)
        if failed_run is not None:
            failed_run.status = "failed"
            failed_run.finished_at = datetime.now(UTC)
            failed_run.error_message = f"interrupted: {exc!r}"[:2000]
            await session.commit()
        raise

    detail = {
        "scanned": counts.total,
        "eligible": counts.eligible,
        "already_clustered": counts.already_clustered,
        "skipped_no_theme": counts.skipped_no_theme,
        "skipped_no_embedding": counts.skipped_no_embedding,
        "skipped_no_category": counts.skipped_no_category,
        "groups": groups,
        "edges": len(edges),
        "created_clusters": created_count,
        "assigned_evidence": assigned_count,
        "threshold": threshold,
    }
    finished = await session.get(TaskRun, run_id)
    if finished is not None:
        finished.status = "success"
        finished.finished_at = datetime.now(UTC)
        finished.added_count = created_count
        finished.error_message = json.dumps(detail, ensure_ascii=False)
        await session.commit()

    return GenerateSummary(
        task_run_id=run_id,
        status="success",
        scanned=counts.total,
        eligible=counts.eligible,
        already_clustered=counts.already_clustered,
        skipped_no_theme=counts.skipped_no_theme,
        skipped_no_embedding=counts.skipped_no_embedding,
        skipped_no_category=counts.skipped_no_category,
        groups=groups,
        edges=len(edges),
        created_clusters=created_count,
        assigned_evidence=assigned_count,
    )


async def merge_clusters(
    session: AsyncSession,
    source_id: int,
    target_id: int,
) -> MergeSummary:
    """合并两个草稿簇：`source` 证据并入 `target`，`source` 归档，`target` 版本 +1。

    规则：两个簇都必须是 `draft`，且同品类、同主题；合并后清空 `target.one_liner`
    （成员已变化，旧候选作废，可重跑 `clusters one-liners` 重新生成）。

    异常:
        LookupError: 有簇不存在。
        ValueError: 同 ID / 非草稿 / 跨品类跨主题。
    """
    if int(source_id) == int(target_id):
        raise ValueError("source_id 与 target_id 不能相同")
    try:
        rows = (
            (
                await session.execute(
                    select(Cluster)
                    .where(Cluster.id.in_([source_id, target_id]))
                    .order_by(Cluster.id.asc())
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        by_id = {int(row.id): row for row in rows}
        missing = [cid for cid in (source_id, target_id) if int(cid) not in by_id]
        if missing:
            raise LookupError(f"簇不存在: {missing}")
        source = by_id[int(source_id)]
        target = by_id[int(target_id)]
        if source.status != "draft" or target.status != "draft":
            raise ValueError(
                f"只允许合并草稿簇，当前 source={source.status}, target={target.status}"
            )
        if (
            source.category_id is None
            or source.theme_id is None
            or source.category_id != target.category_id
            or source.theme_id != target.theme_id
        ):
            raise ValueError("只允许合并同品类、同主题的草稿簇")

        source_ids = list(
            (
                await session.execute(
                    select(ClusterEvidence.evidence_id)
                    .where(ClusterEvidence.cluster_id == source.id)
                    .order_by(ClusterEvidence.evidence_id.asc())
                )
            )
            .scalars()
            .all()
        )
        target_ids = set(
            (
                await session.execute(
                    select(ClusterEvidence.evidence_id).where(
                        ClusterEvidence.cluster_id == target.id
                    )
                )
            )
            .scalars()
            .all()
        )
        added_ids = [eid for eid in source_ids if int(eid) not in target_ids]
        if added_ids:
            await session.execute(
                pg_insert(ClusterEvidence)
                .values(
                    [{"cluster_id": int(target.id), "evidence_id": int(eid)} for eid in added_ids]
                )
                .on_conflict_do_nothing(index_elements=["cluster_id", "evidence_id"])
            )
        await session.execute(
            delete(ClusterEvidence).where(ClusterEvidence.cluster_id == source.id)
        )
        now = datetime.now(UTC)
        source.status = "archived"
        source.one_liner = None
        source.updated_at = now
        target.version = int(target.version) + 1
        target.one_liner = None
        target.updated_at = now
        await session.flush()
        await _refresh_cluster_stats(session, target, recompute_title=True)
        await _refresh_cluster_stats(session, source, recompute_title=False)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    return MergeSummary(
        source_id=int(source.id),
        target_id=int(target.id),
        source_status=source.status,
        target_status=target.status,
        target_version=int(target.version),
        target_evidence_count=int(target.evidence_count or 0),
        target_product_count=int(target.product_count or 0),
        moved_evidence=len(source_ids),
        deduplicated_evidence=len(source_ids) - len(added_ids),
    )


async def split_cluster(
    session: AsyncSession,
    cluster_id: int,
    evidence_ids: Sequence[int],
) -> SplitSummary:
    """从草稿簇拆出非空真子集为新草稿簇；原簇版本 +1、清空旧 one_liner、重算统计。

    异常:
        LookupError: 簇不存在。
        ValueError: 非草稿 / 证据 ID 为空 / 含非本簇成员 / 不是真子集。
    """
    if not evidence_ids:
        raise ValueError("evidence_ids 不能为空")
    requested = {int(eid) for eid in evidence_ids}
    try:
        cluster = (
            await session.execute(select(Cluster).where(Cluster.id == cluster_id).with_for_update())
        ).scalar_one_or_none()
        if cluster is None:
            raise LookupError(f"簇不存在: {cluster_id}")
        if cluster.status != "draft":
            raise ValueError(f"只允许拆分草稿簇，当前 status={cluster.status}")

        member_ids = set(
            (
                await session.execute(
                    select(ClusterEvidence.evidence_id).where(
                        ClusterEvidence.cluster_id == cluster.id
                    )
                )
            )
            .scalars()
            .all()
        )
        unknown = sorted(requested - member_ids)
        if unknown:
            raise ValueError(f"证据不属于该簇: {unknown}")
        if requested == member_ids:
            raise ValueError("拆出的证据必须是非空真子集，不能等于整个簇")

        anchor_id = min(requested)
        new_title = await _rule_title_for_evidence(
            session,
            theme_id=cluster.theme_id,
            category_id=cluster.category_id,
            anchor_evidence_id=anchor_id,
        )
        now = datetime.now(UTC)
        new_cluster = Cluster(
            title=new_title,
            one_liner=None,
            category_id=cluster.category_id,
            theme_id=cluster.theme_id,
            status="draft",
            version=0,
            evidence_count=len(requested),
            product_count=0,
            updated_at=now,
        )
        session.add(new_cluster)
        await session.flush()
        await session.execute(
            pg_insert(ClusterEvidence)
            .values(
                [
                    {"cluster_id": int(new_cluster.id), "evidence_id": int(eid)}
                    for eid in sorted(requested)
                ]
            )
            .on_conflict_do_nothing(index_elements=["cluster_id", "evidence_id"])
        )
        await session.execute(
            delete(ClusterEvidence).where(
                ClusterEvidence.cluster_id == cluster.id,
                ClusterEvidence.evidence_id.in_(sorted(requested)),
            )
        )
        cluster.version = int(cluster.version) + 1
        cluster.one_liner = None
        cluster.updated_at = now
        await session.flush()
        await _refresh_cluster_stats(session, new_cluster, recompute_title=True)
        remaining = await _refresh_cluster_stats(session, cluster, recompute_title=True)
        if remaining == 0:
            cluster.status = "archived"
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    return SplitSummary(
        cluster_id=int(cluster.id),
        new_cluster_id=int(new_cluster.id),
        cluster_status=cluster.status,
        cluster_version=int(cluster.version),
        new_cluster_version=int(new_cluster.version),
        moved_evidence=len(requested),
        remaining_evidence=int(cluster.evidence_count or 0),
    )


async def list_clusters(
    session: AsyncSession,
    *,
    status: str | None = None,
) -> list[ClusterView]:
    """列出簇与元信息（按 ID 升序）；`status` 仅接受 draft / published / archived。"""
    if status is not None and status not in CLUSTER_STATUSES:
        raise ValueError(f"非法 status={status!r}，可选: {', '.join(CLUSTER_STATUSES)}")
    stmt = (
        select(
            Cluster,
            Category.code,
            Category.name,
            Theme.code,
            Theme.name,
        )
        .outerjoin(Category, Category.id == Cluster.category_id)
        .outerjoin(Theme, Theme.id == Cluster.theme_id)
        .order_by(Cluster.id.asc())
    )
    if status is not None:
        stmt = stmt.where(Cluster.status == status)
    rows = (await session.execute(stmt)).all()
    return [
        ClusterView(
            id=int(c.id),
            title=c.title,
            one_liner=c.one_liner,
            category_id=int(c.category_id) if c.category_id is not None else None,
            category_code=cat_code,
            category_name=cat_name,
            theme_id=int(c.theme_id) if c.theme_id is not None else None,
            theme_code=theme_code,
            theme_name=theme_name,
            status=c.status,
            version=int(c.version),
            evidence_count=int(c.evidence_count or 0),
            product_count=int(c.product_count or 0),
            coverage_start=c.coverage_start,
            coverage_end=c.coverage_end,
        )
        for c, cat_code, cat_name, theme_code, theme_name in rows
    ]


async def generate_one_liners(
    session: AsyncSession,
    *,
    llm: LLMClient | None = None,
    limit: int | None = None,
    cluster_ids: Sequence[int] | None = None,
    config: ClusterConfig | None = None,
    trace_path: Path | None = None,
) -> OneLinerSummary:
    """为达发布门槛且 `one_liner IS NULL` 的草稿簇生成一句话定义候选。

    只发送前若干条 `summary_60`（≤8 条、总长 ≤ 配置上限）；输出经 JSON/长度/HTML/
    引用成员校验，失败重试 `llm_max_retries` 次（默认 1），仍失败保持 NULL。
    每次模型调用尝试写一行 JSONL 观测日志。

    参数:
        session: 异步会话。
        llm: 可注入的客户端（测试用）；未传则按 `.env` 构造并在结束时关闭。
        limit: 本次最多处理多少个达标簇。
        cluster_ids: 只处理这些簇 ID（可选）。
        config: 显式配置（测试用）。
        trace_path: 显式观测日志路径（测试用）；默认按 `config.yaml` 解析。
    异常:
        Exception: 非预期数据库/代码错误时把 task_run 标 failed 后上抛；LLM 错误不抛出。
    """
    cfg = config or get_cluster_config()
    settings = get_settings()
    template = find_prompt_file(PROMPT_FILENAME).read_text(encoding="utf-8")
    trace_file = trace_path or resolve_runtime_path(cfg.llm_trace_path)
    owns_llm = llm is None
    client = llm or create_llm_client(settings, cfg)

    run = TaskRun(task_name=TASK_CLUSTER_ONE_LINERS, source=SOURCE_LLM, status="running")
    session.add(run)
    await session.commit()
    run_id = int(run.id)

    selected = generated = failed = attempts = validation_failures = llm_errors = 0
    try:
        stmt = (
            select(Cluster, Theme.name, Category.name)
            .outerjoin(Theme, Theme.id == Cluster.theme_id)
            .outerjoin(Category, Category.id == Cluster.category_id)
            .where(
                Cluster.status == "draft",
                Cluster.one_liner.is_(None),
                Cluster.evidence_count >= cfg.one_liner_min_evidence,
                Cluster.product_count >= cfg.one_liner_min_products,
            )
            .order_by(Cluster.id.asc())
        )
        if cluster_ids is not None:
            stmt = stmt.where(Cluster.id.in_([int(cid) for cid in cluster_ids]))
        if limit is not None:
            stmt = stmt.limit(limit)
        targets = (await session.execute(stmt)).all()
        selected = len(targets)
        max_attempts = 1 + cfg.llm_max_retries

        for cluster, theme_name, category_name in targets:
            member_rows = (
                await session.execute(
                    select(Evidence.id, Evidence.summary_60)
                    .join(ClusterEvidence, ClusterEvidence.evidence_id == Evidence.id)
                    .where(ClusterEvidence.cluster_id == cluster.id)
                    .order_by(Evidence.id.asc())
                )
            ).all()
            allowed_ids = [int(r[0]) for r in member_rows]
            snippets = build_evidence_snippets(
                [(int(r[0]), r[1]) for r in member_rows],
                max_evidence=cfg.one_liner_max_evidence,
                max_input_chars=cfg.one_liner_max_input_chars,
            )
            trace_id = uuid.uuid4().hex
            if not snippets:
                failed += 1
                append_trace_line(
                    trace_file,
                    {
                        "ts": datetime.now(UTC).isoformat(),
                        "trace_id": trace_id,
                        "task": TASK_CLUSTER_ONE_LINERS,
                        "model": settings.llm_model_fast,
                        "prompt_version": PROMPT_VERSION,
                        "cluster_id": int(cluster.id),
                        "input_tokens": None,
                        "output": None,
                        "latency_ms": 0,
                        "citation_ok": False,
                        "attempt": 0,
                        "error": "validation:no_evidence_summaries",
                    },
                )
                continue

            prompt = render_one_liner_prompt(
                template,
                theme=theme_name or "未分类主题",
                category=category_name or "未分类品类",
                evidence_block=format_evidence_block(snippets),
                max_chars=cfg.one_liner_max_chars,
            )
            messages = [{"role": "user", "content": prompt}]
            succeeded = False
            for attempt in range(1, max_attempts + 1):
                attempts += 1
                started = time.perf_counter()
                try:
                    raw = await client.chat(
                        messages,
                        model=settings.llm_model_fast,
                        temperature=settings.llm_temperature,
                    )
                except Exception as exc:  # noqa: BLE001 - 模型失败必须降级为留空
                    latency_ms = int((time.perf_counter() - started) * 1000)
                    llm_errors += 1
                    append_trace_line(
                        trace_file,
                        {
                            "ts": datetime.now(UTC).isoformat(),
                            "trace_id": trace_id,
                            "task": TASK_CLUSTER_ONE_LINERS,
                            "model": settings.llm_model_fast,
                            "prompt_version": PROMPT_VERSION,
                            "cluster_id": int(cluster.id),
                            "input_tokens": None,
                            "output": None,
                            "latency_ms": latency_ms,
                            "citation_ok": False,
                            "attempt": attempt,
                            "error": f"llm_error:{type(exc).__name__}: {str(exc)[:200]}",
                        },
                    )
                    logger.warning(
                        "one_liner llm failed for cluster %s: %s", cluster.id, type(exc).__name__
                    )
                    break
                latency_ms = int((time.perf_counter() - started) * 1000)
                try:
                    candidate = parse_one_liner_response(
                        raw,
                        allowed_evidence_ids=allowed_ids,
                        max_chars=cfg.one_liner_max_chars,
                    )
                except OneLinerValidationError as exc:
                    validation_failures += 1
                    append_trace_line(
                        trace_file,
                        {
                            "ts": datetime.now(UTC).isoformat(),
                            "trace_id": trace_id,
                            "task": TASK_CLUSTER_ONE_LINERS,
                            "model": settings.llm_model_fast,
                            "prompt_version": PROMPT_VERSION,
                            "cluster_id": int(cluster.id),
                            "input_tokens": None,
                            "output": raw[:500],
                            "latency_ms": latency_ms,
                            "citation_ok": False,
                            "attempt": attempt,
                            "error": f"validation:{exc.reason}",
                        },
                    )
                    if attempt < max_attempts:
                        continue
                    break
                cluster.one_liner = candidate.one_liner
                cluster.updated_at = datetime.now(UTC)
                await session.commit()
                generated += 1
                succeeded = True
                append_trace_line(
                    trace_file,
                    {
                        "ts": datetime.now(UTC).isoformat(),
                        "trace_id": trace_id,
                        "task": TASK_CLUSTER_ONE_LINERS,
                        "model": settings.llm_model_fast,
                        "prompt_version": PROMPT_VERSION,
                        "cluster_id": int(cluster.id),
                        "input_tokens": None,
                        "output": raw[:500],
                        "latency_ms": latency_ms,
                        "citation_ok": True,
                        "attempt": attempt,
                        "error": None,
                    },
                )
                break
            if not succeeded:
                failed += 1
    except Exception as exc:
        await session.rollback()
        logger.warning("generate_one_liners failed: %s", exc)
        failed_run = await session.get(TaskRun, run_id)
        if failed_run is not None:
            failed_run.status = "failed"
            failed_run.finished_at = datetime.now(UTC)
            failed_run.added_count = generated
            failed_run.error_message = f"interrupted: {exc!r}"[:2000]
            await session.commit()
        raise
    finally:
        if owns_llm:
            await client.aclose()

    if failed == 0:
        status = "success"
    elif generated > 0:
        status = "partial"
    else:
        status = "degraded"
    detail = {
        "selected": selected,
        "generated": generated,
        "failed": failed,
        "attempts": attempts,
        "validation_failures": validation_failures,
        "llm_errors": llm_errors,
    }
    finished = await session.get(TaskRun, run_id)
    if finished is not None:
        finished.status = status
        finished.finished_at = datetime.now(UTC)
        finished.added_count = generated
        finished.error_message = json.dumps(detail, ensure_ascii=False)
        await session.commit()

    return OneLinerSummary(
        task_run_id=run_id,
        status=status,
        selected=selected,
        generated=generated,
        failed=failed,
        attempts=attempts,
        validation_failures=validation_failures,
        llm_errors=llm_errors,
    )
