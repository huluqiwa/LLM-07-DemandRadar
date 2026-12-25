"""一句话定义候选的纯函数：证据摘要拼装、提示词占位替换、输出解析与护栏校验。

对应 DR-022 §5：只送 `summary_60`、最多 8 条 / 总长 ≤ 上限；模型必须输出 JSON，
`evidence_ids` 必须是该簇真实成员；含 HTML/脚本或超长一律判无效（由服务层丢弃重试）。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

#: 单条证据摘要展示上限（与 evidence.summary_60 对齐）。
SUMMARY_CHAR_LIMIT = 60

_PLACEHOLDER_RE = re.compile(r"\{(theme|category|evidence_block|max_chars)\}")
_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)


class OneLinerValidationError(ValueError):
    """模型输出未通过格式/引用/护栏校验；`reason` 为稳定的短错误码。"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class EvidenceSnippet:
    """送模型的一条证据摘要（不含评论正文）。"""

    evidence_id: int
    summary: str


@dataclass(frozen=True, slots=True)
class OneLinerCandidate:
    """通过校验的一句话定义候选。"""

    one_liner: str
    evidence_ids: tuple[int, ...]


def normalize_summary(text: str | None) -> str:
    """折叠空白并截断到 60 字；空摘要返回空串。"""
    if not text:
        return ""
    collapsed = " ".join(text.split())
    return collapsed[:SUMMARY_CHAR_LIMIT]


def build_evidence_snippets(
    evidences: Sequence[tuple[int, str | None]],
    *,
    max_evidence: int,
    max_input_chars: int,
) -> list[EvidenceSnippet]:
    """从按 ID 升序的证据里挑出送模型的前若干条摘要，遵守条数与总长上限。

    参数:
        evidences: `(evidence_id, summary_60)` 序列（应按 evidence_id 升序）。
        max_evidence: 最多送几条（配置限制 ≤8）。
        max_input_chars: 拼成 `[E<id>] 摘要` 块后的总字符上限（含换行）。
    返回:
        选中的 `EvidenceSnippet` 列表；摘要为空或会超总长的条目跳过。
    """
    snippets: list[EvidenceSnippet] = []
    used_chars = 0
    for evidence_id, raw_summary in evidences:
        if len(snippets) >= max_evidence:
            break
        summary = normalize_summary(raw_summary)
        if not summary:
            continue
        line = f"[E{int(evidence_id)}] {summary}"
        extra = len(line) + (1 if snippets else 0)
        if used_chars + extra > max_input_chars:
            continue
        snippets.append(EvidenceSnippet(evidence_id=int(evidence_id), summary=summary))
        used_chars += extra
    return snippets


def format_evidence_block(snippets: Sequence[EvidenceSnippet]) -> str:
    """把摘要列表拼成模板里的 `evidence_block`（每条一行 `[E<id>] 摘要`）。"""
    return "\n".join(f"[E{s.evidence_id}] {s.summary}" for s in snippets)


def render_one_liner_prompt(
    template: str,
    *,
    theme: str,
    category: str,
    evidence_block: str,
    max_chars: int,
) -> str:
    """单次扫描替换模板占位符（不做 str.format，避免 JSON 花括号被误解析）。"""
    values: Mapping[str, str] = {
        "theme": theme,
        "category": category,
        "evidence_block": evidence_block,
        "max_chars": str(max_chars),
    }
    return _PLACEHOLDER_RE.sub(lambda m: values[m.group(1)], template)


def _extract_json_object(content: str) -> dict[str, object]:
    """从模型文本中提取 JSON 对象：支持裸 JSON、Markdown 围栏、前后带少量说明。"""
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
    raise OneLinerValidationError("invalid_json")


def _validate_text(raw: object, max_chars: int) -> str:
    """校验 one_liner：非空、未超长、不含 HTML/脚本。"""
    if not isinstance(raw, str):
        raise OneLinerValidationError("missing_one_liner")
    text = " ".join(raw.split())
    if not text:
        raise OneLinerValidationError("missing_one_liner")
    if len(text) > max_chars:
        raise OneLinerValidationError("one_liner_too_long")
    lowered = text.lower()
    if "<" in text or ">" in text or "javascript:" in lowered:
        raise OneLinerValidationError("forbidden_content")
    if any(ord(ch) < 32 for ch in text):
        raise OneLinerValidationError("forbidden_content")
    return text


def _validate_evidence_ids(raw: object, allowed_ids: frozenset[int]) -> tuple[int, ...]:
    """校验 evidence_ids：非空整数数组，且每个 ID 都属于本簇真实成员。"""
    if not isinstance(raw, list) or not raw:
        raise OneLinerValidationError("invalid_evidence_ids")
    ids: list[int] = []
    seen: set[int] = set()
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int):
            raise OneLinerValidationError("invalid_evidence_ids")
        if item not in seen:
            seen.add(item)
            ids.append(item)
    if any(i not in allowed_ids for i in ids):
        raise OneLinerValidationError("citation_not_member")
    return tuple(ids)


def parse_one_liner_response(
    content: str,
    *,
    allowed_evidence_ids: Sequence[int],
    max_chars: int,
) -> OneLinerCandidate:
    """解析并校验模型输出；任何不合规抛 `OneLinerValidationError`。

    参数:
        content: 模型返回的原始文本。
        allowed_evidence_ids: 本簇真实成员证据 ID（引用不在其中即判无效）。
        max_chars: one_liner 最大字符数。
    返回:
        `OneLinerCandidate`。
    异常:
        OneLinerValidationError: `reason` ∈ invalid_json / missing_one_liner /
            one_liner_too_long / forbidden_content / invalid_evidence_ids / citation_not_member。
    """
    data = _extract_json_object(content)
    text = _validate_text(data.get("one_liner"), max_chars)
    allowed = frozenset(int(i) for i in allowed_evidence_ids)
    ids = _validate_evidence_ids(data.get("evidence_ids"), allowed)
    return OneLinerCandidate(one_liner=text, evidence_ids=ids)
