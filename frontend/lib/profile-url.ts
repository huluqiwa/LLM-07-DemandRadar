/** 竞品档案页 URL 查询参数解析与生成（主题下钻、星级过滤、分页）。 */

export interface ProfileQueryState {
  theme: string | null;
  rating: number | null;
  page: number;
}

export interface ProfileQueryInput {
  theme?: string | null;
  rating?: number | null;
  page?: number | null;
}

function firstValue(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

/** 校验主题 key：仅接受安全正整数 theme_id 或 unclassified。 */
export function isValidThemeKey(value: string): boolean {
  if (value === "unclassified") {
    return true;
  }
  if (!/^[1-9]\d*$/.test(value)) {
    return false;
  }
  const parsed = Number(value);
  return Number.isSafeInteger(parsed) && parsed > 0;
}

/** 解析页面查询参数；非法值忽略（不把非法参数传给后端）。 */
export function parseProfileQuery(
  raw: Record<string, string | string[] | undefined>,
): ProfileQueryState {
  const themeRaw = firstValue(raw.theme)?.trim() ?? "";
  const theme = themeRaw && isValidThemeKey(themeRaw) ? themeRaw : null;

  const ratingRaw = firstValue(raw.rating)?.trim() ?? "";
  const ratingNum = /^[1-5]$/.test(ratingRaw) ? Number(ratingRaw) : null;

  const pageRaw = firstValue(raw.page)?.trim() ?? "";
  const pageNum = /^[1-9]\d*$/.test(pageRaw) ? Number(pageRaw) : 1;
  const page = Number.isSafeInteger(pageNum) && pageNum >= 1 ? pageNum : 1;

  return { theme, rating: ratingNum, page };
}

/** 生成竞品档案页链接；切换主题时由调用方决定是否清空 rating/page。 */
export function buildProfileHref(
  productId: number | string,
  query: ProfileQueryInput = {},
): string {
  const params = new URLSearchParams();
  if (query.theme) {
    params.set("theme", query.theme);
  }
  if (query.rating) {
    params.set("rating", String(query.rating));
  }
  if (query.page && query.page > 1) {
    params.set("page", String(query.page));
  }
  const qs = params.toString();
  return `/product/${encodeURIComponent(String(productId))}${qs ? `?${qs}` : ""}`;
}