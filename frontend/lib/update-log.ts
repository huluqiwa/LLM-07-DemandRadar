/** DR-045 更新日志展示辅助（页脚与后台共用，避免两处 source 标签分叉）。 */

export const UPDATE_LOG_SOURCE_LABELS: Record<string, string> = {
  appstore_review: "App Store 评论",
  suggest_baidu: "百度联想词",
  baidu: "百度需求联想",
  "360": "360 需求联想",
  sogou: "搜狗需求联想",
  bilibili: "B站需求联想",
};

// source_added 落在 JSONB 里，键顺序由 PostgreSQL 重排；展示顺序在前端固定，
// 保证页脚与后台每次刷新一致（未列出的来源按名称排序排在后面）。
const SOURCE_ORDER = ["appstore_review", "suggest_baidu", "baidu", "360", "sogou", "bilibili"];

function sourceRank(source: string): number {
  const index = SOURCE_ORDER.indexOf(source);
  return index === -1 ? SOURCE_ORDER.length : index;
}

/** 把 source_added 映射格式化为“App Store 评论 N 条、...”文本。 */
export function formatSourceAdded(sourceAdded: Record<string, number>): string {
  return Object.entries(sourceAdded)
    .sort(([a], [b]) => sourceRank(a) - sourceRank(b) || a.localeCompare(b))
    .map(
      ([source, count]) =>
        `${UPDATE_LOG_SOURCE_LABELS[source] ?? source} ${count} 条`,
    )
    .join("、");
}
