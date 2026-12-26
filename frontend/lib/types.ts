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