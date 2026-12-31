import { createElement } from "react";
import { notFound } from "next/navigation";

import { SitePortals } from "@/components/SitePortals";
import {
  getLatestUpdateLogCached,
  getProductProfile,
  getProductThemeEvidence,
} from "@/lib/api";
import { isProfilePageDegraded } from "@/lib/degraded";
import { getCachedPageHtml, pageCacheTtlMs } from "@/lib/page-html-cache";
import { parseProfileQuery } from "@/lib/profile-url";
import { isFromSearch } from "@/lib/search-url";

// 档案页仍按请求进入，但成功的页面渲染结果走进程内页面级 HTML 缓存
// （lib/page-html-cache.ts，默认 300 秒、PROFILE_HTML_CACHE_TTL_MS 可调）：
// 200 并发压测下 React SSR 是 CPU 瓶颈；过期后重建，降级页只缓存 5 秒。
export const dynamic = "force-dynamic";

const PROFILE_HTML_CACHE_TTL_MS = pageCacheTtlMs("PROFILE_HTML_CACHE_TTL_MS", 300_000);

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
  const fromSearch = isFromSearch(rawSearch.from);
  const cacheKey = [
    "profile",
    id,
    query.theme ?? "",
    query.rating ?? "",
    query.page,
    fromSearch ? "search" : "direct",
  ].join(":");

  const html = await getCachedPageHtml({
    key: cacheKey,
    ttlMs: PROFILE_HTML_CACHE_TTL_MS,
    render: async () => {
      const [result, updateLog] = await Promise.all([
        getProductProfile(id),
        getLatestUpdateLogCached(),
      ]);
      if (result.kind === "not_found") {
        notFound();
      }
      // 动态导入：Next 禁止 Server Component 顶层静态导入 react-dom/server。
      const [{ renderToStaticMarkup }, views] = await Promise.all([
        import("react-dom/server"),
        import("@/components/ProductProfileView"),
      ]);
      if (result.kind === "error") {
        return {
          html: renderToStaticMarkup(
            createElement(views.ProductProfileDegraded, { updateLog }),
          ),
          degraded: true,
        };
      }
      const profile = result.data;
      const evidence = query.theme
        ? await getProductThemeEvidence(profile.product.id, {
            theme: query.theme,
            rating: query.rating !== null ? String(query.rating) : null,
            page: query.page > 1 ? String(query.page) : null,
          })
        : null;
      const rendered = renderToStaticMarkup(
        createElement(views.ProductProfileView, {
          profile,
          evidence,
          activeTheme: query.theme,
          activeRating: query.rating,
          activePage: query.page,
          fromSearch,
          updateLog,
        }),
      );
      // 下钻证据接口失败时视图渲染“暂时加载失败”降级块，整页同样按降级页只缓存 5 秒
      return { html: rendered, degraded: isProfilePageDegraded(query.theme, evidence) };
    },
  });

  return (
    <>
      <div dangerouslySetInnerHTML={{ __html: html }} />
      <SitePortals
        feedbackTargetType="product"
        feedbackTargetId={Number(id)}
      />
    </>
  );
}
