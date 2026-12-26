import { notFound } from "next/navigation";

import {
  ProductProfileDegraded,
  ProductProfileView,
} from "@/components/ProductProfileView";
import { getProductProfile, getProductThemeEvidence } from "@/lib/api";
import { parseProfileQuery } from "@/lib/profile-url";
import { isFromSearch } from "@/lib/search-url";

// 档案页每次请求现做 SSR，仅由后端 Redis 做 300s 单层缓存（不加前端 HTML 缓存）。
export const dynamic = "force-dynamic";

function isValidProductId(value: string): boolean {
  if (!/^[1-9]\d*$/.test(value)) {
    return false;
  }
  const parsed = Number(value);
  return Number.isSafeInteger(parsed) && parsed > 0;
}

export default async function ProductProfilePage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { id } = await params;
  if (!isValidProductId(id)) {
    notFound();
  }

  const rawSearch = await searchParams;
  const query = parseProfileQuery(rawSearch);
  const result = await getProductProfile(id);

  if (result.kind === "not_found") {
    notFound();
  }
  if (result.kind === "error") {
    return <ProductProfileDegraded />;
  }

  const profile = result.data;
  const evidence = query.theme
    ? await getProductThemeEvidence(profile.product.id, {
        theme: query.theme,
        rating: query.rating !== null ? String(query.rating) : null,
        page: query.page > 1 ? String(query.page) : null,
      })
    : null;

  return (
    <ProductProfileView
      profile={profile}
      evidence={evidence}
      activeTheme={query.theme}
      activeRating={query.rating}
      activePage={query.page}
      fromSearch={isFromSearch(rawSearch.from)}
    />
  );
}