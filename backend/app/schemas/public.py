"""公开前台接口的数据结构（design §5.1）。

只暴露结构化字段：不包含评论正文、联系信息、后台草稿状态；所有日期以 ISO 字符串输出。
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

#: PostgreSQL bigint 正数上限；路径与请求体里的 ID 一律不得超出。
BIGINT_MAX = 9223372036854775807


class ClusterListItem(BaseModel):
    """首页需求卡所需的单个已发布簇字段。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    one_liner: str | None = None
    theme_code: str | None = None
    theme_name: str | None = None
    category_code: str | None = None
    category_name: str | None = None
    gap_score: float | None = None
    trend: Literal["up", "down", "flat"] | None = None
    signal_level: Literal["A", "B", "C"] | None = None
    evidence_count: int = 0
    product_count: int = 0
    coverage_start: date | None = None
    coverage_end: date | None = None


class ClusterListResponse(BaseModel):
    """`GET /api/clusters` 响应：列表 + 分页 + 数据截止日。"""

    items: list[ClusterListItem]
    page: int
    size: int
    total: int
    total_pages: int
    sort: Literal["gap"]
    data_cutoff: date | None = None


class MetaResponse(BaseModel):
    """`GET /api/meta` 最小响应：数据截止日与已发布簇数。"""

    data_cutoff: date | None = None
    published_cluster_count: int


class ErrorResponse(BaseModel):
    """统一错误响应契约（design §5.1）。"""

    code: str
    message: str
    trace_id: str


SampleReason = Literal["coverage_lt_30d", "evidence_lt_30"]


class ProfileProduct(BaseModel):
    """竞品档案头信息（不含卖家/内部备注等后台字段）。"""

    id: int
    name: str
    category_code: str | None = None
    category_name: str | None = None
    avg_rating: float | None = None
    rating_count: int | None = None
    coverage_start: date | None = None
    coverage_end: date | None = None
    collect_enabled: bool = True
    is_active: bool = True


class ProfileTheme(BaseModel):
    """主题堆叠条的一段；`is_unclassified=true` 为未归类残差。"""

    theme_id: int | None = None
    theme_code: str
    theme_name: str
    negative_count: int = 0
    share: float = 0.0
    gap_score: float | None = None
    gap_grade: str | None = None
    is_unclassified: bool = False


class ProfileEvidence(BaseModel):
    """档案原声与主题证据列表项：只含摘要，不含评论正文。"""

    id: int
    summary_60: str
    rating: int | None = None
    review_date: date
    source_url: str


class SubstituteItem(BaseModel):
    """替代候选（同品类同主题缺口分更低的推断结果，不是真实迁移数据）。"""

    product_id: int
    name: str
    avg_rating: float | None = None
    theme_id: int
    theme_name: str
    gap_score: float
    share: float = 0.0


class FeatureGapItem(BaseModel):
    """功能缺口清单：主题级缺口分（已排除泛化情绪主题）。"""

    theme_id: int
    theme_name: str
    gap_score: float
    gap_grade: str | None = None
    negative_count: int = 0
    share: float = 0.0


class ComparisonRow(BaseModel):
    """同品类横向对照表的一行。"""

    product_id: int
    name: str
    is_current: bool = False
    avg_rating: float | None = None
    evidence_count_30d: int = 0
    top_theme_name: str | None = None
    top_theme_share: float | None = None
    top_theme_gap_score: float | None = None
    coverage_start: date | None = None
    coverage_end: date | None = None
    sample_sufficient: bool = False
    sample_label: str | None = None
    #: 产品是否在架；已停用的产品不作为替代候选，对照表逐行标注“已停用”并排最后。
    is_active: bool = True
    inactive_label: str | None = None


class ThemeChangeItem(BaseModel):
    """最近窗口内新增的一个主题及两段窗口条数。"""

    theme_id: int
    theme_name: str
    recent_count: int
    previous_count: int = 0


class RecentThemeChanges7d(BaseModel):
    """产品档案最近一段窗口新增主题变化（含模板渲染后的横幅文本）。"""

    window_start: date | None = None
    window_end: date | None = None
    previous_start: date | None = None
    previous_end: date | None = None
    items: list[ThemeChangeItem] = Field(default_factory=list)
    text: str = ""
    #: 产品评论数据止于最近窗口之前：此时 items 恒为空，text 说明数据止于哪天。
    coverage_stale: bool = False
    #: 产品评论覆盖区间没有完整包住两个对比窗口：text 末尾带参考提示。
    coverage_short: bool = False


class ProductProfileResponse(BaseModel):
    """`GET /api/products/{id}/profile` 响应：竞品档案八块数据。"""

    product: ProfileProduct
    data_cutoff: date | None = None
    snapshot_date: date | None = None
    coverage_days: int = 0
    sample_sufficient: bool = False
    sample_insufficient_reasons: list[SampleReason] = []
    evidence_count_30d: int = 0
    negative_count_30d: int = 0
    status_line: str
    themes: list[ProfileTheme] = []
    top_evidence: list[ProfileEvidence] = []
    substitutes: list[SubstituteItem] = []
    feature_gaps: list[FeatureGapItem] = []
    comparison: list[ComparisonRow] = []
    recent_theme_changes_7d: RecentThemeChanges7d = Field(default_factory=RecentThemeChanges7d)


