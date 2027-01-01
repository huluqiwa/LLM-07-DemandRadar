"""DR-049 监控词：用户词校验、站内命中与日批采集。"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import case, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_event
from app.collector.base import FetchError
from app.collector.demand_sources import DemandSuggestSource, HttpDemandSource
from app.config import get_settings
from app.demand_probe_config import get_demand_probe_config
from app.models.tasks import TaskRun
from app.models.users import AppUser, WatchHit, WatchKeyword
from app.services.demand_probe import _normalize_key, clean_term
from app.text_validation import has_unsafe_chars
from app.watch_config import WatchConfig, get_watch_config

logger = logging.getLogger(__name__)

TASK_WATCH = "collect_watch_keywords"
WATCH_SOURCE = "watch"
_URL_PATTERN = re.compile(r"(?i)(?:https?://|www\.|://)")
_SPACE_PATTERN = re.compile(r"\s+")


class WatchError(Exception):
    """监控词业务错误基类。"""

    status_code: int = 422
    code: str = "invalid_request"
    default_message: str = "监控词请求不合法"

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)


class WatchInputError(WatchError):
    """关键词不合法。"""

    status_code = 422
    code = "invalid_watch_keyword"
    default_message = "监控词不合法"


class WatchLimitError(WatchError):
    """超过用户词数或每日写上限。"""

    status_code = 422
    code = "watch_limit_reached"
    default_message = "监控词数量已达上限"


class WatchDailyLimitError(WatchError):
    """超过每日增删配额。"""

    status_code = 429
    code = "watch_rate_limited"
    default_message = "监控词操作次数已达上限，请明天再试"


@dataclass(frozen=True, slots=True)
class WatchHitRow:
    """一个监控词的一条命中。"""

    id: int
    source: str
    term: str
    last_seen: date
    seen_count: int
    position: int | None


@dataclass(frozen=True, slots=True)
class WatchKeywordRow:
    """用户监控词列表行。"""

    id: int
    keyword: str
    status: str
    last_checked_at: datetime | None
    last_hit_at: datetime | None
    hit_count: int
    last_error: str | None
    created_at: datetime
    hits: list[WatchHitRow] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class WatchSummary:
    """一次日批监控词采集结果。"""

    task_run_id: int | None
    status: str
    keywords_total: int
    sources_total: int
    sources_failed: int
    new_hits: int


def _business_day_start(now: datetime | None = None) -> datetime:
    """业务日 00:00（带时区），用于每日写配额。"""
    tz = ZoneInfo(get_settings().tz)
    current = now.astimezone(tz) if now is not None else datetime.now(tz)
    return datetime.combine(current.date(), time.min, tzinfo=tz)


def normalize_keyword(raw: str) -> str:
    """归一化展示用监控词：NFKC、压缩空白、去首尾空白。"""
    text = unicodedata.normalize("NFKC", raw).strip()
    return _SPACE_PATTERN.sub(" ", text)


def keyword_key(raw: str) -> str:
    """监控词唯一键：归一化后 casefold。"""
    return normalize_keyword(raw).casefold()


def validate_keyword(raw: str, config: WatchConfig | None = None) -> tuple[str, str]:
    """校验并返回 (展示词, 归一化键)；非法时抛 WatchInputError。"""
    cfg = config or get_watch_config()
    text = normalize_keyword(raw)
    if not text:
        raise WatchInputError("监控词不能为空")
    if not (cfg.keyword_min_chars <= len(text) <= cfg.keyword_max_chars):
        raise WatchInputError(f"监控词长度需在 {cfg.keyword_min_chars}–{cfg.keyword_max_chars} 字")
    if not re.search(r"[0-9A-Za-z\u4e00-\u9fff]", text):
        raise WatchInputError("监控词至少包含一个文字或数字")
    if has_unsafe_chars(text) or _URL_PATTERN.search(text):
        raise WatchInputError("监控词包含非法字符或链接")
    if any(re.search(pattern, text) for pattern in cfg.pii_patterns):
        raise WatchInputError("监控词不能包含联系方式或证件号码")
    lowered = text.casefold()
    if any(re.search(pattern, lowered) for pattern in cfg.blocklist_patterns):
        raise WatchInputError("该监控词包含不允许的内容")
    key = lowered
    return text, key


def _hit_is_valid(term: str, config: WatchConfig) -> bool:
    """命中词清洗后的长度/字符/黑名单过滤。"""
    text = clean_term(term)
    if not (config.keyword_min_chars <= len(text) <= 60):
        return False
    if has_unsafe_chars(text) or _URL_PATTERN.search(text):
        return False
    if any(re.search(pattern, text) for pattern in config.pii_patterns):
        return False
    if not re.search(r"[\u4e00-\u9fff]{2,}", text):
        return False
    return not any(re.search(pattern, text.casefold()) for pattern in config.blocklist_patterns)


async def _count_user_words(session: AsyncSession, user_id: int) -> int:
    return int(
        (
            await session.execute(
                select(func.count(WatchKeyword.id)).where(WatchKeyword.user_id == user_id)
            )
        ).scalar_one()
    )


async def _count_created_today(session: AsyncSession, user_id: int) -> int:
    return int(
        (
            await session.execute(
                select(func.count(WatchKeyword.id)).where(
                    WatchKeyword.user_id == user_id,
                    WatchKeyword.created_at >= _business_day_start(),
                )
            )
        ).scalar_one()
    )


async def create_watch_keyword(
    session: AsyncSession,
    *,
    user_id: int,
    raw_keyword: str,
    trace_id: str | None = None,
    config: WatchConfig | None = None,
) -> tuple[WatchKeywordRow, bool]:
    """创建监控词；重复词返回原记录（created=False）。"""
    cfg = config or get_watch_config()
    keyword, normalized = validate_keyword(raw_keyword, cfg)
    # 锁用户行，串行化“查上限/查重后插入”，避免并发请求突破 5 词上限。
    await session.execute(select(AppUser.id).where(AppUser.id == user_id).with_for_update())

    existing = (
        await session.execute(
            select(WatchKeyword).where(
                WatchKeyword.user_id == user_id,
                WatchKeyword.normalized_keyword == normalized,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return await get_watch_row(session, user_id=user_id, watch_id=int(existing.id)), False

    if await _count_user_words(session, user_id) >= cfg.max_keywords_per_user:
        raise WatchLimitError(f"最多只能监控 {cfg.max_keywords_per_user} 个词")
    if await _count_created_today(session, user_id) >= cfg.daily_max_per_user:
        raise WatchDailyLimitError()

    row = WatchKeyword(user_id=user_id, keyword=keyword, normalized_keyword=normalized)
    session.add(row)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        existing = (
            await session.execute(
                select(WatchKeyword).where(
                    WatchKeyword.user_id == user_id,
                    WatchKeyword.normalized_keyword == normalized,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            raise WatchInputError("监控词创建冲突") from None
        return await get_watch_row(session, user_id=user_id, watch_id=int(existing.id)), False

    write_audit_event(
        "watch_added",
        result="success",
        user_id=user_id,
        method="POST",
        path="/api/watch-keywords",
        trace_id=trace_id,
    )
    return await get_watch_row(session, user_id=user_id, watch_id=int(row.id)), True


async def get_watch_row(session: AsyncSession, *, user_id: int, watch_id: int) -> WatchKeywordRow:
    """取本人单个监控词（不存在抛 WatchInputError）。"""
    row = (
        await session.execute(
            select(WatchKeyword).where(WatchKeyword.id == watch_id, WatchKeyword.user_id == user_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise WatchInputError("监控词不存在")
    hits = await _load_hits(session, [int(row.id)], limit_per_watch=5)
    return _to_row(row, hits.get(int(row.id), []))


async def list_watch_keywords(
    session: AsyncSession, *, user_id: int, hit_limit: int = 5
) -> tuple[list[WatchKeywordRow], bool]:
    """返回本人监控词与最近命中；第二个值表示是否还有更多（本接口不分页）。"""
    rows = (
        (
            await session.execute(
                select(WatchKeyword)
                .where(WatchKeyword.user_id == user_id)
                .order_by(WatchKeyword.created_at.desc(), WatchKeyword.id.desc())
            )
        )
        .scalars()
        .all()
    )
    hits = await _load_hits(session, [int(row.id) for row in rows], limit_per_watch=hit_limit)
    return [_to_row(row, hits.get(int(row.id), [])) for row in rows], False


async def _load_hits(
    session: AsyncSession, watch_ids: list[int], *, limit_per_watch: int
) -> dict[int, list[WatchHitRow]]:
    if not watch_ids:
        return {}
    rows = (
        (
            await session.execute(
                select(WatchHit)
                .where(WatchHit.watch_id.in_(watch_ids))
                .order_by(WatchHit.last_seen.desc(), WatchHit.id.desc())
            )
        )
        .scalars()
        .all()
    )
    grouped: dict[int, list[WatchHitRow]] = {}
    for row in rows:
        bucket = grouped.setdefault(int(row.watch_id), [])
        if len(bucket) < limit_per_watch:
            bucket.append(
                WatchHitRow(
                    id=int(row.id),
                    source=str(row.source),
                    term=str(row.term),
                    last_seen=row.last_seen,
                    seen_count=int(row.seen_count),
                    position=row.position,
                )
            )
    return grouped


def _to_row(row: WatchKeyword, hits: list[WatchHitRow]) -> WatchKeywordRow:
    return WatchKeywordRow(
        id=int(row.id),
        keyword=str(row.keyword),
        status=str(row.status),
        last_checked_at=row.last_checked_at,
        last_hit_at=row.last_hit_at,
        hit_count=int(row.hit_count),
        last_error=row.last_error,
        created_at=row.created_at,
        hits=hits,
    )


async def delete_watch_keyword(
    session: AsyncSession,
    *,
    user_id: int,
    watch_id: int,
    trace_id: str | None = None,
) -> None:
    """删除本人监控词；不存在/非本人也视为成功（自然幂等）。"""
    result = await session.execute(
        delete(WatchKeyword).where(WatchKeyword.id == watch_id, WatchKeyword.user_id == user_id)
    )
    await session.commit()
    if result.rowcount:
        write_audit_event(
            "watch_deleted",
            result="success",
            user_id=user_id,
            method="DELETE",
            path=f"/api/watch-keywords/{watch_id}",
            trace_id=trace_id,
        )


async def admin_list_watch_keywords(
    session: AsyncSession, *, status: str | None
) -> list[WatchKeywordRow]:
    """管理员列表；不返回邮箱等用户标识。"""
    stmt = select(WatchKeyword).order_by(WatchKeyword.created_at.desc(), WatchKeyword.id.desc())
    if status is not None:
        stmt = stmt.where(WatchKeyword.status == status)
    rows = (await session.execute(stmt)).scalars().all()
    hits = await _load_hits(session, [int(row.id) for row in rows], limit_per_watch=3)
    return [_to_row(row, hits.get(int(row.id), [])) for row in rows]


async def admin_set_watch_status(
    session: AsyncSession,
    *,
    watch_id: int,
    status: str,
    admin_id: int,
    trace_id: str | None = None,
) -> WatchKeywordRow:
    """管理员启用/禁用监控词；写审计。"""
    if status not in ("active", "disabled"):
        raise WatchInputError("状态不合法")
    row = (
        await session.execute(select(WatchKeyword).where(WatchKeyword.id == watch_id))
    ).scalar_one_or_none()
    if row is None:
        raise WatchInputError("监控词不存在")
    row.status = status
    row.updated_at = datetime.now(UTC)
    await session.commit()
    write_audit_event(
        "watch_enabled" if status == "active" else "watch_disabled",
        result="success",
        user_id=admin_id,
        role="admin",
        method="PATCH",
        path=f"/api/admin/watch-keywords/{watch_id}",
        trace_id=trace_id,
    )
    hits = await _load_hits(session, [watch_id], limit_per_watch=3)
    return _to_row(row, hits.get(watch_id, []))


def build_watch_sources(config: WatchConfig) -> list[DemandSuggestSource]:
    """按来源白名单构造联想源（复用 demand_probe 的端点配置）。"""
    demand_cfg = get_demand_probe_config()
    sources: list[DemandSuggestSource] = []
    for key in config.sources:
        settings = demand_cfg.sources[key]
        sources.append(
            HttpDemandSource(
                key=key,
                label=settings.label,
                settings=settings,
                max_results=config.max_results_per_source,
                max_retries=config.max_retries,
                timeout_seconds=config.request_timeout_seconds,
                backoff_base_seconds=demand_cfg.backoff_base_seconds,
                backoff_max_seconds=demand_cfg.backoff_max_seconds,
            )
        )
    return sources


async def collect_watch_keywords(
    session: AsyncSession,
    sources: list[DemandSuggestSource],
    *,
    client: Any,
    fetched_date: date,
    trace_id: str | None = None,
    config: WatchConfig | None = None,
    max_keywords: int | None = None,
) -> WatchSummary:
    """日批：对活跃监控词做定向联想，写 watch_hit；单源/单词失败不阻断其他。"""
    cfg = config or get_watch_config()
    limit = max_keywords if max_keywords is not None else cfg.max_active_keywords
    words = (
        await session.execute(
            select(WatchKeyword.id, WatchKeyword.keyword)
            .where(WatchKeyword.status == "active")
            .order_by(WatchKeyword.last_checked_at.asc().nulls_first(), WatchKeyword.id.asc())
            .limit(limit)
        )
    ).all()
    total_active = int(
        (
            await session.execute(
                select(func.count(WatchKeyword.id)).where(WatchKeyword.status == "active")
            )
        ).scalar_one()
    )
    if total_active > len(words):
        logger.warning("watch keywords truncated active=%d limit=%d", total_active, len(words))
    if not words:
        return WatchSummary(None, "success", 0, len(sources), 0, 0)

    run = TaskRun(task_name=TASK_WATCH, source=WATCH_SOURCE, trace_id=trace_id, status="running")
    session.add(run)
    await session.flush()
    run_id = int(run.id)
    await session.commit()

    source_failures: set[str] = set()
    new_hits = 0
    checked_words = 0
    skipped_deleted = 0
    try:
        for word_id, word_keyword in words:
            word_id = int(word_id)
            checked_words += 1
            try:
                existing_terms = set(
                    (
                        await session.execute(
                            select(WatchHit.normalized_term).where(WatchHit.watch_id == word_id)
                        )
                    ).scalars()
                )
                word_new_hits = 0
                word_errors: list[str] = []
                for source in sources:
                    if cfg.request_interval_seconds > 0:
                        await asyncio.sleep(cfg.request_interval_seconds)
                    try:
                        terms = await source.fetch_seed(client, str(word_keyword))
                    except FetchError as exc:
                        source_failures.add(str(source.key))
                        word_errors.append(f"{source.key}: {type(exc).__name__}")
                        continue
                    cleaned: dict[str, tuple[str, int]] = {}
                    for position, term in enumerate(terms[: cfg.max_results_per_source], 1):
                        text = clean_term(term)
                        if not _hit_is_valid(text, cfg):
                            continue
                        key = _normalize_key(text)
                        if key and key not in cleaned:
                            cleaned[key] = (text, position)
                    for key, (text, position) in cleaned.items():
                        stmt = pg_insert(WatchHit).values(
                            watch_id=word_id,
                            source=str(source.key),
                            term=text,
                            normalized_term=key,
                            first_seen=fetched_date,
                            last_seen=fetched_date,
                            seen_count=1,
                            position=position,
                        )
                        stmt = stmt.on_conflict_do_update(
                            constraint="uq_watch_hit",
                            set_={
                                "first_seen": func.least(
                                    WatchHit.first_seen, stmt.excluded.first_seen
                                ),
                                "last_seen": func.greatest(
                                    WatchHit.last_seen, stmt.excluded.last_seen
                                ),
                                "seen_count": case(
                                    (
                                        WatchHit.last_seen < stmt.excluded.last_seen,
                                        WatchHit.seen_count + 1,
                                    ),
                                    else_=WatchHit.seen_count,
                                ),
                                "position": func.least(WatchHit.position, stmt.excluded.position),
                                "updated_at": datetime.now(UTC),
                            },
                        )
                        await session.execute(stmt)
                    word_new_hits += len(set(cleaned) - existing_terms)
                    existing_terms.update(cleaned)
                await session.commit()
            except IntegrityError:
                # 用户在批处理期间删除该词/删除用户：只跳过该词，其他词继续。
                await session.rollback()
                skipped_deleted += 1
                logger.warning("watch keyword deleted during collection id=%s", word_id)
                continue
            new_hits += word_new_hits
            hit_total = int(
                (
                    await session.execute(
                        select(func.count(WatchHit.id)).where(WatchHit.watch_id == word_id)
                    )
                ).scalar_one()
            )
            values: dict[str, Any] = {
                "hit_count": hit_total,
                "last_checked_at": datetime.now(UTC),
                "last_error": "; ".join(word_errors)[:300] or None,
                "updated_at": datetime.now(UTC),
            }
            if word_new_hits:
                values["last_hit_at"] = datetime.now(UTC)
            await session.execute(
                update(WatchKeyword).where(WatchKeyword.id == word_id).values(**values)
            )
            await session.commit()
    except Exception as exc:  # noqa: BLE001 - 失败要留痕
        await session.rollback()
        failed = await session.get(TaskRun, run_id)
        if failed is not None:
            failed.status = "failed"
            failed.finished_at = datetime.now(UTC)
            failed.added_count = new_hits
            failed.error_message = f"{type(exc).__name__}: {str(exc)[:300]}"
            await session.commit()
        raise

    if source_failures and len(source_failures) >= len(sources):
        status = "degraded"
    elif source_failures:
        status = "partial"
    else:
        status = "success"
    finished_run = await session.get(TaskRun, run_id)
    if finished_run is not None:
        finished_run.status = status
        finished_run.finished_at = datetime.now(UTC)
        finished_run.added_count = new_hits
        finished_run.error_message = json.dumps(
            {
                "keywords": checked_words,
                "sources": len(sources),
                "sources_failed": sorted(source_failures),
                "new_hits": new_hits,
                "skipped_deleted": skipped_deleted,
            },
            ensure_ascii=False,
        )
        await session.commit()
    return WatchSummary(
        task_run_id=run_id,
        status=status,
        keywords_total=checked_words,
        sources_total=len(sources),
        sources_failed=len(source_failures),
        new_hits=new_hits,
    )
