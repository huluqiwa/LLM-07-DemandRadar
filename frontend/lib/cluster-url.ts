/** 需求卡页 URL 查询参数解析与生成（星级过滤、分页）。 */

export interface ClusterQueryState {
  rating: number | null;
  page: number;
}

export interface ClusterQueryInput {
  rating?: number | null;
  page?: number | null;
}

function firstValue(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

/** 需求卡编号仅接受安全范围内的正整数字符串。 */
export function isValidClusterId(value: string): boolean {
  if (!/^[1-9]\d*$/.test(value)) {
    return false;
  }
  const parsed = Number(value);
  return Number.isSafeInteger(parsed) && parsed > 0;
}

/** 解析查询参数：非法值一律忽略（按全部星级 / 第 1 页处理），不传给后端。 */
export function parseClusterQuery(
  raw: Record<string, string | string[] | undefined>,
): ClusterQueryState {
  const ratingRaw = firstValue(raw.rating)?.trim() ?? "";
  const rating = /^[1-5]$/.test(ratingRaw) ? Number(ratingRaw) : null;

  const pageRaw = firstValue(raw.page)?.trim() ?? "";
  const pageNum = /^[1-9]\d*$/.test(pageRaw) ? Number(pageRaw) : 1;
  const page = Number.isSafeInteger(pageNum) && pageNum >= 1 ? pageNum : 1;

  return { rating, page };
}

/** 生成需求卡页链接；切换星级时由调用方传 page=1，翻页时保留 rating。 */
export function buildClusterHref(
  clusterId: number | string,
  query: ClusterQueryInput = {},
): string {
  const params = new URLSearchParams();
  if (query.rating) {
    params.set("rating", String(query.rating));
  }
  if (query.page && query.page > 1) {
    params.set("page", String(query.page));
  }
  const qs = params.toString();
  return `/cluster/${encodeURIComponent(String(clusterId))}${qs ? `?${qs}` : ""}`;
}