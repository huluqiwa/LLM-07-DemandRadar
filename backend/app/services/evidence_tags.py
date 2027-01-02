"""DR-053 结构化需求标签：规则预筛 + 离线 LLM 抽取、审核与公开聚合。

包含 `evidence_tag`（标签本体）与 `evidence_tag_processed`（抽取进度标记）。

边界：
- 只处理已发布簇最新快照冻结的成员证据，或显式 evidence_ids；
- 模型只接收脱敏后的 `summary_60`，不接收 `body`；落库只存结构化值与 ≤60 字 quote；
- 每条标签必须通过 evidence_id/quote/长度/字符护栏；不合规丢弃，不编造；
- 只有 `approved` 标签进入公开机会简报；审核/合并后失效公共缓存。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_event
from app.config import get_settings
from app.evidence_tags_config import EvidenceTagsConfig, get_evidence_tags_config
from app.llm import LLMClient, LLMError, append_trace_line
from app.models.catalog import Evidence, Product
from app.models.evidence_tags import EvidenceTag, EvidenceTagProcessed
from app.models.theme import Cluster, ClusterEvidence, ClusterVersion
from app.paths import find_prompt_file, resolve_runtime_path

logger = logging.getLogger(__name__)

TAG_TYPE_LABELS: dict[str, str] = {
    "jtbd": "任务场景",
    "trigger": "触发时机",
    "workaround": "现有替代",
    "switching_intent": "迁移意图",
    "requested_feature": "功能诉求",
    "willingness_to_pay": "支付意愿",
    "segment": "人群细分",
}

_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)
_PLACEHOLDER_RE = re.compile(
    r"\{(tag_types|evidence_block|max_tags|max_value_chars|max_quote_chars)\}"
)


class EvidenceTagError(Exception):
    """标签业务错误基类。"""

    status_code: int = 422
    code: str = "invalid_request"
    default_message: str = "标签请求不合法"

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)


class EvidenceTagNotFoundError(EvidenceTagError):
    status_code = 404
    code = "not_found"
    default_message = "标签不存在"


class EvidenceTagValidationError(EvidenceTagError):
    code = "invalid_tag"
    default_message = "标签校验失败"


@dataclass(frozen=True, slots=True)
class EvidenceInput:
    """送抽取的一条证据（仅脱敏摘要与元数据，不含正文）。"""

    id: int
    product_name: str
    rating: int | None
    review_date: Any
    summary: str


@dataclass(frozen=True, slots=True)
class ExtractedTag:
    """通过校验的候选标签。"""

    evidence_id: int
    tag_type: str
    value: str
    quote_60: str
    confidence: str
    method: str


@dataclass(frozen=True, slots=True)
class TagExtractionSummary:
    """一次抽取批处理结果。"""

    status: str
    evidence_total: int
    tags_created: int
    tags_skipped: int
    rule_tags: int
    llm_batches: int
    llm_failed: int
    trace_id: str = ""


@dataclass(frozen=True, slots=True)
class AdminTagRow:
    """后台审核列表行。"""

    id: int
    evidence_id: int
    tag_type: str
    tag_label: str
    value: str
    quote_60: str
    confidence: str
    method: str
    status: str
    product_name: str
    summary_60: str
    rating: int | None
    review_date: Any
    created_at: datetime


@dataclass(frozen=True, slots=True)
class TagSummaryItem:
    """公开机会简报的标签聚合项。"""

    tag_type: str
    label: str
    value: str
    evidence_count: int
    evidence_ids: list[int]


def _normalize(text: str) -> str:
    """折叠空白并去首尾空白。"""
    return " ".join(text.split()).strip()


def redact_pii(text: str, config: EvidenceTagsConfig) -> str:
    """按配置正则把摘要中的联系方式/证件号替换为 `[已隐藏]`。"""
    result = _normalize(text)
    for pattern in config.pii_patterns:
        result = re.sub(pattern, "[已隐藏]", result)
    return result


def _has_forbidden_chars(text: str) -> bool:
    """拒绝 HTML/脚本/控制与格式字符（含 DEL、bidi 等）。"""
    if "<" in text or ">" in text or "javascript:" in text.lower():
        return True
    return any(unicodedata.category(ch).startswith("C") for ch in text)


def _clean_value(raw: Any, max_chars: int) -> str | None:
    """清洗并校验标签值；非法返回 None。"""
    if not isinstance(raw, str):
        return None
    value = _normalize(raw)
    if not value or len(value) > max_chars or _has_forbidden_chars(value):
        return None
    return value


def _clean_quote(raw: Any, max_chars: int, summary: str) -> str | None:
    """校验 quote 必须是对应脱敏摘要的连续子串。"""
    if not isinstance(raw, str):
        return None
    quote = _normalize(raw)
    if not quote or len(quote) > max_chars or _has_forbidden_chars(quote):
        return None
    if quote not in summary:
        return None
    return quote


def rule_extract(summary: str, config: EvidenceTagsConfig) -> list[ExtractedTag]:
    """按配置正则做规则预筛，返回候选标签（method=rule）。"""
    tags: list[ExtractedTag] = []
    seen: set[tuple[str, str]] = set()
    for tag_type, patterns in config.rule_patterns.items():
        for pattern in patterns:
            for match in re.finditer(pattern, summary):
                value = _clean_value(match.group(0), config.max_value_chars)
                if value is None:
                    continue
                quote = _clean_quote(
                    value[: config.max_quote_chars], config.max_quote_chars, summary
                )
                if quote is None:
                    continue
                key = (tag_type, value)
                if key in seen:
                    continue
                seen.add(key)
                tags.append(
                    ExtractedTag(
                        evidence_id=0,
                        tag_type=tag_type,
                        value=value,
                        quote_60=quote,
                        confidence="medium",
                        method="rule",
                    )
                )
    return tags[: config.max_tags_per_evidence]


def build_evidence_block(rows: Sequence[EvidenceInput], config: EvidenceTagsConfig) -> str:
    """拼装送模型的证据块；摘要已脱敏并截断到 max_evidence_chars。"""
    lines: list[str] = []
    for row in rows:
        summary = redact_pii(row.summary, config)[: config.max_evidence_chars]
        product_name = _normalize(row.product_name)
        product_name = "".join(
            ch for ch in product_name if not unicodedata.category(ch).startswith("C")
        )[:40]
        rating = row.rating if row.rating is not None else "-"
        review_date = row.review_date.isoformat() if hasattr(row.review_date, "isoformat") else "-"
        lines.append(
            f"[E{row.id}] 产品={product_name} 星级={rating} 日期={review_date} 摘要={summary}"
        )
    return "\n".join(lines)


def render_tags_prompt(template: str, *, evidence_block: str, config: EvidenceTagsConfig) -> str:
    """替换提示词占位符（不做 str.format，避免 JSON 花括号被误解析）。"""
    values = {
        "tag_types": "\n".join(
            f"- {tag_type}: {TAG_TYPE_LABELS.get(tag_type, tag_type)}"
            for tag_type in config.tag_types
        ),
        "evidence_block": evidence_block,
        "max_tags": str(config.max_tags_per_evidence),
        "max_value_chars": str(config.max_value_chars),
        "max_quote_chars": str(config.max_quote_chars),
    }
    return _PLACEHOLDER_RE.sub(lambda match: values[match.group(1)], template)


def _extract_json_object(content: str) -> dict[str, Any]:
    """从模型回复中提取 JSON 对象；支持围栏与前后少量说明。"""
    text = content.strip()
    fenced = _FENCE_RE.match(text)
    if fenced:
        text = fenced.group(1).strip()
    candidates = [text]
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict):
            return data
    raise EvidenceTagValidationError("invalid_json")


def parse_tags_response(
    content: str,
    *,
    allowed_summaries: dict[int, str],
    config: EvidenceTagsConfig,
) -> tuple[list[ExtractedTag], int]:
    """解析并校验模型输出，返回（通过标签, 被丢弃条数）。

    校验：JSON 对象、tags 数组、evidence_id 属于本批、tag_type 合法、
    value/quote 长度与字符合法、quote 是摘要连续子串、每条证据最多 N 个标签。
    """
    data = _extract_json_object(content)
    raw_tags = data.get("tags")
    if not isinstance(raw_tags, list):
        raise EvidenceTagValidationError("missing_tags")
    accepted: list[ExtractedTag] = []
    rejected = 0
    seen: set[tuple[int, str, str]] = set()
    per_evidence: dict[int, int] = defaultdict(int)
    for item in raw_tags:
        if not isinstance(item, dict):
            rejected += 1
            continue
        evidence_id_raw = item.get("evidence_id")
        if isinstance(evidence_id_raw, bool) or not isinstance(evidence_id_raw, int):
            rejected += 1
            continue
        evidence_id = int(evidence_id_raw)
        summary = allowed_summaries.get(evidence_id)
        if summary is None:
            rejected += 1
            continue
        tag_type = item.get("tag_type")
        if not isinstance(tag_type, str) or tag_type not in config.tag_types:
            rejected += 1
            continue
        value = _clean_value(item.get("value"), config.max_value_chars)
        if value is None:
            rejected += 1
            continue
        quote = _clean_quote(item.get("quote"), config.max_quote_chars, summary)
        if quote is None:
            rejected += 1
            continue
        confidence = item.get("confidence")
        if confidence not in ("high", "medium", "low"):
            rejected += 1
            continue
        key = (evidence_id, tag_type, value)
        if key in seen:
            rejected += 1
            continue
        if per_evidence[evidence_id] >= config.max_tags_per_evidence:
            rejected += 1
            continue
        seen.add(key)
        per_evidence[evidence_id] += 1
        accepted.append(
            ExtractedTag(
                evidence_id=evidence_id,
                tag_type=tag_type,
                value=value,
                quote_60=quote,
                confidence=str(confidence),
                method="llm",
            )
        )
    return accepted, rejected


async def _published_evidence_ids(session: AsyncSession) -> list[int]:
    """取已发布簇最新快照冻结的 evidence_ids 并集。"""
    latest = (
        select(
            ClusterVersion.cluster_id.label("cluster_id"),
            func.max(ClusterVersion.version).label("version"),
        )
        .join(Cluster, Cluster.id == ClusterVersion.cluster_id)
        .where(Cluster.status == "published")
        .group_by(ClusterVersion.cluster_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(ClusterVersion.cluster_id, ClusterVersion.snapshot).join(
                latest,
                (ClusterVersion.cluster_id == latest.c.cluster_id)
                & (ClusterVersion.version == latest.c.version),
            )
        )
    ).all()
    ids: set[int] = set()
    missing_clusters: set[int] = set()
    for cluster_id, snapshot in rows:
        raw = snapshot.get("evidence_ids") if isinstance(snapshot, dict) else None
        if not isinstance(raw, list):
            missing_clusters.add(int(cluster_id))
            continue
        for item in raw:
            if isinstance(item, int) and not isinstance(item, bool) and item > 0:
                ids.add(item)
    if missing_clusters:
        fallback = (
            await session.execute(
                select(ClusterEvidence.evidence_id).where(
                    ClusterEvidence.cluster_id.in_(missing_clusters)
                )
            )
        ).scalars()
        ids.update(int(item) for item in fallback if int(item) > 0)
    return sorted(ids)


async def _load_evidence_inputs(
    session: AsyncSession,
    *,
    evidence_ids: Sequence[int] | None,
    limit: int | None,
    config: EvidenceTagsConfig,
    llm_enabled: bool = True,
) -> list[EvidenceInput]:
    """加载待抽取证据（只 SELECT 摘要与元数据，不读 body）。

    LLM 模式只跳过 success；规则-only 模式跳过全部已标记（含 rules_only），
    以便 `--no-llm --limit` 分批推进；后续 LLM 模式仍可补抽 rules_only 证据。
    """
    ids = list(evidence_ids) if evidence_ids is not None else await _published_evidence_ids(session)
    if not ids:
        return []
    processed = select(EvidenceTagProcessed.evidence_id)
    if llm_enabled:
        processed = processed.where(EvidenceTagProcessed.status == "success")
    stmt = (
        select(
            Evidence.id,
            Evidence.summary_60,
            Evidence.rating,
            Evidence.review_date,
            Product.name,
        )
        .join(Product, Product.id == Evidence.product_id)
        .where(
            Evidence.id.in_(ids),
            Evidence.summary_60.is_not(None),
            func.length(func.btrim(Evidence.summary_60)) > 0,
            ~Evidence.id.in_(processed),
        )
        .order_by(Evidence.id.asc())
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    rows = (await session.execute(stmt)).all()
    result: list[EvidenceInput] = []
    for row in rows:
        summary = redact_pii(str(row[1]), config)[: config.max_evidence_chars]
        if not summary:
            continue
        result.append(
            EvidenceInput(
                id=int(row[0]),
                product_name=str(row[4]),
                rating=int(row[2]) if row[2] is not None else None,
                review_date=row[3],
                summary=summary,
            )
        )
    return result


async def _mark_processed(
    session: AsyncSession,
    rows: Sequence[EvidenceInput],
    *,
    status: str,
    existing: set[tuple[int, str, str]],
    commit: bool = True,
) -> None:
    """记录已抽取证据，避免重复调用模型并支持 bulk 分批推进。"""
    for row in rows:
        tag_count = sum(1 for key in existing if key[0] == row.id)
        marker = await session.get(EvidenceTagProcessed, row.id)
        if marker is None:
            session.add(
                EvidenceTagProcessed(
                    evidence_id=row.id,
                    status=status,
                    tag_count=tag_count,
                )
            )
        else:
            marker.status = status
            marker.tag_count = tag_count
    if commit:
        await session.commit()


def _append_extraction_trace(
    cfg: EvidenceTagsConfig,
    *,
    trace_id: str,
    model: str | None,
    prompt_version: str,
    batch_index: int,
    batch: Sequence[EvidenceInput],
    latency_ms: int,
    citation_ok: bool,
    rejected: int,
    tags_created: int,
    error: str | None = None,
) -> None:
    """写一行模型调用观测日志；只记元数据，不记 prompt/正文/原始输出。"""
    try:
        append_trace_line(
            resolve_runtime_path(cfg.trace_path),
            {
                "ts": datetime.now(UTC).isoformat(),
                "trace_id": trace_id,
                "task": "evidence_tags",
                "model": model or "default",
                "prompt": cfg.prompt_file,
                "prompt_version": prompt_version,
                "input_tokens": None,
                "batch": batch_index,
                "evidence_count": len(batch),
                "latency_ms": latency_ms,
                "citation_ok": citation_ok,
                "rejected": rejected,
                "tags_created": tags_created,
                "error": error,
            },
        )
    except Exception as exc:  # noqa: BLE001 - 观测失败不阻断抽取
        logger.warning("evidence tags trace append failed: %s", type(exc).__name__)


async def extract_evidence_tags(
    session: AsyncSession,
    *,
    llm: LLMClient | None = None,
    evidence_ids: Sequence[int] | None = None,
    limit: int | None = None,
    config: EvidenceTagsConfig | None = None,
    model: str | None = None,
) -> TagExtractionSummary:
    """离线抽取标签：规则预筛 + LLM 批处理；写入 pending，幂等跳过已有键。

    规则阶段先提交；规则-only 写 rules_only 标记（后续 LLM 仍可补抽）；每批 LLM
    成功后提交该批标签与 success 标记；失败批次回滚且不标记，便于下次重试。
    """
    cfg = config or get_evidence_tags_config()
    trace_id = uuid4().hex
    if not cfg.enabled:
        return TagExtractionSummary("disabled", 0, 0, 0, 0, 0, 0, trace_id)
    settings = get_settings()
    effective_model = model or settings.llm_model_fast or None
    rows = await _load_evidence_inputs(
        session,
        evidence_ids=evidence_ids,
        limit=limit,
        config=cfg,
        llm_enabled=llm is not None,
    )
    if not rows:
        return TagExtractionSummary("success", 0, 0, 0, 0, 0, 0, trace_id)

    row_ids = [row.id for row in rows]
    existing_rows = (
        await session.execute(
            select(EvidenceTag.evidence_id, EvidenceTag.tag_type, EvidenceTag.value).where(
                EvidenceTag.evidence_id.in_(row_ids)
            )
        )
    ).all()
    existing: set[tuple[int, str, str]] = {
        (int(eid), str(tag_type), str(value)) for eid, tag_type, value in existing_rows
    }
    created = 0
    skipped = 0
    rule_created = 0
    added_keys: list[tuple[int, str, str]] = []

    def _add(tag: ExtractedTag) -> bool:
        nonlocal created, skipped
        key = (tag.evidence_id, tag.tag_type, tag.value)
        if key in existing:
            skipped += 1
            return False
        if sum(1 for item in existing if item[0] == tag.evidence_id) >= cfg.max_tags_per_evidence:
            skipped += 1
            return False
        existing.add(key)
        added_keys.append(key)
        session.add(
            EvidenceTag(
                evidence_id=tag.evidence_id,
                tag_type=tag.tag_type,
                value=tag.value,
                quote_60=tag.quote_60,
                confidence=tag.confidence,
                method=tag.method,
                status="pending",
            )
        )
        created += 1
        return True

    for row in rows:
        for rule_tag in rule_extract(row.summary, cfg):
            if _add(
                ExtractedTag(
                    evidence_id=row.id,
                    tag_type=rule_tag.tag_type,
                    value=rule_tag.value,
                    quote_60=rule_tag.quote_60,
                    confidence=rule_tag.confidence,
                    method="rule",
                )
            ):
                rule_created += 1

    # 规则结果先落库，避免 LLM 调用期间长事务/进程中断丢掉规则标签。
    if created > 0:
        await session.commit()

    llm_batches = 0
    llm_failed = 0
    if llm is None:
        # 规则-only 写 rules_only 标记让 --limit 可推进；LLM 模式仍会重选并补抽。
        await _mark_processed(session, rows, status="rules_only", existing=existing)
        return TagExtractionSummary(
            status="success",
            evidence_total=len(rows),
            tags_created=created,
            tags_skipped=skipped,
            rule_tags=rule_created,
            llm_batches=0,
            llm_failed=0,
            trace_id=trace_id,
        )

    template = find_prompt_file(cfg.prompt_file).read_text(encoding="utf-8")
    prompt_version = hashlib.sha256(template.encode("utf-8")).hexdigest()[:12]
    for batch_index, start in enumerate(range(0, len(rows), cfg.batch_size), start=1):
        batch = rows[start : start + cfg.batch_size]
        llm_batches += 1
        summaries = {row.id: row.summary for row in batch}
        block = build_evidence_block(batch, cfg)
        prompt = render_tags_prompt(template, evidence_block=block, config=cfg)
        started = time.monotonic()
        created_before = created
        skipped_before = skipped
        added_start = len(added_keys)
        try:
            content = await llm.chat(
                [{"role": "user", "content": prompt}],
                model=effective_model,
                temperature=settings.llm_temperature,
            )
            tags, rejected = parse_tags_response(content, allowed_summaries=summaries, config=cfg)
            if rejected:
                logger.info("evidence tags batch rejected=%d", rejected)
            for tag in tags:
                _add(tag)
            await _mark_processed(session, batch, status="success", existing=existing, commit=False)
            await session.commit()
            _append_extraction_trace(
                cfg,
                trace_id=trace_id,
                model=effective_model,
                prompt_version=prompt_version,
                batch_index=batch_index,
                batch=batch,
                latency_ms=int((time.monotonic() - started) * 1000),
                citation_ok=(rejected == 0),
                rejected=rejected,
                tags_created=created - created_before,
            )
        except (LLMError, EvidenceTagValidationError) as exc:
            await session.rollback()
            for key in added_keys[added_start:]:
                existing.discard(key)
            del added_keys[added_start:]
            created = created_before
            skipped = skipped_before
            llm_failed += 1
            logger.warning("evidence tags batch failed: %s", exc)
            _append_extraction_trace(
                cfg,
                trace_id=trace_id,
                model=effective_model,
                prompt_version=prompt_version,
                batch_index=batch_index,
                batch=batch,
                latency_ms=int((time.monotonic() - started) * 1000),
                citation_ok=False,
                rejected=0,
                tags_created=0,
                error=str(exc)[:200],
            )
        except Exception as exc:  # noqa: BLE001 - 单批失败不阻塞规则结果
            await session.rollback()
            for key in added_keys[added_start:]:
                existing.discard(key)
            del added_keys[added_start:]
            created = created_before
            skipped = skipped_before
            llm_failed += 1
            logger.warning("evidence tags batch unexpected error: %s", type(exc).__name__)
            _append_extraction_trace(
                cfg,
                trace_id=trace_id,
                model=effective_model,
                prompt_version=prompt_version,
                batch_index=batch_index,
                batch=batch,
                latency_ms=int((time.monotonic() - started) * 1000),
                citation_ok=False,
                rejected=0,
                tags_created=0,
                error=type(exc).__name__,
            )

    if llm_failed == 0:
        status = "success"
    elif created > 0:
        status = "partial"
    else:
        status = "degraded"
    return TagExtractionSummary(
        status=status,
        evidence_total=len(rows),
        tags_created=created,
        tags_skipped=skipped,
        rule_tags=rule_created,
        llm_batches=llm_batches,
        llm_failed=llm_failed,
        trace_id=trace_id,
    )


async def list_admin_tags(
    session: AsyncSession,
    *,
    status: str | None = None,
    tag_type: str | None = None,
    limit: int = 50,
) -> list[AdminTagRow]:
    """后台标签列表（默认全部状态；按创建时间倒序）。"""
    stmt = (
        select(
            EvidenceTag,
            Evidence.summary_60,
            Evidence.rating,
            Evidence.review_date,
            Product.name,
        )
        .join(Evidence, Evidence.id == EvidenceTag.evidence_id)
        .join(Product, Product.id == Evidence.product_id)
    )
    if status is not None:
        stmt = stmt.where(EvidenceTag.status == status)
    if tag_type is not None:
        stmt = stmt.where(EvidenceTag.tag_type == tag_type)
    stmt = stmt.order_by(EvidenceTag.created_at.desc(), EvidenceTag.id.desc()).limit(limit)
    rows = (await session.execute(stmt)).all()
    return [
        AdminTagRow(
            id=int(tag.id),
            evidence_id=int(tag.evidence_id),
            tag_type=str(tag.tag_type),
            tag_label=TAG_TYPE_LABELS.get(str(tag.tag_type), str(tag.tag_type)),
            value=str(tag.value),
            quote_60=str(tag.quote_60),
            confidence=str(tag.confidence),
            method=str(tag.method),
            status=str(tag.status),
            product_name=str(product_name),
            summary_60=str(summary),
            rating=int(rating) if rating is not None else None,
            review_date=review_date,
            created_at=tag.created_at,
        )
        for tag, summary, rating, review_date, product_name in rows
    ]


async def count_admin_tags(
    session: AsyncSession,
    *,
    status: str | None = None,
    tag_type: str | None = None,
) -> int:
    """统计后台标签总数（与列表相同筛选）。"""
    stmt = select(func.count()).select_from(EvidenceTag)
    if status is not None:
        stmt = stmt.where(EvidenceTag.status == status)
    if tag_type is not None:
        stmt = stmt.where(EvidenceTag.tag_type == tag_type)
    return int((await session.execute(stmt)).scalar_one())


async def review_tag(
    session: AsyncSession,
    *,
    tag_id: int,
    status: str,
    admin_id: int,
) -> EvidenceTag:
    """批准/拒绝标签；幂等并失效公共缓存。"""
    if status not in ("approved", "rejected"):
        raise EvidenceTagValidationError("status 只能为 approved 或 rejected")
    tag = await session.get(EvidenceTag, tag_id)
    if tag is None:
        raise EvidenceTagNotFoundError()
    noop = tag.status == status
    if not noop:
        tag.status = status
        tag.reviewed_by = admin_id
        tag.reviewed_at = datetime.now(UTC)
        await session.commit()
    # 幂等重复请求也失效缓存/留痕，避免首次缓存失效失败后无法补救。
    await _invalidate_caches()
    write_audit_event(
        "evidence_tag_reviewed",
        result="success",
        user_id=admin_id,
        role="admin",
        method="PATCH",
        path=f"/api/admin/evidence-tags/{tag_id}",
        reason=f"tag_id={tag_id};status={status};noop={'1' if noop else '0'}",
    )
    return tag


async def merge_tags(
    session: AsyncSession,
    *,
    tag_type: str,
    source_values: Sequence[str],
    target_value: str,
    admin_id: int,
) -> tuple[int, int]:
    """把同类型的多个同义值合并到 target_value；返回（更新数, 去重删除数）。"""
    if tag_type not in TAG_TYPE_LABELS:
        raise EvidenceTagValidationError("未知标签类型")
    cfg = get_evidence_tags_config()
    cleaned_sources: list[str] = []
    for item in source_values:
        value = _clean_value(item, cfg.max_value_chars)
        if value and value not in cleaned_sources:
            cleaned_sources.append(value)
    target = _clean_value(target_value, cfg.max_value_chars)
    if not cleaned_sources or target is None:
        raise EvidenceTagValidationError("source_values 与 target_value 不合法")
    rows = (
        (
            await session.execute(
                select(EvidenceTag)
                .where(
                    EvidenceTag.tag_type == tag_type,
                    EvidenceTag.value.in_(cleaned_sources),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    evidence_ids = sorted({int(row.evidence_id) for row in rows})
    existing_by_evidence: dict[int, EvidenceTag] = {}
    if evidence_ids:
        existing_rows = (
            (
                await session.execute(
                    select(EvidenceTag).where(
                        EvidenceTag.tag_type == tag_type,
                        EvidenceTag.value == target,
                        EvidenceTag.evidence_id.in_(evidence_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        existing_by_evidence = {int(row.evidence_id): row for row in existing_rows}
    updated = 0
    deleted = 0
    for row in rows:
        if row.value == target:
            continue
        existing = existing_by_evidence.get(int(row.evidence_id))
        if existing is not None:
            if row.status == "approved" and existing.status != "approved":
                existing.status = "approved"
                existing.reviewed_by = admin_id
                existing.reviewed_at = datetime.now(UTC)
            await session.delete(row)
            deleted += 1
        else:
            row.value = target
            existing_by_evidence[int(row.evidence_id)] = row
            updated += 1
    await session.commit()
    await _invalidate_caches()
    write_audit_event(
        "evidence_tags_merged",
        result="success",
        user_id=admin_id,
        role="admin",
        method="POST",
        path="/api/admin/evidence-tags/merge",
        reason=(
            f"tag_type={tag_type};target={target[:40]};sources={len(cleaned_sources)};"
            f"updated={updated};deleted={deleted}"
        ),
    )
    return updated, deleted


async def get_approved_tag_summary(
    session: AsyncSession,
    *,
    evidence_ids: Sequence[int],
    max_evidence_ids: int = 20,
) -> list[TagSummaryItem]:
    """聚合指定证据的已批准标签（按类型/值分组，按证据数降序）。"""
    ids = sorted({int(item) for item in evidence_ids if int(item) > 0})
    if not ids:
        return []
    rows = (
        await session.execute(
            select(
                EvidenceTag.tag_type,
                EvidenceTag.value,
                EvidenceTag.evidence_id,
            )
            .where(
                EvidenceTag.evidence_id.in_(ids),
                EvidenceTag.status == "approved",
            )
            .order_by(EvidenceTag.tag_type.asc(), EvidenceTag.value.asc())
        )
    ).all()
    grouped: dict[tuple[str, str], set[int]] = defaultdict(set)
    for tag_type, value, evidence_id in rows:
        grouped[(str(tag_type), str(value))].add(int(evidence_id))
    items = [
        TagSummaryItem(
            tag_type=tag_type,
            label=TAG_TYPE_LABELS.get(tag_type, tag_type),
            value=value,
            evidence_count=len(evidence_set),
            evidence_ids=sorted(evidence_set)[:max_evidence_ids],
        )
        for (tag_type, value), evidence_set in grouped.items()
    ]
    type_order = {tag_type: idx for idx, tag_type in enumerate(TAG_TYPE_LABELS)}
    items.sort(
        key=lambda item: (
            -item.evidence_count,
            type_order.get(item.tag_type, 99),
            item.value,
        )
    )
    return items


async def _invalidate_caches() -> None:
    """审核/合并后失效公共缓存；失败只记 warning。"""
    try:
        from app.services.cache_invalidation import invalidate_public_caches

        await invalidate_public_caches(reason="evidence_tag_review")
    except Exception as exc:  # noqa: BLE001 - 缓存失效失败不阻断审核
        logger.warning("evidence tag cache invalidation failed: %s", type(exc).__name__)
