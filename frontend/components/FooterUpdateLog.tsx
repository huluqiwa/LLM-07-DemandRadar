import { formatSourceAdded } from "@/lib/update-log";
import type { UpdateLogItem } from "@/lib/types";

/** 前台页脚引用的更新日志摘要（与后台更新日志读同一行）。 */
export function FooterUpdateLog({
  log,
}: {
  log: UpdateLogItem | null | undefined;
}) {
  if (!log) {
    return null;
  }
  const sourceText = formatSourceAdded(log.source_added);
  return (
    <span data-testid="footer-update-log">
      更新日志 {log.log_date}：{sourceText ? `各源新增 ${sourceText} · ` : ""}
      新建簇 <span data-testid="footer-new-clusters">{log.new_clusters}</span> ·
      发布簇{" "}
      <span data-testid="footer-published-clusters">
        {log.published_clusters}
      </span>
    </span>
  );
}
