import Link from "next/link";

import { EvidenceSummary } from "@/components/EvidenceSummary";
import { buildClusterHref } from "@/lib/cluster-url";
import type { ClusterEvidenceResponse } from "@/lib/types";

const RATING_OPTIONS = [5, 4, 3, 2, 1] as const;

function ratingCount(evidence: ClusterEvidenceResponse, key: string): number {
  const raw = evidence.rating_counts[key];
  return typeof raw === "number" ? raw : 0;
}

function allCount(evidence: ClusterEvidenceResponse): number {
  const fromAll = evidence.rating_counts.all;
  if (typeof fromAll === "number") {
    return fromAll;
  }
  return RATING_OPTIONS.reduce((sum, rating) => sum + ratingCount(evidence, String(rating)), 0);
}

/** 需求卡证据链：按产品分组展示摘要/星级/日期/外链，支持星级过滤与分页。 */
export function ClusterEvidenceChain({
  clusterId,
  activeRating,
  activePage,
  evidence,
}: {
  clusterId: number;
  activeRating: number | null;
  activePage: number;
  evidence: ClusterEvidenceResponse | null;
}) {
  const filterClass = (active: boolean) =>
    `rounded-full border px-3 py-1 text-xs transition ${
      active
        ? "border-slate-900 bg-slate-900 text-white"
        : "border-slate-300 bg-white text-slate-700 hover:border-slate-500"
    }`;

  return (
    <section
      data-testid="evidence-chain"
      className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-lg font-semibold tracking-tight text-slate-900">证据链</h2>
        <span className="text-xs text-slate-500">
          仅展示 ≤60 字摘要，可点回 App Store 原始来源
        </span>
      </div>

      <div
        data-testid="rating-filter"
        className="mt-4 flex flex-wrap items-center gap-2"
        role="navigation"
        aria-label="按星级过滤"
      >
        <Link
          href={buildClusterHref(clusterId, { rating: null, page: 1 })}
          prefetch={false}
          data-testid="rating-filter-all"
          aria-current={activeRating === null ? "page" : undefined}
          className={filterClass(activeRating === null)}
        >
          全部{evidence ? ` (${allCount(evidence)})` : ""}
        </Link>
        {RATING_OPTIONS.map((rating) => (
          <Link
            key={rating}
            href={buildClusterHref(clusterId, { rating, page: 1 })}
            prefetch={false}
            data-testid={`rating-filter-${rating}`}
            aria-current={activeRating === rating ? "page" : undefined}
            className={filterClass(activeRating === rating)}
          >
            {rating}星{evidence ? ` (${ratingCount(evidence, String(rating))})` : ""}
          </Link>
        ))}
      </div>

      {evidence === null ? (
        <p data-testid="evidence-degraded" className="mt-4 text-sm text-amber-800">
          证据链暂时加载失败，请稍后重试。
        </p>
      ) : evidence.total === 0 ? (
        <p
          data-testid="evidence-empty"
          className="mt-4 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-4 py-6 text-center text-sm text-slate-500"
        >
          {activeRating !== null ? "暂无符合条件的证据" : "暂无证据"}
        </p>
      ) : evidence.groups.length === 0 ? (
        <div
          data-testid="evidence-page-empty"
          className="mt-4 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-4 py-6 text-center text-sm text-slate-500"
        >
          <p>当前页没有更多证据</p>
          <Link
            href={buildClusterHref(clusterId, { rating: activeRating, page: 1 })}
            prefetch={false}
            className="mt-2 inline-block font-medium text-sky-700 underline underline-offset-2"
          >
            回到第 1 页
          </Link>
        </div>
      ) : (
        <>
          <p data-testid="evidence-total" className="mt-3 text-xs text-slate-500">
            共 {evidence.total} 条证据，第 {evidence.page} / {evidence.total_pages} 页
          </p>
          <div className="mt-4 space-y-5">
            {evidence.groups.map((group) => (
              <section
                key={group.product_id}
                data-testid="evidence-group"
                data-product-id={group.product_id}
                className="rounded-xl border border-slate-200 bg-slate-50 p-4"
              >
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h3 className="text-base font-semibold text-slate-900">
                    {group.product_name}
                  </h3>
                  <span
                    data-testid="evidence-group-total"
                    className="text-xs text-slate-500"
                  >
                    共 {group.total_count} 条
                  </span>
                </div>
                <ul className="mt-3 space-y-3">
                  {group.items.map((item) => (
                    <li
                      key={item.id}
                      data-testid="evidence-item"
                      className="rounded-xl border border-slate-200 bg-white px-4 py-3"
                    >
                      <p className="text-sm leading-relaxed text-slate-800">
                        <EvidenceSummary text={item.summary_60} />
                      </p>
                      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
                        <span data-testid="evidence-rating">
                          {item.rating !== null ? `${item.rating} 星` : "星级未知"}
                        </span>
                        <span data-testid="evidence-date">{item.review_date}</span>
                        <a
                          href={item.source_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          data-testid="evidence-source-link"
                          className="font-medium text-sky-700 underline underline-offset-2 hover:text-sky-900"
                        >
                          查看原始来源 ↗
                        </a>
                      </div>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </div>
        </>
      )}

      {evidence && evidence.total_pages > 1 ? (
        <nav
          data-testid="evidence-pagination"
          aria-label="证据分页"
          className="mt-5 flex flex-wrap items-center justify-between gap-3 text-sm"
        >
          {evidence.page > 1 ? (
            <Link
              href={buildClusterHref(clusterId, {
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
              href={buildClusterHref(clusterId, {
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