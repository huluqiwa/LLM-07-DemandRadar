/** 公开榜单接口的数据类型（与 backend/app/schemas/public.py 对齐）。 */

export type Trend = "up" | "down" | "flat" | null;
export type SignalLevel = "A" | "B" | "C" | null;

export interface ClusterListItem {
  id: number;
  title: string;
  one_liner: string | null;
  theme_code: string | null;
  theme_name: string | null;
  category_code: string | null;
  category_name: string | null;
  gap_score: number | null;
  trend: Trend;
  signal_level: SignalLevel;
  evidence_count: number;
  product_count: number;
  coverage_start: string | null;
  coverage_end: string | null;
}

export interface ClusterListResponse {
  items: ClusterListItem[];
  page: number;
  size: number;
  total: number;
  total_pages: number;
  sort: "gap";
  data_cutoff: string | null;
}

/** DR-032 竞品档案页类型（与 backend/app/schemas/public.py 对齐）。 */

export type SampleReason = "coverage_lt_30d" | "evidence_lt_30";

export interface ProfileProduct {
  id: number;
  name: string;
  category_code: string | null;
  category_name: string | null;
  avg_rating: number | null;
  rating_count: number | null;
  coverage_start: string | null;
  coverage_end: string | null;
  collect_enabled: boolean;
  is_active: boolean;
}

export interface ProfileTheme {
  theme_id: number | null;
  theme_code: string;
  theme_name: string;
  negative_count: number;
  share: number;
  gap_score: number | null;
  gap_grade: string | null;
  is_unclassified: boolean;
}

export interface ProfileEvidence {
  id: number;
  summary_60: string;
  rating: number | null;
  review_date: string;
  source_url: string;
}

export interface SubstituteItem {
  product_id: number;
  name: string;
  avg_rating: number | null;
  theme_id: number;
  theme_name: string;
  gap_score: number;
  share: number;
}

export interface FeatureGapItem {
  theme_id: number;
  theme_name: string;
  gap_score: number;
  gap_grade: string | null;
  negative_count: number;
  share: number;
}

export interface ComparisonRow {
  product_id: number;
  name: string;
  is_current: boolean;
  avg_rating: number | null;
  evidence_count_30d: number;
  top_theme_name: string | null;
  top_theme_share: number | null;
  top_theme_gap_score: number | null;
  coverage_start: string | null;
  coverage_end: string | null;
  sample_sufficient: boolean;
  sample_label: string | null;
  /** 产品是否在架；已停用的产品不作替代候选，对照表逐行标注“已停用”。 */
  is_active?: boolean;
  inactive_label?: string | null;
}

export interface ThemeChangeItem {
  theme_id: number;
  theme_name: string;
  recent_count: number;
  previous_count: number;
}

export interface RecentThemeChanges7d {
  window_start: string | null;
  window_end: string | null;
  previous_start: string | null;
  previous_end: string | null;
  items: ThemeChangeItem[];
  text: string;
  /** 产品评论数据止于最近窗口之前：items 为空，text 说明数据止于哪天。 */
  coverage_stale?: boolean;
  /** 产品评论覆盖区间没有完整包住两个对比窗口：text 末尾带参考提示。 */
  coverage_short?: boolean;
}

export interface ProductProfileResponse {
  product: ProfileProduct;
  data_cutoff: string | null;
  snapshot_date: string | null;
  coverage_days: number;
  sample_sufficient: boolean;
  sample_insufficient_reasons: SampleReason[];
  evidence_count_30d: number;
  negative_count_30d: number;
  status_line: string;
  themes: ProfileTheme[];
  top_evidence: ProfileEvidence[];
  substitutes: SubstituteItem[];
  feature_gaps: FeatureGapItem[];
  comparison: ComparisonRow[];
  recent_theme_changes_7d?: RecentThemeChanges7d;
}

