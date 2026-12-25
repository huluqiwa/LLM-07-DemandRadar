"""主题归类的规则匹配纯函数（DR-021）。

所有规则（关键词 / 正则 / 优先级）来自数据库 `theme` 表（初始值由
`config/themes.seed.yaml` 经 `themes seed` 灌入），本模块不包含任何词表字面量。
匹配流程：文本归一 → 逐主题收集命中 → 按 (priority, 命中数, theme_id) 仲裁 → 产出审计结构。
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ThemeRule:
    """一条主题规则（由服务层从 `theme` 表映射而来）。"""

    id: int
    code: str
    priority: int
    keywords: tuple[str, ...] = ()
    regex_patterns: tuple[str, ...] = ()
    is_active: bool = True


@dataclass(frozen=True, slots=True)
class ThemeHit:
    """一个主题对一条证据的命中结果。`hits` 形如 `keyword:<原词>` / `regex:<模式>`。"""

    theme_id: int
    code: str
    priority: int
    hits: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Classification:
    """一条证据的归类结论：`winner` 为空表示未命中；`matched` 按仲裁顺序排好（第一个即 winner）。"""

    winner: ThemeHit | None
    matched: tuple[ThemeHit, ...]


@dataclass(frozen=True, slots=True)
class CompiledTheme:
    """预处理后的主题：关键词已归一，正则已编译（非法正则被跳过）。"""

    rule: ThemeRule
    keywords: tuple[tuple[str, str], ...]
    regexes: tuple[re.Pattern[str], ...]


def normalize_text(text: str) -> str:
    """把文本做 NFKC 归一并统一小写（全角转半角、大小写不敏感）。

    参数:
        text: 原始文本。
    返回:
        归一后的文本。
    """
    return unicodedata.normalize("NFKC", text).casefold()


def compile_rules(themes: Sequence[ThemeRule]) -> tuple[CompiledTheme, ...]:
    """把主题规则预处理成可快速匹配的形式。

    规则：`is_active=False` 的主题不参与；空白关键词被忽略；无法编译的正则跳过并写 warning
    （不影响同主题其它规则，也不中断整批归类）。

    参数:
        themes: 主题规则序列。
    返回:
        预处理后的主题元组（保持入参顺序）。
    """
    compiled: list[CompiledTheme] = []
    for rule in themes:
        if not rule.is_active:
            continue
        keywords: list[tuple[str, str]] = []
        for raw in rule.keywords:
            normalized = normalize_text(raw).strip()
            if normalized:
                keywords.append((raw, normalized))
        regexes: list[re.Pattern[str]] = []
        for pattern in rule.regex_patterns:
            if not pattern.strip():
                continue
            try:
                regexes.append(re.compile(pattern, re.IGNORECASE))
            except re.error as exc:
                logger.warning(
                    "skip invalid theme regex: theme=%s pattern=%r error=%s",
                    rule.code,
                    pattern,
                    exc,
                )
        compiled.append(CompiledTheme(rule=rule, keywords=tuple(keywords), regexes=tuple(regexes)))
    return tuple(compiled)


def match_theme(normalized_text: str, compiled: CompiledTheme) -> tuple[str, ...]:
    """计算单个主题对归一文本的全部命中方式。

    参数:
        normalized_text: 已 `normalize_text` 的文本。
        compiled: 预处理后的主题。
    返回:
        命中方式元组（关键词在前、正则在后）；无命中为空元组。
    """
    hits: list[str] = [
        f"keyword:{raw}" for raw, norm in compiled.keywords if norm in normalized_text
    ]
    hits.extend(f"regex:{p.pattern}" for p in compiled.regexes if p.search(normalized_text))
    return tuple(hits)


def _arbitration_key(hit: ThemeHit) -> tuple[int, int, int]:
    """仲裁排序键：priority 降序 → 命中条数降序 → theme_id 升序（确定性）。"""
    return (-hit.priority, -len(hit.hits), hit.theme_id)


def classify_text(text: str, compiled: Sequence[CompiledTheme]) -> Classification:
    """对一条文本执行全部主题匹配并仲裁出唯一主题。

    参数:
        text: 证据正文。
        compiled: `compile_rules` 的输出。
    返回:
        Classification；空文本直接判未命中。
    """
    normalized = normalize_text(text or "")
    if not normalized.strip():
        return Classification(winner=None, matched=())
    hits: list[ThemeHit] = []
    for item in compiled:
        found = match_theme(normalized, item)
        if found:
            hits.append(
                ThemeHit(
                    theme_id=item.rule.id,
                    code=item.rule.code,
                    priority=item.rule.priority,
                    hits=found,
                )
            )
    if not hits:
        return Classification(winner=None, matched=())
    ordered = tuple(sorted(hits, key=_arbitration_key))
    return Classification(winner=ordered[0], matched=ordered)


def build_audit(result: Classification) -> dict:
    """把归类结论转成落库的 `evidence.theme_audit` 结构（含落选主题，供审计）。

    参数:
        result: `classify_text` 的输出。
    返回:
        `{"winner": code | None, "matched": [{"code", "priority", "hits"}, ...]}`。
    """
    return {
        "winner": result.winner.code if result.winner else None,
        "matched": [
            {"code": hit.code, "priority": hit.priority, "hits": list(hit.hits)}
            for hit in result.matched
        ],
    }