class ThemeEvidenceResponse(BaseModel):
    """`GET /api/products/{id}/evidence` 主题下钻证据列表响应。"""

    items: list[ProfileEvidence] = []
    total: int = 0
    page: int = 1
    size: int = 20
    total_pages: int = 0
    theme: int | Literal["unclassified"]
    rating: int | None = None


class ClusterDetailHeader(BaseModel):
    """需求卡页顶部四块与归属信息（来自最新已发布版本快照）。"""

    id: int
    title: str
    one_liner: str | None = None
    category_code: str | None = None
    category_name: str | None = None
    theme_code: str | None = None
    theme_name: str | None = None
    gap_score: float | None = None
    gap_grade: str | None = None
    signal_level: Literal["A", "B", "C"] | None = None
    signal_label: str | None = None
    trend: Literal["up", "down", "flat"] | None = None
    trend_label: str | None = None
    evidence_count: int = 0
    product_count: int = 0
    coverage_start: date | None = None
    coverage_end: date | None = None
    version: int = 0


class ClusterReferenceProduct(BaseModel):
    """同赛道同主题的低缺口参照候选（推断结果，不代表对方已上线同类能力）。"""

    product_id: int
    name: str
    theme_name: str
    gap_score: float | None = None
    theme_share: float | None = None
    gap_label: str | None = None
    coverage_start: date | None = None
    coverage_end: date | None = None
    coverage_days: int = 0


class ClusterDetailResponse(BaseModel):
    """`GET /api/clusters/{id}` 响应：需求卡页顶部、反证、角度与参照候选。"""

    cluster: ClusterDetailHeader
    counter_evidence: str | None = None
    angles: list[str] = []
    reference_products: list[ClusterReferenceProduct] = []
    data_cutoff: date | None = None


class ClusterEvidenceItem(BaseModel):
    """需求卡证据链条目：仅摘要与溯源字段，不含评论正文。"""

    id: int
    summary_60: str
    rating: int | None = None
    review_date: date
    source_url: str


class ClusterEvidenceGroup(BaseModel):
    """按产品分组的证据块；`total_count` 为该产品在当前星级过滤下的全量条数。"""

    product_id: int
    product_name: str
    total_count: int
    items: list[ClusterEvidenceItem] = []


class ClusterEvidenceResponse(BaseModel):
    """`GET /api/clusters/{id}/evidence` 响应：分组证据分页与星级计数。"""

    cluster_id: int
    groups: list[ClusterEvidenceGroup] = []
    page: int = 1
    size: int = 20
    total: int = 0
    total_pages: int = 0
    rating_counts: dict[str, int] = {}
    data_cutoff: date | None = None


# ------------------------------------------------------------------ DR-034 搜索三分支


class SearchProductRef(BaseModel):
    """产品意图命中的产品最小信息。"""

    id: int
    name: str


class SearchConclusion(BaseModel):
    """一句结论（模板渲染）；`fallback=true` 表示使用兜底文案。"""

    text: str
    fallback: bool = False


class SearchLandscape(BaseModel):
    """竞品格局一句话（模板渲染）。"""

    text: str


class SearchEvidenceItem(BaseModel):
    """搜索最硬证据：仅摘要与溯源字段，不含评论正文。"""

    id: int
    product_id: int
    product_name: str
    rating: int | None = None
    review_date: date
    summary_60: str
    source_url: str


class SearchProductOption(BaseModel):
    """纠错下拉里的启用产品选项。"""

    id: int
    name: str


class SearchCategoryRef(BaseModel):
    """品类探索命中的品类信息。"""

    id: int
    code: str
    name: str


class SearchBaseResponse(BaseModel):
    """搜索响应的公共字段。"""

    query: str
    intent: Literal["product", "verify_hypothesis", "explore"]
    intent_confidence: float
    intent_source: Literal["scored", "fallback"]
    data_cutoff: date | None = None


class SearchProductResponse(SearchBaseResponse):
    """产品意图：返回产品最小信息与跳转地址。"""

    product: SearchProductRef
    redirect_url: str


class SearchVerifyResponse(SearchBaseResponse):
    """验证假设意图（含低分兜底与高分降级）。"""

    conclusion: SearchConclusion
    landscape: SearchLandscape | None = None
    evidence: list[SearchEvidenceItem] = []
    clusters: list[ClusterListItem] = []
    closest_clusters: list[ClusterListItem] = []
    correction_enabled: bool = False
    product_options: list[SearchProductOption] = []
    watch_cta_enabled: bool = False


class SearchExploreResponse(SearchBaseResponse):
    """宽泛探索意图。"""

    category: SearchCategoryRef | None = None
    track_judgment: SearchConclusion
    clusters: list[ClusterListItem] = []
    closest_clusters: list[ClusterListItem] = []


SearchResponse = SearchProductResponse | SearchVerifyResponse | SearchExploreResponse


class SearchCorrectionRequest(BaseModel):
    """搜索纠错提交请求体。"""

    query: str = Field(min_length=1, max_length=100)
    product_id: int = Field(gt=0, le=BIGINT_MAX)
    idempotency_key: str = Field(min_length=8, max_length=64)


class SearchCorrectionResponse(BaseModel):
    """搜索纠错提交响应。"""

    feedback_id: int
    status: str
