import Link from "next/link";

import { EvidenceSummary } from "@/components/EvidenceSummary";
import { buildProfileHref } from "@/lib/profile-url";
import type { ThemeEvidenceResponse } from "@/lib/types";

const RATING_OPTIONS = [5, 4, 3, 2, 1] as const;

/** 主题下钻证据面板：仅展示 summary_60、星级、日期、来源外链；支持星级过滤与分页。 */
export function ThemeEvidencePanel({
  productId,
  themeKey,
  themeLabel,
  activeRating,
  activePage,
  evidence,
}: {
  productId: number;
  themeKey: string;
  themeLabel: string;
  activeRating: number | null;
  activePage: number;
  evidence: ThemeEvidenceResponse | null;
}) {
  return (
    <section
      data-testid="theme-evidence-panel"
      aria-label={`${themeLabel} 主题证据列表`}
      className="mt-6 rounded-2xl border border-slate-200 bg-slate-50 p-4 sm:p-5"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-base font-semibold text-slate-900">「{themeLabel}」证据列表</h3>
        {evidence ? (
          <p className="text-xs text-slate-500">共 {evidence.total} 条证据</p>
        ) : null}
      </div>

      <div
        data-testid="rating-filter"
        className="mt-3 flex flex-wrap items-center gap-2"
        role="navigation"
        aria-label="按星级过滤"
      >
        <Link
          href={buildProfileHref(productId, { theme: themeKey })}
          prefetch={false}
          aria-current={activeRating === null ? "page" : undefined}
          className={`rounded-full border px-3 py-1 text-xs transition ${
            activeRating === null
              ? "border-slate-900 bg-slate-900 text-white"
              : "border-slate-300 bg-white text-slate-700 hover:border-slate-500"
          }`}
        >
          全部
        </Link>
        {RATING_OPTIONS.map((rating) => (
          <Link
            key={rating}
            href={buildProfileHref(productId, { theme: themeKey, rating })}
            prefetch={false}
            aria-current={activeRating === rating ? "page" : undefined}
            className={`rounded-full border px-3 py-1 text-xs transition ${
              activeRating === rating
                ? "border-slate-900 bg-slate-900 text-white"
                : "border-slate-300 bg-white text-slate-700 hover:border-slate-500"
            }`}
          >
            {rating}星
          </Link>
        ))}
      </div>

      {evidence === null ? (
        <p data-testid="theme-evidence-degraded" className="mt-4 text-sm text-amber-800">
          主题证据暂时加载失败，请稍后重试。
        </p>
      ) : evidence.items.length === 0 ? (
        <p
          data-testid="theme-evidence-empty"
          className="mt-4 rounded-xl border border-dashed border-slate-300 bg-white px-4 py-6 text-center text-sm text-slate-500"
        >
          该主题下暂无符合条件的证据
        </p>
      ) : (
        <ul data-testid="theme-evidence-list" className="mt-4 space-y-3">
          {evidence.items.map((item) => (
            <li
              key={item.id}
              data-testid="theme-evidence-item"
              className="rounded-xl border border-slate-200 bg-white px-4 py-3"
            >
              <p className="text-sm leading-relaxed text-slate-800">
                <EvidenceSummary text={item.summary_60} />
              </p>
              <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
                <span>{item.rating !== null ? `${item.rating} 星` : "星级未知"}</span>
                <span>{item.review_date}</span>
                <a
                  href={item.source_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  data-testid="theme-evidence-source-link"
                  className="font-medium text-sky-700 underline underline-offset-2 hover:text-sky-900"
                >
                  查看原始来源 ↗
                </a>
              </div>
            </li>
          ))}
        </ul>
      )}

      {evidence && evidence.total_pages > 1 ? (
        <nav
          data-testid="theme-evidence-pagination"
          aria-label="证据分页"
          className="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm"
        >
          {evidence.page > 1 ? (
            <Link
              href={buildProfileHref(productId, {
                theme: themeKey,
                rating: activeRating,
                page: evidence.page - 1,
              })}
              prefetch={false}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-slate-700 hover:border-slate-500"
            >
              上一页
            </Link>
          ) : (
            <span className="rounded-lg border border-slate-200 px-3 py-1.5 text-slate-300">
              上一页
            </span>
          )}
          <span className="text-xs text-slate-500">
            第 {evidence.page} / {evidence.total_pages} 页
          </span>
          {evidence.page < evidence.total_pages ? (
            <Link
              href={buildProfileHref(productId, {
                theme: themeKey,
                rating: activeRating,
                page: evidence.page + 1,
              })}
              prefetch={false}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-slate-700 hover:border-slate-500"
            >
              下一页
            </Link>
          ) : (
            <span className="rounded-lg border border-slate-200 px-3 py-1.5 text-slate-300">
              下一页
            </span>
          )}
        </nav>
      ) : null}
      <p className="sr-only">当前页码 {activePage}</p>
    </section>
  );
}