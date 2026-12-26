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