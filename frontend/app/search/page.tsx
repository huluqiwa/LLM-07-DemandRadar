import type { Metadata } from "next";
import { redirect } from "next/navigation";

import {
  SearchDegradedState,
  SearchEmptyState,
  SearchPageShell,
  SearchTooLongState,
} from "@/components/SearchPageView";
import { SearchResultView } from "@/components/SearchResultView";
import { getLatestUpdateLogCached, getSearch } from "@/lib/api";
import { parseSearchQuery } from "@/lib/search-url";
import { ssrCacheGetOrLoad, ssrCacheTtlMs } from "@/lib/ssr-data-cache";
import type { SearchFetchResult } from "@/lib/types";

export const metadata: Metadata = {
  title: "搜索 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export const dynamic = "force-dynamic";

// 搜索页保留正常 SSR + 客户端交互（关注按钮、纠错表单需要水合），只把接口结果做进程内
// 短缓存（默认 30 秒、SEARCH_RESULT_CACHE_TTL_MS 可调）：同一查询在窗口内只回源一次接口，
// 高并发下不再把搜索接口打满。只缓存成功结果（同键单飞）；降级结果不缓存，下个请求会重试。
const SEARCH_RESULT_CACHE_TTL_MS = ssrCacheTtlMs("SEARCH_RESULT_CACHE_TTL_MS", 30_000);

async function getSearchCached(query: string): Promise<SearchFetchResult> {
  return ssrCacheGetOrLoad(
    `search:${query}`,
    SEARCH_RESULT_CACHE_TTL_MS,
    () => getSearch(query),
    (result) => result.kind === "ok",
  );
}

function isSafeProductRedirect(url: string): boolean {
  return /^\/product\/[1-9]\d*(?:\?from=search)?$/.test(url);
}

export default async function SearchPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const rawSearch = await searchParams;
  const { query, tooLong } = parseSearchQuery(rawSearch);
  const updateLog = await getLatestUpdateLogCached();

  if (!query) {
    return (
      <SearchPageShell query="" cutoff={null} updateLog={updateLog}>
        <SearchEmptyState />
      </SearchPageShell>
    );
  }

  if (tooLong) {
    return (
      <SearchPageShell query={query} cutoff={null} updateLog={updateLog}>
        <SearchTooLongState />
      </SearchPageShell>
    );
  }

  const result = await getSearchCached(query);
  if (result.kind === "error") {
    return (
      <SearchPageShell query={query} cutoff={null} updateLog={updateLog}>
        <SearchDegradedState />
      </SearchPageShell>
    );
  }

  const data = result.data;
  if (data.intent === "product") {
    if (!isSafeProductRedirect(data.redirect_url)) {
      return (
        <SearchPageShell query={query} cutoff={data.data_cutoff} updateLog={updateLog}>
          <SearchDegradedState />
        </SearchPageShell>
      );
    }
    redirect(data.redirect_url);
  }

  return (
    <SearchPageShell query={data.query} cutoff={data.data_cutoff} updateLog={updateLog}>
      <SearchResultView data={data} />
    </SearchPageShell>
  );
}