export interface ThemeEvidenceResponse {
  items: ProfileEvidence[];
  total: number;
  page: number;
  size: number;
  total_pages: number;
  theme: number | "unclassified";
  rating: number | null;
}

export type ProductProfileFetchResult =
  | { kind: "ok"; data: ProductProfileResponse }
  | { kind: "not_found" }
  | { kind: "error" };

/** DR-033 需求卡页类型（与 backend/app/schemas/public.py 对齐）。 */

export interface ClusterDetailHeader {
  id: number;
  title: string;
  one_liner: string | null;
  category_code: string | null;
  category_name: string | null;
  theme_code: string | null;
  theme_name: string | null;
  gap_score: number | null;
  gap_grade: string | null;
  signal_level: SignalLevel;
  signal_label: string | null;
  trend: Trend;
  trend_label: string | null;
  evidence_count: number;
  product_count: number;
  coverage_start: string | null;
  coverage_end: string | null;
  version: number;
}

export interface ClusterReferenceProduct {
  product_id: number;
  name: string;
  theme_name: string;
  gap_score: number | null;
  theme_share: number | null;
  gap_label: string | null;
  coverage_start: string | null;
  coverage_end: string | null;
  coverage_days: number;
}

export interface ClusterDetailResponse {
  cluster: ClusterDetailHeader;
  counter_evidence: string | null;
  angles: string[];
  reference_products: ClusterReferenceProduct[];
  data_cutoff: string | null;
}

export interface ClusterEvidenceItem {
  id: number;
  summary_60: string;
  rating: number | null;
  review_date: string;
  source_url: string;
}

export interface ClusterEvidenceGroup {
  product_id: number;
  product_name: string;
  total_count: number;
  items: ClusterEvidenceItem[];
}

export interface ClusterEvidenceResponse {
  cluster_id: number;
  groups: ClusterEvidenceGroup[];
  page: number;
  size: number;
  total: number;
  total_pages: number;
  rating_counts: Record<string, number>;
  data_cutoff: string | null;
}

export type ClusterDetailFetchResult =
  | { kind: "ok"; data: ClusterDetailResponse }
  | { kind: "not_found" }
  | { kind: "error" };

/** DR-052 机会简报类型（与 backend/app/schemas/opportunity.py 对齐）。 */

export type OpportunityVerdictCode = "priority_validate" | "observe" | "hold";
export type OpportunityConfidence = "high" | "medium" | "low";

export interface OpportunityVerdict {
  code: OpportunityVerdictCode;
  label: string;
  confidence: OpportunityConfidence;
  confidence_label: string;
  note: string;
  reasons: string[];
  data_gaps: string[];
}

export interface OpportunitySummary {
  title: string;
  one_liner: string | null;
  category_code: string | null;
  category_name: string | null;
  theme_code: string | null;
  theme_name: string | null;
  evidence_count: number;
  product_count: number;
  coverage_start: string | null;
  coverage_end: string | null;
  gap_score: number | null;
  gap_grade: string | null;
  signal_level: SignalLevel;
  signal_label: string | null;
  trend: Trend;
  trend_label: string | null;
  version: number;
}

export interface OpportunityWhyNow {
  trend: Trend;
  recent_evidence_count: number;
  recent_days: number;
  recent_scope: "category_theme" | "snapshot_members";
  coverage_start: string | null;
  coverage_end: string | null;
  coverage_stale: boolean;
  coverage_short: boolean;
  published_at: string | null;
  note: string;
}

export interface OpportunityAudience {
  audience_tags: string[];
  scene_tags: string[];
  note: string;
}

export interface OpportunityAlternativeItem {
  product_id: number;
  name: string;
  gap_score: number | null;
  theme_share: number | null;
  gap_label: string | null;
}

export interface OpportunityAlternatives {
  items: OpportunityAlternativeItem[];
  note: string;
}

