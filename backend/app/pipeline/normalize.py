"""证据归一化的纯函数（DR-013 复用；DR-012 先用于覆盖区间的业务日换算）。

口径（design.md ADR-05）：评论时间按评论发布日期、由原始美西时区转 UTC+8 取 date。
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo


def parse_published_at(raw: str) -> datetime:
    """解析 ISO8601 发布时间串（带时区偏移，如 `2026-12-11T22:30:00-07:00`）。

    异常:
        ValueError: 无法解析或缺少时区信息（缺少时区无法换算到业务日）。
    """
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        raise ValueError(f"发布时间缺少时区信息: {raw!r}")
    return parsed


def to_business_date(raw: str, *, tz_name: str = "Asia/Shanghai") -> date:
    """把原始发布时间串换算成业务日（目标时区的 date）。

    参数:
        raw: RSS 里的原始时间串（如 `2026-12-11T22:30:00-07:00`）。
        tz_name: 业务时区名，默认 Asia/Shanghai（UTC+8）。
    返回:
        目标时区下的日期。
    异常:
        ValueError: 时间串非法或无时区。
    """
    return parse_published_at(raw).astimezone(ZoneInfo(tz_name)).date()
