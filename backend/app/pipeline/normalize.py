"""证据归一化的纯函数（DR-012 起用于覆盖区间的业务日换算；DR-013 起用于清洗与入库映射）。

口径（design.md ADR-05）：评论时间按评论发布日期、由原始美西时区转 UTC+8 取 date。
evidence.dedup_hash 公式见 design.md §3.2：`sha256(product_id|author_hash|review_date|body[:120])`。
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.collector.base import APPSTORE_REVIEW_SOURCE

#: 证据渠道标识（3.4 预留：二期扩小红书等渠道时新增同层常量，不改 dedup 逻辑）。
CHANNEL_APPSTORE = "app_store"

#: 参与 dedup_hash 的正文前缀长度（design §3.2 DDL）。
DEDUP_BODY_PREFIX = 120

#: 会被去掉的 Unicode 类别：符号类（emoji / 肤色修饰）与格式控制符（ZWJ 等）。
_STRIP_CATEGORIES = frozenset({"So", "Sk", "Cf", "Cs", "Co", "Cn"})
_WHITESPACE_RE = re.compile(r"\s+")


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


def clean_body(text: str, *, max_chars: int) -> str:
    """清洗评论正文：折叠空白、去控制字符、去首尾空白，再按字符截断。

    参数:
        text: 原始正文。
        max_chars: 截断上限（字符数）。
    返回:
        清洗后的正文（可能为空串，由调用方判断是否丢弃）。
    """
    collapsed = _WHITESPACE_RE.sub(" ", text or "").strip()
    no_control = "".join(ch for ch in collapsed if unicodedata.category(ch) != "Cc")
    return no_control.strip()[:max_chars]


def _is_emoji_like(ch: str) -> bool:
    """判断字符是否属于 emoji / 变体选择符（摘要展示时去掉）。"""
    code = ord(ch)
    if 0xFE00 <= code <= 0xFE0F:  # variation selectors
        return True
    return unicodedata.category(ch) in _STRIP_CATEGORIES


def make_summary_60(text: str, *, limit: int = 60) -> str:
    """规则生成展示摘要（不调模型）：去 emoji、折叠空白、总长不超过 `limit`。

    超长时取 `limit - 1` 个字符 + `…`；去 emoji 后为空则退回清洗后的原文截断。

    参数:
        text: 已清洗（或原始）正文。
        limit: 摘要最大字符数（对应 `summary_60`，默认 60）。
    返回:
        长度 ≤ limit 的摘要字符串。
    """
    cleaned = clean_body(text, max_chars=10**6)
    stripped = "".join(ch for ch in cleaned if not _is_emoji_like(ch))
    stripped = _WHITESPACE_RE.sub(" ", stripped).strip(" -·,，、:：;；")
    candidate = stripped or cleaned
    if len(candidate) <= limit:
        return candidate
    return candidate[: limit - 1].rstrip() + "…"


def hash_author(raw: str | None) -> str | None:
    """作者标识哈希（不落原始昵称）。空值返回 None。

    参数:
        raw: 原始作者标识（如 author.uri.label 或 author.name.label）。
    返回:
        sha256 十六进制串；无有效标识时为 None。
    """
    if raw is None or not raw.strip():
        return None
    return hashlib.sha256(raw.strip().encode("utf-8")).hexdigest()


def compute_dedup_hash(
    *, product_id: int, author_hash: str | None, review_date: date, body: str
) -> str:
    """计算 evidence.dedup_hash（design §3.2：`product_id|author_hash|review_date|body[:120]`）。

    参数:
        product_id: 产品主键。
        author_hash: 作者哈希（可为 None）。
        review_date: 评论业务日。
        body: 清洗后的正文。
    返回:
        sha256 十六进制串。
    """
    payload = (
        f"{product_id}|{author_hash or ''}|{review_date.isoformat()}|{body[:DEDUP_BODY_PREFIX]}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _label_of(container: Any, key: str) -> str | None:
    """取 RSS 的 `{"label": ...}` 包裹字段；兼容直接给字符串；缺失返回 None。"""
    if not isinstance(container, dict):
        return None
    value = container.get(key)
    if isinstance(value, dict):
        label = value.get("label")
        if isinstance(label, str) and label.strip():
            return label
        return None
    if isinstance(value, str) and value.strip():
        return value
    return None


def _author_identifier(payload: dict[str, Any]) -> str | None:
    """从 author 节点取原始作者标识：优先 uri.label，其次 name.label。"""
    author = payload.get("author")
    if not isinstance(author, dict):
        return None
    for key in ("uri", "name"):
        label = _label_of(author, key)
        if label:
            return label
    return None


def _source_url(payload: dict[str, Any], *, track_id: int, country: str) -> str:
    """取评论 link；缺失时回退到应用页 URL（TD-017：RSS 只给到应用评论页）。"""
    link = payload.get("link")
    if isinstance(link, dict):
        attrs = link.get("attributes")
        if isinstance(attrs, dict):
            href = attrs.get("href")
            if isinstance(href, str) and href.strip():
                return href.strip()
    return f"https://apps.apple.com/{country}/app/id{track_id}"


def _parse_rating(payload: dict[str, Any]) -> int | None:
    """解析 im:rating；非 1..5 整数返回 None（不整行丢弃）。"""
    raw = _label_of(payload, "im:rating")
    if raw is None:
        return None
    try:
        rating = int(raw.strip())
    except ValueError:
        return None
    return rating if 1 <= rating <= 5 else None


def build_evidence_values(
    *,
    product_id: int,
    track_id: int,
    source_ref: str,
    payload: dict[str, Any],
    tz_name: str = "Asia/Shanghai",
    country: str = "cn",
    body_max_chars: int = 1000,
    summary_max_chars: int = 60,
    env: str = "live",
) -> dict[str, Any] | None:
    """把一条 App Store 原始评论映射为 `insert_evidence` 的列值字典。

    参数:
        product_id: `product.id`。
        track_id: `product.itunes_track_id`（仅用于 source_url 回退）。
        source_ref: `raw_review.source_ref`（评论 id）。
        payload: RSS entry 原文（`raw_review.payload`）。
        tz_name: 业务时区名。
        country: 商店国家码（source_url 回退用）。
        body_max_chars: 正文入库截断上限。
        summary_max_chars: 摘要长度上限。
    返回:
        evidence 列值字典；payload 不可用（缺时间/正文、时间非法）时返回 None，由调用方计 skipped。
    """
    if not isinstance(payload, dict):
        return None
    updated = _label_of(payload, "updated")
    content = _label_of(payload, "content")
    if not updated or not content:
        return None
    body = clean_body(content, max_chars=body_max_chars)
    if not body:
        return None
    try:
        review_date = to_business_date(updated, tz_name=tz_name)
    except ValueError:
        return None

    author_hash = hash_author(_author_identifier(payload))
    summary = make_summary_60(body, limit=summary_max_chars)
    dedup_hash = compute_dedup_hash(
        product_id=product_id, author_hash=author_hash, review_date=review_date, body=body
    )
    return {
        "product_id": product_id,
        "source": APPSTORE_REVIEW_SOURCE,
        "channel": CHANNEL_APPSTORE,
        "source_ref": source_ref,
        "source_url": _source_url(payload, track_id=track_id, country=country),
        "author_hash": author_hash,
        "rating": _parse_rating(payload),
        "body": body,
        "summary_60": summary,
        "lang": "zh",
        "review_date": review_date,
        "published_raw": updated,
        "app_version": _label_of(payload, "im:version"),
        "theme_id": None,
        "embedding": None,
        "env": env,
        "dedup_hash": dedup_hash,
    }
