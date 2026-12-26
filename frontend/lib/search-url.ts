/** 搜索页 URL 参数解析与长度约束（最多 100 个 Unicode 字符）。 */

export const SEARCH_MAX_QUERY_CHARS = 100;

function firstValue(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

export interface ParsedSearchQuery {
  query: string;
  tooLong: boolean;
}

/** 读取 ?q= 并裁剪空白；超过上限时返回截断后的查询与 tooLong 标记。 */
export function parseSearchQuery(
  raw: Record<string, string | string[] | undefined>,
): ParsedSearchQuery {
  const value = (firstValue(raw.q) ?? "").trim();
  const chars = Array.from(value);
  if (chars.length > SEARCH_MAX_QUERY_CHARS) {
    return { query: chars.slice(0, SEARCH_MAX_QUERY_CHARS).join(""), tooLong: true };
  }
  return { query: value, tooLong: false };
}

/** 判断是否来自搜索跳转：仅当 from=search 时档案页显示顶部变化横幅。 */
export function isFromSearch(value: string | string[] | undefined): boolean {
  const first = (firstValue(value) ?? "").trim();
  return first === "search";
}

/** 生成搜索页链接（供后续复用）。 */
export function buildSearchHref(query: string): string {
  return `/search?q=${encodeURIComponent(query)}`;
}