import Link from "next/link";

import { buildProfileHref } from "@/lib/profile-url";
import type { ProfileTheme } from "@/lib/types";

const SEGMENT_COLORS = [
  "bg-sky-500",
  "bg-indigo-500",
  "bg-amber-500",
  "bg-rose-500",
  "bg-emerald-500",
  "bg-violet-500",
  "bg-cyan-600",
  "bg-orange-500",
  "bg-teal-500",
];

const UNCLASSIFIED_COLOR = "bg-slate-300";

function themeKey(theme: ProfileTheme): string {
  return theme.is_unclassified || theme.theme_id === null ? "unclassified" : String(theme.theme_id);
}

function themeColor(theme: ProfileTheme, index: number): string {
  if (theme.is_unclassified) {
    return UNCLASSIFIED_COLOR;
  }
  return SEGMENT_COLORS[index % SEGMENT_COLORS.length];
}

function formatPercent(share: number): string {
  return `${(share * 100).toFixed(1)}%`;
}

/** 差评主题百分比堆叠条：分段与图例均可点击下钻，未归类段补在最后。 */
export function ThemeStackedBar({
  productId,
  themes,
  activeTheme,
}: {
  productId: number;
  themes: ProfileTheme[];
  activeTheme: string | null;
}) {
  if (themes.length === 0) {
    return (
      <p
        data-testid="theme-stack-empty"
        className="rounded-xl border border-dashed border-slate-200 bg-slate-50 px-4 py-6 text-sm text-slate-500"
      >
        近 30 日暂无差评主题数据。
      </p>
    );
  }

  const totalShare = themes.reduce((sum, theme) => sum + Math.max(theme.share, 0), 0);

  return (
    <div>
      <div
        data-testid="theme-bar"
        role="img"
        aria-label="差评主题百分比堆叠条，点击色块查看该主题证据"
        className="flex h-6 w-full overflow-hidden rounded-full bg-slate-100 ring-1 ring-slate-200"
      >
        {themes.map((theme, index) => {
          const key = themeKey(theme);
          const active = activeTheme === key;
          const widthPercent = Math.max(theme.share * 100, 0);
          return (
            <Link
              key={key}
              href={buildProfileHref(productId, { theme: key })}
              prefetch={false}
              data-testid="theme-segment"
              data-theme={key}
              aria-label={`${theme.theme_name} 占 ${formatPercent(theme.share)}，点击查看证据`}
              title={`${theme.theme_name} ${formatPercent(theme.share)}`}
              className={`${themeColor(theme, index)} ${
                active ? "ring-2 ring-slate-900 ring-inset brightness-95" : "hover:opacity-80"
              } transition`}
              style={{ width: `${widthPercent}%` }}
            />
          );
        })}
      </div>
      <p className="mt-2 text-xs text-slate-500">
        共覆盖差评占比 {formatPercent(totalShare)} · 点击色块或图例下钻到主题证据列表
      </p>

      <ul className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-2">
        {themes.map((theme, index) => {
          const key = themeKey(theme);
          const active = activeTheme === key;
          return (
            <li key={key}>
              <Link
                href={buildProfileHref(productId, { theme: key })}
                prefetch={false}
                data-testid="theme-legend-item"
                data-theme={key}
                aria-current={active ? "page" : undefined}
                className={`flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-sm transition ${
                  active
                    ? "border-slate-900 bg-slate-50 font-medium text-slate-900"
                    : "border-slate-200 bg-white text-slate-700 hover:border-slate-400"
                }`}
              >
                <span className="flex min-w-0 items-center gap-2">
                  <span
                    className={`h-2.5 w-2.5 shrink-0 rounded-full ${themeColor(theme, index)}`}
                  />
                  <span className="truncate">{theme.theme_name}</span>
                </span>
                <span className="shrink-0 text-xs tabular-nums text-slate-500">
                  {formatPercent(theme.share)} · 缺口分{" "}
                  {theme.gap_score !== null ? theme.gap_score.toFixed(2) : "—"}
                  {theme.gap_grade ? `（${theme.gap_grade}）` : ""}
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );
}