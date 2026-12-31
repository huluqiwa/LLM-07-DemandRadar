/** DR-045 更新日志展示辅助（页脚与后台共用，避免两处 source 标签分叉）。 */

export const UPDATE_LOG_SOURCE_LABELS: Record<string, string> = {
  appstore_review: "App Store 评论",
  suggest_baidu: "百度联想词",
};

/** 把 source_added 映射格式化为“App Store 评论 N 条、...”文本。 */
export function formatSourceAdded(sourceAdded: Record<string, number>): string {
  return Object.entries(sourceAdded)
    .map(
      ([source, count]) =>
        `${UPDATE_LOG_SOURCE_LABELS[source] ?? source} ${count} 条`,
    )
    .join("、");
}
