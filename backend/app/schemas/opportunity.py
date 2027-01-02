"""DR-052 机会简报公开接口结构。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

VerdictCode = Literal["priority_validate", "observe", "hold"]
ConfidenceCode = Literal["high", "medium", "low"]
SignalLevel = Literal["A", "B", "C"]
TrendCode = Literal["up", "down", "flat"]


class OpportunityVerdict(BaseModel):
    """首屏判断：按当前证据的默认结论，不代表市场结论。"""

    code: VerdictCode
    label: str
    confidence: ConfidenceCode
    confidence_label: str
    note: str
    reasons: list[str] = Field(default_factory=list, max_length=3)
    data_gaps: list[str] = Field(default_factory=list)


class OpportunitySummary(BaseModel):
    """机会一句话与核心指标。"""

    title: str
    one_liner: str | None = None
    category_code: str | None = None
    category_name: str | None = None
    theme_code: str | None = None
    theme_name: str | None = None
    evidence_count: int
    product_count: int
    coverage_start: date | None = None
    coverage_end: date | None = None
    gap_score: float | None = None
    gap_grade: str | None = None
    signal_level: SignalLevel | None = None
    signal_label: str | None = None
    trend: TrendCode | None = None
    trend_label: str | None = None
    version: int


class OpportunityWhyNow(BaseModel):
    """为什么现在：趋势与最近新增证据。"""

    trend: TrendCode | None = None
    recent_evidence_count: int
    recent_days: int
    recent_scope: Literal["category_theme", "snapshot_members"]
    coverage_start: date | None = None
    coverage_end: date | None = None
    coverage_stale: bool = False
    coverage_short: bool = False
    published_at: datetime | None = None
    note: str


class OpportunityAudience(BaseModel):
    """谁最痛：运营维护的人群/场景标签，空值不猜。"""

    audience_tags: list[str] = Field(default_factory=list)
    scene_tags: list[str] = Field(default_factory=list)
    note: str


class OpportunityAlternativeItem(BaseModel):
    """同品类同主题的低缺口替代候选（推断）。"""

    product_id: int
    name: str
    gap_score: float | None = None
    theme_share: float | None = None
    gap_label: str | None = None


class OpportunityAlternatives(BaseModel):
    """替代候选列表与推断声明。"""

    items: list[OpportunityAlternativeItem] = Field(default_factory=list)
    note: str


class OpportunityCompetitorItem(BaseModel):
    """簇内竞品的主题占比与缺口。"""

    product_id: int
    name: str
    theme_share: float | None = None
    gap_score: float | None = None
    gap_label: str | None = None


class OpportunityCompetitors(BaseModel):
    """竞品缺口列表与数据来源说明。"""

    items: list[OpportunityCompetitorItem] = Field(default_factory=list)
    note: str


class OpportunityWedge(BaseModel):
    """可切入角度（主题级配置模板，不是结论）。"""

    items: list[str] = Field(default_factory=list)
    note: str


class OpportunityRisks(BaseModel):
    """反证与固定风险提示。"""

    counter_evidence: str | None = None
    items: list[str] = Field(default_factory=list)


class OpportunityValidation(BaseModel):
    """验证动作模板。"""

    items: list[str] = Field(default_factory=list)
    note: str


class OpportunityEvidenceItem(BaseModel):
    """公开证据摘要（绝不返回评论正文）。"""

    id: int
    product_id: int
    product_name: str
    rating: int | None = None
    review_date: date
    summary_60: str
    source_url: str


class OpportunityStructuredTagItem(BaseModel):
    """机会简报中的一条已审核结构化标签聚合。"""

    tag_type: str
    label: str
    value: str
    evidence_count: int
    evidence_ids: list[int] = Field(default_factory=list)


class OpportunityStructuredTags(BaseModel):
    """结构化标签区；仅含 approved 标签。"""

    items: list[OpportunityStructuredTagItem] = Field(default_factory=list)
    note: str = "来自已审核证据标签"


class OpportunityMethodology(BaseModel):
    """口径与版本说明。"""

    gap_score_note: str
    sample_note: str
    version: str


class OpportunityBriefResponse(BaseModel):
    """`GET /api/opportunities/{cluster_id}` 响应。"""

    cluster_id: int
    version: int
    generated_at: datetime
    data_cutoff: date | None = None
    verdict: OpportunityVerdict
    summary: OpportunitySummary
    why_now: OpportunityWhyNow
    audience: OpportunityAudience
    alternatives: OpportunityAlternatives
    competitor_gap: OpportunityCompetitors
    wedge: OpportunityWedge
    risks: OpportunityRisks
    validation: OpportunityValidation
    evidence: list[OpportunityEvidenceItem] = Field(default_factory=list)
    structured_tags: OpportunityStructuredTags = Field(default_factory=OpportunityStructuredTags)
    methodology: OpportunityMethodology
