"""DR-052 机会简报配置：`config/opportunity.yaml`（缺失/非法不启动）。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file

_VERDICT_CODES = ("priority_validate", "observe", "hold")


class OpportunityConfig(BaseModel):
    """机会简报完整配置。"""

    enabled: bool = True
    cache_ttl_seconds: int = Field(default=300, ge=1, le=3600)
    recent_days: int = Field(default=7, ge=1, le=30)
    evidence_limit: int = Field(default=5, ge=3, le=5)
    coverage_gap_min_days: int = Field(default=30, ge=1, le=3650)
    competitor_limit: int = Field(default=3, ge=1, le=5)
    alternative_limit: int = Field(default=3, ge=1, le=5)

    priority_min_gap: float = Field(default=30, ge=0, le=100)
    priority_min_evidence: int = Field(default=10, ge=1, le=1000)
    priority_min_products: int = Field(default=3, ge=1, le=1000)
    priority_min_coverage_days: int = Field(default=14, ge=1, le=3650)

    hold_max_evidence: int = Field(default=5, ge=1, le=1000)
    hold_max_products: int = Field(default=3, ge=1, le=1000)
    hold_max_coverage_days: int = Field(default=7, ge=1, le=3650)

    confidence_high_min_evidence: int = Field(default=15, ge=1, le=1000)
    confidence_high_min_products: int = Field(default=4, ge=1, le=1000)
    confidence_high_min_coverage_days: int = Field(default=30, ge=1, le=3650)
    confidence_medium_min_evidence: int = Field(default=8, ge=1, le=1000)
    confidence_medium_min_products: int = Field(default=3, ge=1, le=1000)
    confidence_medium_min_coverage_days: int = Field(default=14, ge=1, le=3650)

    verdict_notes: dict[str, str] = Field(default_factory=dict)
    validation_templates: dict[str, list[str]] = Field(default_factory=dict)
    static_risks: list[str] = Field(default_factory=list, max_length=10)
    methodology_gap_note: str = "缺口分是内部证据指标，不是市场规模或收入预测。"
    methodology_sample_note: str = "评论为公开自选择样本，存在偏差。"

    @model_validator(mode="after")
    def _validate(self) -> OpportunityConfig:
        if set(self.verdict_notes) != set(_VERDICT_CODES):
            raise ValueError("opportunity.verdict_notes 必须覆盖三个判定 code")
        if set(self.validation_templates) != set(_VERDICT_CODES):
            raise ValueError("opportunity.validation_templates 必须覆盖三个判定 code")
        for code, items in self.validation_templates.items():
            if not 1 <= len(items) <= 5:
                raise ValueError(f"opportunity.validation_templates.{code} 必须为 1–5 条")
            if any(not item.strip() for item in items):
                raise ValueError(f"opportunity.validation_templates.{code} 不能含空文案")
        if any(not note.strip() for note in self.verdict_notes.values()):
            raise ValueError("opportunity.verdict_notes 不能含空文案")
        if any(not risk.strip() for risk in self.static_risks):
            raise ValueError("opportunity.static_risks 不能含空文案")
        if not self.methodology_gap_note.strip() or not self.methodology_sample_note.strip():
            raise ValueError("opportunity methodology 文案不能为空")
        if not (
            self.confidence_high_min_evidence >= self.confidence_medium_min_evidence
            and self.confidence_high_min_products >= self.confidence_medium_min_products
            and self.confidence_high_min_coverage_days >= self.confidence_medium_min_coverage_days
        ):
            raise ValueError("opportunity 高置信度阈值不能低于中置信度阈值")
        if self.priority_min_evidence < self.hold_max_evidence:
            raise ValueError("opportunity priority_min_evidence 不能低于 hold_max_evidence")
        if self.priority_min_products < self.hold_max_products:
            raise ValueError("opportunity priority_min_products 不能低于 hold_max_products")
        if self.priority_min_coverage_days < self.hold_max_coverage_days:
            raise ValueError(
                "opportunity priority_min_coverage_days 不能低于 hold_max_coverage_days"
            )
        return self


def load_opportunity_config(path: Path | None = None) -> OpportunityConfig:
    """读取并校验 `opportunity.yaml`。"""
    cfg_path = path or find_config_file("opportunity.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return OpportunityConfig.model_validate(raw or {})


@lru_cache(maxsize=1)
def get_opportunity_config() -> OpportunityConfig:
    """进程级缓存读取机会简报配置（改文件后重启生效）。"""
    return load_opportunity_config()
