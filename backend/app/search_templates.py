"""结论文案模板：读取并校验 `prompts/conclusion.md`，只做占位符替换。

格式为 `[section_key]` 分段纯文本；占位符 `${英文键}` 写作 `{英文键}`。
启动时校验文件、段落齐全与占位符白名单；不合法直接抛错。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.paths import find_prompt_file

_SECTION_RE = re.compile(r"^\[([a-z_]+)\]\s*$")
_PLACEHOLDER_RE = re.compile(r"\{([a-z_][a-z0-9_]*)\}")

#: 必需段落与每个段落允许出现的占位符（白名单）。
ALLOWED_PLACEHOLDERS: dict[str, frozenset[str]] = {
    "fallback": frozenset(),
    "verify_with_category": frozenset(
        {
            "category_name",
            "product_count",
            "theme_name",
            "evidence_count",
            "top_product",
            "top_product_evidence_count",
        }
    ),
    "verify_general": frozenset(
        {
            "product_count",
            "theme_name",
            "evidence_count",
            "top_product",
            "top_product_evidence_count",
        }
    ),
    "landscape_with_category": frozenset(
        {
            "category_product_count",
            "product_count",
            "theme_name",
            "top_product",
            "top_product_evidence_count",
        }
    ),
    "landscape_general": frozenset(
        {
            "category_product_count",
            "product_count",
            "theme_name",
            "top_product",
            "top_product_evidence_count",
        }
    ),
    "explore_track": frozenset(
        {"category_name", "cluster_count", "top_theme_name", "top_gap_score"}
    ),
    "recent_theme_changes": frozenset({"recent_days", "items"}),
    "recent_theme_changes_empty": frozenset({"recent_days"}),
    "recent_theme_changes_stale": frozenset({"coverage_end", "recent_days"}),
    "recent_theme_changes_short_items": frozenset(
        {"recent_days", "items", "coverage_start", "coverage_end"}
    ),
    "recent_theme_changes_short_empty": frozenset(
        {"recent_days", "coverage_start", "coverage_end"}
    ),
    "theme_change_item": frozenset({"theme_name", "recent_count", "previous_count"}),
}

REQUIRED_SECTIONS: tuple[str, ...] = tuple(ALLOWED_PLACEHOLDERS)


class TemplateError(ValueError):
    """模板文件缺失、结构不合法或占位符不在白名单内。"""


class TemplateFieldMissing(ValueError):
    """渲染时必需字段缺失或不满足取值要求。"""


@dataclass(frozen=True, slots=True)
class ConclusionTemplates:
    """已校验的分段模板集合。"""

    sections: dict[str, str]

    def render(self, section: str, values: dict[str, Any] | None = None) -> str:
        """渲染指定段落；占位符单次扫描替换。

        参数:
            section: 段落键。
            values: 占位符取值；缺键、None 或空白文本均抛错。
        异常:
            TemplateFieldMissing: 缺字段或取值为空。
        """
        template = self.sections.get(section)
        if template is None:
            raise TemplateFieldMissing(f"missing template section: {section}")
        provided = values or {}

        def _replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in provided:
                raise TemplateFieldMissing(f"missing field: {key}")
            value = provided[key]
            if value is None:
                raise TemplateFieldMissing(f"empty field: {key}")
            text = str(value)
            if not text.strip():
                raise TemplateFieldMissing(f"empty field: {key}")
            return text

        # 单次扫描替换：替换进去的文本不会被再次扫描，避免二次展开。
        return _PLACEHOLDER_RE.sub(_replace, template)


def parse_conclusion_templates(raw: str) -> ConclusionTemplates:
    """解析并校验模板文本。

    参数:
        raw: `prompts/conclusion.md` 全文。
    异常:
        TemplateError: 段落缺失、重复、为空，或占位符不在白名单内。
    """
    sections: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []

    def _flush() -> None:
        nonlocal current, buffer
        if current is not None:
            content = "\n".join(buffer).strip()
            if not content:
                raise TemplateError(f"template section is empty: {current}")
            sections[current] = content
        buffer = []

    for raw_line in raw.splitlines():
        line = raw_line.strip()
        match = _SECTION_RE.match(line)
        if match:
            _flush()
            current = match.group(1)
            if current in sections:
                raise TemplateError(f"duplicate template section: {current}")
            continue
        if current is None:
            if line:
                raise TemplateError("template text appears before first section")
            continue
        buffer.append(raw_line.rstrip())
    _flush()

    missing = [name for name in REQUIRED_SECTIONS if name not in sections]
    if missing:
        raise TemplateError(f"missing template sections: {', '.join(missing)}")
    extra = [name for name in sections if name not in ALLOWED_PLACEHOLDERS]
    if extra:
        raise TemplateError(f"unknown template sections: {', '.join(extra)}")

    for name, content in sections.items():
        placeholders = set(_PLACEHOLDER_RE.findall(content))
        unknown = placeholders - ALLOWED_PLACEHOLDERS[name]
        if unknown:
            raise TemplateError(
                f"unknown placeholders in section {name}: {', '.join(sorted(unknown))}"
            )
    return ConclusionTemplates(sections=sections)


def load_conclusion_templates(path: Path | None = None) -> ConclusionTemplates:
    """读取并校验模板文件。

    参数:
        path: 显式路径（测试用）；默认按 `app.paths` 定位。
    异常:
        FileNotFoundError / TemplateError: 文件缺失或结构不合法。
    """
    template_path = path or find_prompt_file("conclusion.md")
    return parse_conclusion_templates(template_path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def get_conclusion_templates() -> ConclusionTemplates:
    """进程级缓存读取结论文案模板（改文件后重启生效）。"""
    return load_conclusion_templates()
