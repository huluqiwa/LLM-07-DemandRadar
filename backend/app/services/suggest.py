"""DR-046 联想词采集服务：品类名 + 主题关键词作为种子，写 `suggest_term`。"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.collector.base import FetchError
from app.collector.suggest import SuggestSource
from app.models.catalog import Category, SuggestTerm
from app.models.tasks import TaskRun
from app.models.theme import Theme

logger = logging.getLogger(__name__)

TASK_SUGGEST = "collect_suggest_terms"


@dataclass(slots=True)
class SuggestSummary:
    """一次联想词采集的结果摘要。"""

    task_run_id: int
    status: str
    seeds_total: int
    seeds_failed: int
    terms_added: int
    terms_received: int = 0
    circuit_open: bool = False
    empty_response: bool = False


async def _seed_terms(session: AsyncSession, *, max_seeds: int) -> list[str]:
    """候选种子：启用品类名 + 启用主题名/关键词，去重并截断。"""
    categories = (
        (await session.execute(select(Category.name).where(Category.is_active.is_(True))))
        .scalars()
        .all()
    )
    themes = (
        await session.execute(select(Theme.name, Theme.keywords).where(Theme.is_active.is_(True)))
    ).all()
    seeds: list[str] = []
    for name in categories:
        value = str(name).strip()
        if value and value not in seeds:
            seeds.append(value)
    for name, keywords in themes:
        for value in [name, *(keywords or [])]:
            text = str(value).strip()
            if text and text not in seeds:
                seeds.append(text)
    return seeds[:max_seeds]


async def collect_suggest_terms(
    session: AsyncSession,
    source: SuggestSource,
    *,
    client: Any,
    fetched_date: date,
    max_seeds: int = 200,
    request_interval_seconds: float | None = None,
    max_consecutive_failures: int = 5,
    trace_id: str | None = None,
) -> SuggestSummary:
    """按种子抓取公开联想词并幂等写入 `suggest_term`。

    连续失败达到 `max_consecutive_failures` 即熔断，剩余种子不再请求；
    熔断按 degraded 记，部分种子失败按 partial 记。
    """
    seeds = await _seed_terms(session, max_seeds=max_seeds)
    run = TaskRun(task_name=TASK_SUGGEST, source=source.source, trace_id=trace_id, status="running")
    session.add(run)
    await session.flush()
    run_id = int(run.id)
    await session.commit()

    added_total = 0
    received_terms = 0
    failed = 0
    consecutive_failed = 0
    circuit_open = False
    interval = (
        source.request_interval_seconds
        if request_interval_seconds is None
        else request_interval_seconds
    )
    try:
        for index, seed in enumerate(seeds):
            if index > 0 and interval > 0:
                await asyncio.sleep(interval)
            try:
                terms = await source.fetch_seed(client, seed)
            except FetchError as exc:
                failed += 1
                consecutive_failed += 1
                logger.warning("suggest seed failed seed=%s err=%s", seed, exc)
                if consecutive_failed >= max(1, max_consecutive_failures):
                    circuit_open = True
                    logger.warning(
                        "suggest circuit open after %d consecutive failures", consecutive_failed
                    )
                    break
                continue
            consecutive_failed = 0
            if not terms:
                continue
            received_terms += len(terms)
            rows = [
                {
                    "source": source.source,
                    "term": term,
                    "seed": seed,
                    "fetched_date": fetched_date,
                    "position": position,
                }
                for position, term in enumerate(terms, start=1)
            ]
            stmt = (
                pg_insert(SuggestTerm)
                .values(rows)
                .on_conflict_do_nothing(index_elements=["source", "term", "seed", "fetched_date"])
                .returning(SuggestTerm.id)
            )
            inserted = (await session.execute(stmt)).all()
            added_total += len(inserted)
            await session.commit()
    except Exception as exc:
        run.status = "failed"
        run.finished_at = datetime.now(UTC)
        run.added_count = added_total
        run.error_message = f"interrupted: {exc!r}"[:2000]
        await session.commit()
        raise

    empty_response = bool(seeds) and received_terms == 0 and failed == 0
    if circuit_open or (seeds and failed >= len(seeds)) or empty_response:
        status = "degraded"
    elif failed:
        status = "partial"
    else:
        status = "success"
    run.status = status
    run.finished_at = datetime.now(UTC)
    run.added_count = added_total
    run.error_message = json.dumps(
        {
            "seeds_total": len(seeds),
            "seeds_failed": failed,
            "terms_added": added_total,
            "terms_received": received_terms,
            "circuit_open": circuit_open,
            "empty_response": empty_response,
        },
        ensure_ascii=False,
    )
    await session.commit()
    return SuggestSummary(
        task_run_id=run_id,
        status=status,
        seeds_total=len(seeds),
        seeds_failed=failed,
        terms_added=added_total,
        terms_received=received_terms,
        circuit_open=circuit_open,
        empty_response=empty_response,
    )
