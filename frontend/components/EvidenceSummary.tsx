/** 公开证据摘要唯一渲染组件：字符级（Unicode code point）截断到 60 字。 */

export const MAX_SUMMARY_CHARS = 60;

/** 按 Unicode 字符截断摘要，保证任何调用方都无法渲染超过 60 字。 */
export function truncateSummary(text: string): string {
  return Array.from(text.trim()).slice(0, MAX_SUMMARY_CHARS).join("");
}

export function EvidenceSummary({
  text,
  className = "",
}: {
  text: string;
  className?: string;
}) {
  const shortText = truncateSummary(text);
  return (
    <span
      data-testid="evidence-summary"
      data-char-count={Array.from(shortText).length}
      className={className}
    >
      {shortText}
    </span>
  );
}