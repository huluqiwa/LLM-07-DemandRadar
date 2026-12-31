"""DR-045 每日更新日志：确定性 SQL 统计、upsert 与查询。"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.catalog import Evidence, SuggestTerm
from app.models.tasks import DailyUpdateLog
from app.models.theme import Cluster, ClusterVersion
from app.repositories.clusters import get_latest_review_date
from app.schemas.tasks_admin import UpdateLogItem
from app.services.cache_invalidation import invalidate_public_caches
from app.tasks_config import TasksConfig, get_tasks_config

_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class UpdateLogInputError(ValueError):
    """更新日志日期输入不合法。"""


def parse_log_date(raw: str | None, *, today: date | None = None) -> date:
    """解析可选日期（缺省今天），严格 YYYY-MM-DD 且不允许未来日期。"""
    settings = get_settings()
    tz = ZoneInfo(settings.tz)
    current = today or datetime.now(tz).date()
    if raw is None:
        return current
    text = raw.strip()
    if not _DATE_PATTERN.fullmatch(text):
        raise UpdateLogInputError("日期格式需为 YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise UpdateLogInputError("日期不合法") from exc
    if parsed > current:
        raise UpdateLogInputError("不能生成未来日期的更新日志")
    return parsed


def to_item(row: DailyUpdateLog) -> UpdateLogItem:
    """ORM 行转接口结构。"""
    raw_map = row.source_added if isinstance(row.source_added, dict) else {}
    return UpdateLogItem(
        id=int(row.id),
        log_date=row.log_date,
        data_cutoff=row.data_cutoff,
        source_added={str(k): int(v) for k, v in raw_map.items()},
        new_clusters=int(row.new_clusters),
        published_clusters=int(row.published_clusters),
        generated_at=row.generated_at,
    )


async def write_daily_update_log(
    session: AsyncSession,
    log_date: date | None = None,
    *,
    config: TasksConfig | None = None,
    invalidate: bool = False,
) -> UpdateLogItem:
    """生成/覆盖某业务日的更新日志（log_date 唯一 upsert）。

    口径（业务时区当日 [00:00, 次日 00:00)）：
    - data_cutoff：max(evidence.review_date)；
    - source_added：env='live' 且 ingested_at 当日的 evidence 按 source 计数（排除 backfill），
      并叠加 suggest_term.fetched_date=业务日的联想词计数；
    - new_clusters：当日创建 cluster 数；
    - published_clusters：当日 cluster_version.published_at 的不同 cluster_id 数。
    """
    cfg = config or get_tasks_config()
    settings = get_settings()
    tz = ZoneInfo(settings.tz)
    target_date = log_date or datetime.now(tz).date()
    day_start = datetime.combine(target_date, time.min, tzinfo=tz)
    day_end = day_start + timedelta(days=1)

    data_cutoff = await get_latest_review_date(session)
    source_rows = (
        await session.execute(
            select(Evidence.source, func.count(Evidence.id))
            .where(
                Evidence.env == "live",
                Evidence.ingested_at >= day_start,
                Evidence.ingested_at < day_end,
            )
            .group_by(Evidence.source)
        )
    ).all()
    source_added: dict[str, int] = {str(row[0]): int(row[1]) for row in source_rows}
    # 联想词不进入 evidence，单独按 fetched_date 统计，避免页脚“百度联想词”恒为 0。
    suggest_rows = (
        await session.execute(
            select(SuggestTerm.source, func.count(SuggestTerm.id))
            .where(SuggestTerm.fetched_date == target_date)
            .group_by(SuggestTerm.source)
        )
    ).all()
    for source, count in suggest_rows:
        source_added[str(source)] = source_added.get(str(source), 0) + int(count)
    for task in cfg.monitor_tasks:
        if task.kind == "collector":
            source_added.setdefault(task.source, 0)

    new_clusters = int(
        (
            await session.execute(
                select(func.count(Cluster.id)).where(
                    Cluster.created_at >= day_start, Cluster.created_at < day_end
                )
            )
        ).scalar_one()
    )
    published_clusters = int(
        (
            await session.execute(
                select(func.count(func.distinct(ClusterVersion.cluster_id))).where(
                    ClusterVersion.published_at >= day_start,
                    ClusterVersion.published_at < day_end,
                )
            )
        ).scalar_one()
    )
    now = datetime.now(UTC)
    stmt = (
        pg_insert(DailyUpdateLog)
        .values(
            log_date=target_date,
            data_cutoff=data_cutoff,
            source_added=source_added,
            new_clusters=new_clusters,
            published_clusters=published_clusters,
            generated_at=now,
        )
        .on_conflict_do_update(
            index_elements=["log_date"],
            set_={
                "data_cutoff": data_cutoff,
                "source_added": source_added,
                "new_clusters": new_clusters,
                "published_clusters": published_clusters,
                "generated_at": now,
            },
        )
        .returning(DailyUpdateLog.id)
    )
    row_id = int((await session.execute(stmt)).scalar_one())
    await session.commit()
    row = await session.get(DailyUpdateLog, row_id)
    assert row is not None
    if invalidate:
        await invalidate_public_caches(reason="update_log")
    return to_item(row)


async def list_update_logs(session: AsyncSession, *, limit: int) -> tuple[list[UpdateLogItem], int]:
    """按 log_date 倒序返回更新日志列表与总数。"""
    rows = (
        (
            await session.execute(
                select(DailyUpdateLog).order_by(DailyUpdateLog.log_date.desc()).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    total = int((await session.execute(select(func.count(DailyUpdateLog.id)))).scalar_one())
    return [to_item(row) for row in rows], total


async def get_latest_update_log(session: AsyncSession) -> UpdateLogItem | None:
    """返回最新一条更新日志（公开页脚与后台读同一行）。"""
    row = (
        await session.execute(
            select(DailyUpdateLog).order_by(DailyUpdateLog.log_date.desc()).limit(1)
        )
    ).scalar_one_or_none()
    return to_item(row) if row is not None else None
