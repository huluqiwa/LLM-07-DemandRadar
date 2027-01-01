"""DR-048 需求探针：公开搜索联想采集、清洗与跨源聚合。"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.collector.base import FetchError
from app.config import get_settings
from app.demand_probe_config import DemandProbeConfig, get_demand_probe_config
from app.models.catalog import DemandProbe, SuggestTerm
from app.models.tasks import TaskRun
from app.models.theme import Cluster

logger = logging.getLogger(__name__)

TASK_DEMAND_PROBE = "collect_demand_probe"


def business_today() -> date:
    """按业务时区取今日，避免容器 UTC 跨日导致窗口错位。"""
    return datetime.now(ZoneInfo(get_settings().tz)).date()


@dataclass(slots=True)
class DemandProbeSummary:
    """一次需求探针采集结果。"""

    task_run_id: int
    status: str
    templates_total: int
    sources_total: int
    sources_failed: int
    raw_added: int
    probes_upserted: int


def _normalize_key(term: str) -> str:
    """确定性归一化键：小写、去标点/空白。"""
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", term.casefold())


def strip_template(term: str, templates: list[str]) -> str:
    """去掉开头的模板/口语前缀（大小写/空白不敏感）；不匹配则保留原句。"""
    text = term.strip()
    for template in sorted(templates, key=len, reverse=True):
        pattern = re.compile(r"^\s*" + re.escape(template) + r"\s*", re.I)
        stripped = pattern.sub("", text, count=1).strip()
        if stripped != text:
            return stripped
    return text


def clean_term(term: str) -> str:
    """去首尾标点/空白，并去掉口语化句尾“的”（如“检测初级会计题目的”→“检测初级会计题目”）。"""
    text = term.strip().strip("。！？!?，,；;、 ")
    if len(text) > 4 and text.endswith("的"):
        text = text[:-1].strip()
    return text


def is_valid_term(term: str, config: DemandProbeConfig) -> bool:
    """长度/中文字符/黑名单过滤。"""
    if not (config.min_term_chars <= len(term) <= config.max_term_chars):
        return False
    if not re.search(r"[\u4e00-\u9fff]{2,}", term):
        return False
    for pattern in config.blocklist_patterns:
        if re.search(pattern, term):
            return False
    return True


def _merge_example(
    examples: list[dict[str, Any]], item: dict[str, Any], *, max_examples: int
) -> None:
    if len(examples) >= max_examples:
        return
    if item not in examples:
        examples.append(item)


def normalize_records(rows: list[Any], config: DemandProbeConfig) -> dict[str, dict[str, Any]]:
    """把原始 suggest_term 行合并为 normalized_term -> 聚合数据。"""
    grouped: dict[str, dict[str, Any]] = {}
    filtered = 0
    blacklist_hits = 0
    for row in rows:
        raw_term = str(row.term)
        term = clean_term(strip_template(raw_term, config.templates + config.strip_prefixes))
        if not is_valid_term(term, config):
            filtered += 1
            if any(re.search(pattern, term) for pattern in config.blocklist_patterns):
                blacklist_hits += 1
            continue
        key = _normalize_key(term)
        if not key:
            continue
        entry = grouped.setdefault(
            key,
            {"term": term, "sources": {}, "dates": set(), "examples": []},
        )
        if len(term) < len(entry["term"]):
            entry["term"] = term
        source = str(row.source)
        rank = int(row.position) if isinstance(row.position, int) else 999
        existing_rank = entry["sources"].get(source)
        if existing_rank is None or rank < existing_rank:
            entry["sources"][source] = rank
        if isinstance(row.fetched_date, date):
            entry["dates"].add(row.fetched_date)
        _merge_example(
            entry["examples"],
            {
                "source": source,
                "seed": str(row.seed),
                "term": raw_term,
                "position": rank,
                "fetched_date": row.fetched_date.isoformat()
                if isinstance(row.fetched_date, date)
                else None,
            },
            max_examples=config.max_examples,
        )
    logger.info(
        "demand probe normalized kept=%d filtered=%d blacklist=%d",
        len(grouped),
        filtered,
        blacklist_hits,
    )
    return grouped


async def refresh_demand_probes(
    session: AsyncSession, config: DemandProbeConfig, *, today: date
) -> int:
    """按窗口内 suggest_term 重建/更新 demand_probe；返回 upsert 行数。"""
    since = today - timedelta(days=config.window_days - 1)
    rows = (
        (
            await session.execute(
                select(SuggestTerm)
                .where(
                    SuggestTerm.seed.in_(config.templates),
                    SuggestTerm.fetched_date >= since,
                    SuggestTerm.fetched_date <= today,
                )
                .order_by(SuggestTerm.fetched_date.desc(), SuggestTerm.position.asc())
            )
        )
        .scalars()
        .all()
    )
    grouped = normalize_records(list(rows), config)
    now = datetime.now(UTC)
    upserts: list[dict[str, Any]] = []
    for entry in grouped.values():
        sources: dict[str, int] = entry["sources"]
        dates: set[date] = entry["dates"]
        upserts.append(
            {
                "term": entry["term"],
                "normalized_term": _normalize_key(entry["term"]),
                "raw_examples": entry["examples"],
                "sources": sources,
                "source_count": len(sources),
                "best_rank": min(sources.values()) if sources else 999,
                "days_seen": len(dates),
                "first_seen": min(dates) if dates else None,
                "last_seen": max(dates) if dates else None,
                "updated_at": now,
            }
        )
    if not upserts:
        return 0
    stmt = pg_insert(DemandProbe).values(upserts)
    stmt = stmt.on_conflict_do_update(
        index_elements=["normalized_term"],
        set_={
            "term": stmt.excluded.term,
            "raw_examples": stmt.excluded.raw_examples,
            "sources": stmt.excluded.sources,
            "source_count": stmt.excluded.source_count,
            "best_rank": stmt.excluded.best_rank,
            "days_seen": stmt.excluded.days_seen,
            "first_seen": func.least(DemandProbe.first_seen, stmt.excluded.first_seen),
            "last_seen": func.greatest(DemandProbe.last_seen, stmt.excluded.last_seen),
            "updated_at": stmt.excluded.updated_at,
        },
    )
    await session.execute(stmt)
    await session.commit()
    return len(upserts)


async def collect_demand_probe(
    session: AsyncSession,
    sources: list[Any],
    *,
    client: Any,
    fetched_date: date,
    config: DemandProbeConfig | None = None,
    trace_id: str | None = None,
) -> DemandProbeSummary:
    """按三个模板 × 各公开源采集联想词，并刷新 demand_probe。"""
    cfg = config or get_demand_probe_config()
    run = TaskRun(
        task_name=TASK_DEMAND_PROBE,
        source=cfg.task_source,
        trace_id=trace_id,
        status="running",
    )
    session.add(run)
    await session.flush()
    run_id = int(run.id)
    await session.commit()

    raw_added = 0
    sources_failed: set[str] = set()
    sources_ok: set[str] = set()
    try:
        for template in cfg.templates:
            for source in sources:
                if cfg.request_interval_seconds > 0:
                    await asyncio.sleep(cfg.request_interval_seconds)
                try:
                    terms = await source.fetch_seed(client, template)
                except FetchError as exc:
                    sources_failed.add(str(source.key))
                    logger.warning("demand probe source failed source=%s err=%s", source.key, exc)
                    continue
                sources_ok.add(str(source.key))
                if not terms:
                    continue
                rows = [
                    {
                        "source": str(source.key),
                        "term": term[: cfg.max_raw_chars],
                        "seed": template,
                        "fetched_date": fetched_date,
                        "position": position,
                    }
                    for position, term in enumerate(terms[: cfg.max_results_per_source], 1)
                ]
                stmt = (
                    pg_insert(SuggestTerm)
                    .values(rows)
                    .on_conflict_do_nothing(
                        index_elements=["source", "term", "seed", "fetched_date"]
                    )
                    .returning(SuggestTerm.id)
                )
                raw_added += len((await session.execute(stmt)).all())
                await session.commit()
        upserted = await refresh_demand_probes(session, cfg, today=fetched_date)
    except Exception as exc:  # noqa: BLE001 - 采集失败要留痕
        # 先回滚未完成事务（例如 upsert 的 IntegrityError），否则 commit 会再次抛
        # PendingRollbackError，失败状态写不进 task_run。
        await session.rollback()
        failed_run = await session.get(TaskRun, run_id)
        if failed_run is not None:
            failed_run.status = "failed"
            failed_run.finished_at = datetime.now(UTC)
            failed_run.added_count = raw_added
            failed_run.error_message = f"{type(exc).__name__}: {str(exc)[:300]}"
            await session.commit()
        raise

    if not sources_ok:
        status = "degraded"
    elif sources_failed:
        status = "partial"
    else:
        status = "success"
    run.status = status
    run.finished_at = datetime.now(UTC)
    run.added_count = raw_added
    run.error_message = json.dumps(
        {
            "templates": len(cfg.templates),
            "sources": len(sources),
            "sources_failed": sorted(sources_failed),
            "raw_added": raw_added,
            "probes_upserted": upserted,
        },
        ensure_ascii=False,
    )
    await session.commit()
    return DemandProbeSummary(
        task_run_id=run_id,
        status=status,
        templates_total=len(cfg.templates),
        sources_total=len(sources),
        sources_failed=len(sources_failed),
        raw_added=raw_added,
        probes_upserted=upserted,
    )


async def list_demand_probes(
    session: AsyncSession, *, limit: int, window_days: int
) -> tuple[list[DemandProbe], date | None]:
    """读取窗口内需求探针 Top N 与最近更新时间。"""
    today = business_today()
    since = today - timedelta(days=window_days - 1)
    rows = (
        (
            await session.execute(
                select(DemandProbe)
                .where(DemandProbe.last_seen >= since)
                .order_by(
                    DemandProbe.source_count.desc(),
                    DemandProbe.best_rank.asc(),
                    DemandProbe.days_seen.desc(),
                    DemandProbe.last_seen.desc(),
                    DemandProbe.id.asc(),
                )
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    updated = (await session.execute(select(func.max(DemandProbe.updated_at)))).scalar_one_or_none()
    updated_date = (
        updated.astimezone(ZoneInfo(get_settings().tz)).date() if updated is not None else None
    )
    return list(rows), updated_date


async def count_demand_probes(session: AsyncSession, *, window_days: int) -> int:
    """统计窗口内需求探针总数（不受 limit 截断影响）。"""
    today = business_today()
    since = today - timedelta(days=window_days - 1)
    stmt = select(func.count()).select_from(DemandProbe).where(DemandProbe.last_seen >= since)
    return int((await session.execute(stmt)).scalar_one())


async def related_evidence_counts(
    session: AsyncSession, probe_ids: list[int], *, threshold: float
) -> dict[int, int]:
    """按标题/一句话的 pg_trgm 相似度，统计每个需求句关联的已发布簇证据数。

    这是展示层的近似关联（不是语义归并）：命中时给用户一个“已有竞品抱怨”的入口，
    未命中返回 0，页面显示“暂无竞品证据”。真正的语义关联留二期。
    """
    if not probe_ids:
        return {}
    stmt = (
        select(
            DemandProbe.id,
            func.coalesce(func.sum(Cluster.evidence_count), 0),
        )
        .outerjoin(
            Cluster,
            and_(
                Cluster.status == "published",
                or_(
                    func.similarity(Cluster.title, DemandProbe.term) >= threshold,
                    func.similarity(func.coalesce(Cluster.one_liner, ""), DemandProbe.term)
                    >= threshold,
                ),
            ),
        )
        .where(DemandProbe.id.in_(probe_ids))
        .group_by(DemandProbe.id)
    )
    rows = (await session.execute(stmt)).all()
    return {int(row[0]): int(row[1] or 0) for row in rows}