export interface OpportunityCompetitorItem {
  product_id: number;
  name: string;
  theme_share: number | null;
  gap_score: number | null;
  gap_label: string | null;
}

export interface OpportunityCompetitors {
  items: OpportunityCompetitorItem[];
  note: string;
}

export interface OpportunityWedge {
  items: string[];
  note: string;
}

export interface OpportunityRisks {
  counter_evidence: string | null;
  items: string[];
}

export interface OpportunityValidation {
  items: string[];
  note: string;
}

export interface OpportunityEvidenceItem {
  id: number;
  product_id: number;
  product_name: string;
  rating: number | null;
  review_date: string;
  summary_60: string;
  source_url: string;
}

export interface OpportunityStructuredTagItem {
  tag_type: string;
  label: string;
  value: string;
  evidence_count: number;
  evidence_ids: number[];
}

export interface OpportunityStructuredTags {
  items: OpportunityStructuredTagItem[];
  note: string;
}

export interface OpportunityMethodology {
  gap_score_note: string;
  sample_note: string;
  version: string;
}

export interface OpportunityBriefResponse {
  cluster_id: number;
  version: number;
  generated_at: string;
  data_cutoff: string | null;
  verdict: OpportunityVerdict;
  summary: OpportunitySummary;
  why_now: OpportunityWhyNow;
  audience: OpportunityAudience;
  alternatives: OpportunityAlternatives;
  competitor_gap: OpportunityCompetitors;
  wedge: OpportunityWedge;
  risks: OpportunityRisks;
  validation: OpportunityValidation;
  evidence: OpportunityEvidenceItem[];
  structured_tags: OpportunityStructuredTags;
  methodology: OpportunityMethodology;
}

export type OpportunityBriefFetchResult =
  | { kind: "ok"; data: OpportunityBriefResponse }
  | { kind: "not_found" }
  | { kind: "error" };

export interface PublicExportConfig {
  enabled: boolean;
  share_ttl_days: number;
  share_min_ttl_days: number;
  share_max_ttl_days: number;
  share_option_days: number[];
}

export interface OpportunityExportResponse {
  cluster_id: number;
  format: "markdown" | "json" | "pdf";
  filename: string;
  content_type: string;
  content: string;
  exported_at: string;
}

export interface ShareCreateResponse {
  id: number;
  cluster_id: number;
  token: string;
  path: string;
  expires_at: string;
}

export interface ShareItem {
  id: number;
  cluster_id: number;
  created_at: string;
  expires_at: string;
  revoked_at: string | null;
  active: boolean;
  cluster_visible: boolean;
}

export interface ShareListResponse {
  items: ShareItem[];
}

export interface SharedOpportunityResponse {
  shared: boolean;
  expires_at: string;
  brief: OpportunityBriefResponse;
}

export type SharedOpportunityFetchResult =
  | { kind: "ok"; data: SharedOpportunityResponse }
  | { kind: "not_found" }
  | { kind: "error" };

/** DR-034 搜索三分支类型（与 backend/app/schemas/public.py 对齐）。 */


export type SearchIntent = "product" | "verify_hypothesis" | "explore";
export type SearchIntentSource = "scored" | "fallback";

export interface SearchBaseResponse {
  query: string;
  intent: SearchIntent;
  intent_confidence: number;
  intent_source: SearchIntentSource;
  data_cutoff: string | null;
}

export interface SearchProductRef {
  id: number;
  name: string;
}

export interface SearchProductResponse extends SearchBaseResponse {
  intent: "product";
  product: SearchProductRef;
  redirect_url: string;
}

export interface SearchConclusion {
  text: string;
  fallback: boolean;
}

export interface SearchLandscape {
  text: string;
}

export interface SearchEvidenceItem {
  id: number;
  product_id: number;
  product_name: string;
  rating: number | null;
  review_date: string;
  summary_60: string;
  source_url: string;
}

export interface SearchProductOption {
  id: number;
  name: string;
}

