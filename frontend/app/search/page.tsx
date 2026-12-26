import type { Metadata } from "next";
import { redirect } from "next/navigation";

import {
  SearchDegradedState,
  SearchEmptyState,
  SearchPageShell,
  SearchTooLongState,
} from "@/components/SearchPageView";
import { SearchResultView } from "@/components/SearchResultView";
import { getSearch } from "@/lib/api";
import { parseSearchQuery } from "@/lib/search-url";

export const metadata: Metadata = {
  title: "搜索 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export const dynamic = "force-dynamic";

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

  if (!query) {
    return (
      <SearchPageShell query="" cutoff={null}>
        <SearchEmptyState />
      </SearchPageShell>
    );
  }

  if (tooLong) {
    return (
      <SearchPageShell query={query} cutoff={null}>
        <SearchTooLongState />
      </SearchPageShell>
    );
  }

  const result = await getSearch(query);
  if (result.kind === "error") {
    return (
      <SearchPageShell query={query} cutoff={null}>
        <SearchDegradedState />
      </SearchPageShell>
    );
  }

  const data = result.data;
  if (data.intent === "product") {
    if (!isSafeProductRedirect(data.redirect_url)) {
      return (
        <SearchPageShell query={query} cutoff={data.data_cutoff}>
          <SearchDegradedState />
        </SearchPageShell>
      );
    }
    redirect(data.redirect_url);
  }

  return (
    <SearchPageShell query={data.query} cutoff={data.data_cutoff}>
      <SearchResultView data={data} />
    </SearchPageShell>
  );
}