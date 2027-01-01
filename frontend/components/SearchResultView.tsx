import Link from "next/link";

import { ClusterCard } from "@/components/ClusterCard";
import { EvidenceSummary } from "@/components/EvidenceSummary";
import { LiveProbePanel } from "@/components/LiveProbePanel";
import { SearchCorrectionForm } from "@/components/SearchCorrectionForm";
import { WatchCta } from "@/components/WatchCta";
import type {
  ClusterListItem,
  SearchExploreResponse,
  SearchVerifyResponse,
} from "@/lib/types";

function ClusterGrid({ clusters }: { clusters: ClusterListItem[] }) {
  return (
    <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {clusters.map((cluster, index) => (
        <ClusterCard key={cluster.id} rank={index + 1} cluster={cluster} />
      ))}
    </div>
  );
}

function VerifyResultView({ data }: { data: SearchVerifyResponse }) {
  const isFallback = data.conclusion.fallback;

  return (
    <div className="space-y-5">
      <section
        data-testid="search-conclusion"
        className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
      >
        <p className="text-xs font-semibold tracking-wide text-slate-500">
          搜索结果 · {data.query}
        </p>
        <p
          data-testid={isFallback ? "search-conclusion-fallback" : "search-conclusion-text"}
          className={
            isFallback
              ? "mt-3 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-4 py-4 text-base leading-relaxed text-slate-700"
              : "mt-3 text-lg font-semibold leading-relaxed text-slate-900 sm:text-xl"
          }
        >
          {data.conclusion.text}
        </p>
        {isFallback ? (
          <div className="mt-4 space-y-3">
            <Link
              href="/demand"
              data-testid="search-demand-link"
              className="inline-flex min-h-10 items-center rounded-lg border border-cyan-400/40 bg-cyan-400/10 px-3 text-sm font-medium text-cyan-100 transition hover:border-cyan-300 hover:bg-cyan-400/20"
            >
              看看用户正在搜的需求 →
            </Link>
            <LiveProbePanel query={data.query} />
          </div>
        ) : null}
        {data.watch_cta_enabled ? (
          <div className="mt-5 border-t border-slate-100 pt-4">
            <WatchCta query={data.query} />
          </div>
        ) : null}
      </section>

      {!isFallback && data.evidence.length > 0 ? (
        <section
          data-testid="search-evidence"
          className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
        >
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-lg font-semibold tracking-tight text-slate-900">
              最硬的三条证据
            </h2>
            <span className="text-xs text-slate-500">
              仅展示 ≤60 字摘要，可点回 App Store 原始来源
            </span>
          </div>
          <ul className="mt-4 space-y-3">
            {data.evidence.slice(0, 3).map((item) => (
              <li
                key={item.id}
                data-testid="search-evidence-item"
                className="rounded-xl border border-slate-200 bg-slate-50"
              >
                <a
                  href={item.source_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  data-testid="search-evidence-link"
                  className="block rounded-xl px-4 py-3 transition hover:border-slate-400 hover:bg-white"
                >
                  <p className="text-sm leading-relaxed text-slate-800">
                    <EvidenceSummary text={item.summary_60} />
                  </p>
                  <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
                    <span>{item.product_name}</span>
                    <span>{item.rating !== null ? `${item.rating} 星` : "星级未知"}</span>
                    <span>{item.review_date}</span>
                    <span className="font-medium text-sky-700 underline underline-offset-2">
                      查看原始来源 ↗
                    </span>
                  </div>
                </a>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {!isFallback && data.landscape ? (
        <section
          data-testid="search-landscape"
          className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
        >
          <h2 className="text-lg font-semibold tracking-tight text-slate-900">竞品格局</h2>
          <p
            data-testid="search-landscape-text"
            className="mt-3 text-base leading-relaxed text-slate-800"
          >
            {data.landscape.text}
          </p>
        </section>
      ) : null}

      {!isFallback && data.clusters.length > 0 ? (
        <section
          data-testid="search-clusters"
          className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
        >
          <h2 className="text-lg font-semibold tracking-tight text-slate-900">相关需求簇</h2>
          <ClusterGrid clusters={data.clusters} />
        </section>
      ) : null}

      {data.closest_clusters.length > 0 ? (
        <section
          data-testid="closest-clusters"
          className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
        >
          <h2 className="text-lg font-semibold tracking-tight text-slate-900">
            最接近的 {data.closest_clusters.length} 个需求簇
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            当前查询没有足够的直接证据，可以先从这些已发布需求簇看起。
          </p>
          <ClusterGrid clusters={data.closest_clusters} />
        </section>
      ) : null}

      {data.correction_enabled && data.product_options.length > 0 ? (
        <SearchCorrectionForm query={data.query} options={data.product_options} />
      ) : null}
    </div>
  );
}

function ExploreResultView({ data }: { data: SearchExploreResponse }) {
  const categoryName = data.category?.name ?? null;
  const hasClusters = data.clusters.length > 0;
  const fallbackClusters = data.closest_clusters;

  return (
    <div data-testid="search-explore" className="space-y-5">
      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
        <p className="text-xs font-semibold tracking-wide text-slate-500">品类概览 · {data.query}</p>
        <h1 className="mt-2 break-words text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
          {categoryName ?? "搜索结果"}
        </h1>
        <div
          data-testid="search-track-judgment"
          className="mt-4 rounded-xl bg-slate-50 px-4 py-4"
        >
          <p
            data-testid={
              data.track_judgment.fallback
                ? "search-track-judgment-fallback"
                : "search-track-judgment-text"
            }
            className="text-base leading-relaxed text-slate-800"
          >
            {data.track_judgment.text}
          </p>
        </div>
      </section>

      {hasClusters ? (
        <section
          data-testid="search-clusters"
          className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
        >
          <h2 className="text-lg font-semibold tracking-tight text-slate-900">
            {categoryName ? `${categoryName} Top ${data.clusters.length}` : "相关需求簇"}
          </h2>
          <ClusterGrid clusters={data.clusters} />
        </section>
      ) : null}

      {!hasClusters && fallbackClusters.length > 0 ? (
        <section
          data-testid="closest-clusters"
          className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
        >
          <h2 className="text-lg font-semibold tracking-tight text-slate-900">
            最接近的 {fallbackClusters.length} 个需求簇
          </h2>
          <ClusterGrid clusters={fallbackClusters} />
        </section>
      ) : null}

      {!hasClusters && fallbackClusters.length === 0 ? (
        <section
          data-testid="search-explore-empty"
          className="rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-10 text-center text-sm text-slate-600"
        >
          这个品类暂时还没有可展示的需求簇，可以先回到榜单首页看看其它已发布内容，或看看用户正在搜的需求。
          <div className="mt-4">
            <Link
              href="/demand"
              data-testid="search-demand-link"
              className="inline-flex min-h-10 items-center rounded-lg border border-cyan-400/40 bg-cyan-400/10 px-3 text-sm font-medium text-cyan-100 transition hover:border-cyan-300 hover:bg-cyan-400/20"
            >
              看看需求探针 →
            </Link>
          </div>
          <div className="mt-4 text-left">
            <LiveProbePanel query={data.query} />
          </div>
        </section>
      ) : null}
    </div>
  );
}

/** 搜索三分支中 verify / explore 的结果视图（product 由页面重定向处理）。 */
export function SearchResultView({
  data,
}: {
  data: SearchVerifyResponse | SearchExploreResponse;
}) {
  if (data.intent === "verify_hypothesis") {
    return <VerifyResultView data={data} />;
  }
  return <ExploreResultView data={data} />;
}