export interface SearchVerifyResponse extends SearchBaseResponse {
  intent: "verify_hypothesis";
  conclusion: SearchConclusion;
  landscape: SearchLandscape | null;
  evidence: SearchEvidenceItem[];
  clusters: ClusterListItem[];
  closest_clusters: ClusterListItem[];
  correction_enabled: boolean;
  product_options: SearchProductOption[];
  watch_cta_enabled: boolean;
}

export interface SearchCategoryRef {
  id: number;
  code: string;
  name: string;
}

export interface SearchExploreResponse extends SearchBaseResponse {
  intent: "explore";
  category: SearchCategoryRef | null;
  track_judgment: SearchConclusion;
  clusters: ClusterListItem[];
  closest_clusters: ClusterListItem[];
}

export type SearchResponse =
  | SearchProductResponse
  | SearchVerifyResponse
  | SearchExploreResponse;

export type SearchFetchResult =
  | { kind: "ok"; data: SearchResponse }
  | { kind: "error" };

export interface SearchCorrectionResponse {
  feedback_id: number;
  status: string;
}

/** DR-045 每日更新日志（与 backend/app/schemas/tasks_admin.py 对齐）。 */
export interface UpdateLogItem {
  id: number;
  log_date: string;
  data_cutoff: string | null;
  source_added: Record<string, number>;
  new_clusters: number;
  published_clusters: number;
  generated_at: string;
}

/** DR-048 需求探针（与 backend/app/schemas/demand_probe.py 对齐）。 */
export interface DemandProbeSource {
  source: string;
  label: string;
  best_rank: number;
}

export interface DemandProbeRawExample {
  source: string;
  seed: string;
  term: string;
  position: number;
  fetched_date: string | null;
}

export interface DemandProbeItem {
  id: number;
  term: string;
  sources: DemandProbeSource[];
  source_count: number;
  best_rank: number;
  days_seen: number;
  related_evidence_count: number;
  raw_examples?: DemandProbeRawExample[];
  first_seen: string | null;
  last_seen: string | null;
}

export interface DemandProbeListResponse {
  items: DemandProbeItem[];
  total: number;
  window_days: number;
  data_updated_at: string | null;
}

export type DemandProbeFetchResult =
  | { kind: "ok"; data: DemandProbeListResponse }
  | { kind: "error" };

/** DR-049 监控词（与 backend/app/schemas/watch.py 对齐）。 */
export interface WatchHitItem {
  id: number;
  source: string;
  term: string;
  last_seen: string;
  seen_count: number;
  position: number | null;
}

export interface WatchKeywordItem {
  id: number;
  keyword: string;
  status: "active" | "disabled";
  last_checked_at: string | null;
  last_hit_at: string | null;
  hit_count: number;
  last_error: string | null;
  created_at: string;
  hits: WatchHitItem[];
}

export interface WatchKeywordListResponse {
  items: WatchKeywordItem[];
  total: number;
  max_keywords: number;
  keyword_max_chars: number;
}

/** DR-050 实时联想（与 backend/app/schemas/live_probe.py 对齐）。 */
export interface LiveProbeSource {
  source: string;
  label: string;
  terms: string[];
}

export interface LiveProbeResponse {
  query: string;
  sources: LiveProbeSource[];
  degraded: boolean;
  cached: boolean;
  blocked: boolean;
}

/** DR-051 异步补采（与 backend/app/schemas/on_demand.py 对齐）。 */
export interface OnDemandItem {
  id: number;
  track_id: number;
  product_name: string;
  source_url: string;
  rating: number | null;
  review_date: string;
  summary_60: string;
}

export type OnDemandStatus = "queued" | "running" | "success" | "partial" | "failed";

export interface OnDemandJob {
  id: number;
  keyword: string;
  status: OnDemandStatus;
  item_count: number;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  expires_at: string;
  poll_seconds: number;
  items: OnDemandItem[];
}
