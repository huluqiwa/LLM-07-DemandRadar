"""命令行入口：采集目录维护与手工采集（spec DR-012）。

用法（宿主机在 backend/ 下执行，或容器内 `docker compose exec api python -m app.cli ...`）:
    python -m app.cli products seed
    python -m app.cli products list [--json]
    python -m app.cli products add <track_id> [--category CODE] [--alias NAME ...]
    python -m app.cli products disable <track_id>
    python -m app.cli products enable <track_id>
    python -m app.cli collect reviews [--track-id ID ...]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict

import httpx

from app.collector.appstore import AppStoreReviewSource, lookup_product
from app.collector.base import FetchError
from app.collector.config import get_collector_config
from app.db import get_engine, get_session_factory, reset_engine
from app.services.collection import collect_appstore_reviews
from app.services.products import (
    add_product,
    list_products,
    product_fields_from_lookup,
    seed_products,
    set_collect_enabled,
)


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
    p_add.add_argument("--category", default=None)
    p_add.add_argument("--alias", action="append", default=[])
    p_disable = p_sub.add_parser("disable", help="停用某产品的采集（不删历史）")
    p_disable.add_argument("track_id", type=int)
    p_enable = p_sub.add_parser("enable", help="重新启用某产品的采集")
    p_enable.add_argument("track_id", type=int)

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
            views = await list_products(session)
        if args.as_json:
            print(json.dumps([asdict(v) for v in views], ensure_ascii=False, default=str))
        else:
            for v in views:
                cov = f"{v.coverage_start or '-'}~{v.coverage_end or '-'}"
                flag = "ON " if v.collect_enabled else "OFF"
                print(
                    f"{v.id:>4} {v.itunes_track_id:<12} {flag} "
                    f"{v.category or '-':<18} {v.name}  [{cov}]"
                )
        return 0
    if cmd == "add":
        appstore = get_collector_config().appstore
        async with httpx.AsyncClient(timeout=appstore.request_timeout_seconds) as client:
            meta = await lookup_product(client, args.track_id, appstore)
        fields = product_fields_from_lookup(meta)
        async with factory() as session:
            product, created = await add_product(
                session,
                track_id=args.track_id,
                fields=fields,
                category_code=args.category,
                aliases=args.alias or None,
            )
        print(
            json.dumps(
                {
                    "track_id": args.track_id,
                    "id": product.id,
                    "name": product.name,
                    "created": created,
                },
                ensure_ascii=False,
            )
        )
        return 0
    # disable / enable
    async with factory() as session:
        product = await set_collect_enabled(
            session, track_id=args.track_id, enabled=(cmd == "enable")
        )
    print(
        json.dumps(
            {"track_id": product.itunes_track_id, "name": product.name},
            ensure_ascii=False,
        )
    )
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


async def _dispatch(args: argparse.Namespace) -> int:
    """按子命令分发，结束时释放数据库引擎。"""
    try:
        if args.command == "products":
            return await _cmd_products(args)
        return await _cmd_collect(args)
    finally:
        await get_engine().dispose()
        reset_engine()


def main(argv: list[str] | None = None) -> int:
    """CLI 主入口：解析参数并执行，返回退出码。"""
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(_dispatch(args))
    except (FetchError, LookupError, ValueError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
