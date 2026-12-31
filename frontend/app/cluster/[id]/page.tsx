import { createElement } from "react";
import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { SitePortals } from "@/components/SitePortals";
import {
  getClusterDetail,
  getClusterEvidence,
  getLatestUpdateLogCached,
} from "@/lib/api";
import { isValidClusterId, parseClusterQuery } from "@/lib/cluster-url";
import { isClusterPageDegraded } from "@/lib/degraded";
import { getCachedPageHtml, pageCacheTtlMs } from "@/lib/page-html-cache";
import { ssrCacheGetOrLoad, ssrCacheTtlMs } from "@/lib/ssr-data-cache";
import type { ClusterDetailFetchResult } from "@/lib/types";

// 需求卡页仍按请求进入，但成功的页面渲染结果走进程内页面级 HTML 缓存
// （lib/page-html-cache.ts，默认 300 秒、CLUSTER_HTML_CACHE_TTL_MS 可调）。
// generateMetadata 每请求仍会执行，其接口结果单独做进程内 30 秒缓存（只缓存成功结果，
// 同键单飞；CLUSTER_META_CACHE_TTL_MS 可调），避免元数据让每次请求都回源一次接口。
export const dynamic = "force-dynamic";

const CLUSTER_HTML_CACHE_TTL_MS = pageCacheTtlMs("CLUSTER_HTML_CACHE_TTL_MS", 300_000);
const CLUSTER_META_CACHE_TTL_MS = ssrCacheTtlMs("CLUSTER_META_CACHE_TTL_MS", 30_000);

async function getClusterDetailCached(id: string): Promise<ClusterDetailFetchResult> {
  return ssrCacheGetOrLoad(
    `cluster-detail:${id}`,
    CLUSTER_META_CACHE_TTL_MS,
    () => getClusterDetail(id),
    (result) => result.kind === "ok",
  );
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ id: string }>;
}): Promise<Metadata> {
  const { id } = await params;
  if (!isValidClusterId(id)) {
    return { title: "未找到需求卡 · 需求雷达 Demand Radar" };
  }
  const result = await getClusterDetailCached(id);
  if (result.kind !== "ok") {
    return { title: "需求卡 · 需求雷达 Demand Radar" };
  }
  const cluster = result.data.cluster;
  return {
    title: `${cluster.title} · 需求雷达 Demand Radar`,
    description:
      cluster.one_liner ??
      `${cluster.category_name ?? "未分类"} · ${cluster.theme_name ?? "未分类主题"}，查看真实用户原声证据与同赛道参照产品。`,
  };
}

export default async function ClusterDetailPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { id } = await params;
  if (!isValidClusterId(id)) {
    notFound();
  }
  const rawSearch = await searchParams;
  const query = parseClusterQuery(rawSearch);
  const cacheKey = ["cluster", id, query.rating ?? "", query.page].join(":");

  const html = await getCachedPageHtml({
    key: cacheKey,
    ttlMs: CLUSTER_HTML_CACHE_TTL_MS,
    render: async () => {
      const [result, updateLog] = await Promise.all([
        getClusterDetailCached(id),
        getLatestUpdateLogCached(),
      ]);
      if (result.kind === "not_found") {
        notFound();
      }
      // 动态导入：Next 禁止 Server Component 顶层静态导入 react-dom/server。
      const [{ renderToStaticMarkup }, views] = await Promise.all([
        import("react-dom/server"),
        import("@/components/ClusterDetailView"),
      ]);
      if (result.kind === "error") {
        return {
          html: renderToStaticMarkup(
            createElement(views.ClusterDetailDegraded, { updateLog }),
          ),
          degraded: true,
        };
      }
      const evidence = await getClusterEvidence(id, {
        rating: query.rating,
        page: query.page,
      });
      const rendered = renderToStaticMarkup(
        createElement(views.ClusterDetailView, {
          dataset: result.data,
          evidence,
          activeRating: query.rating,
          activePage: query.page,
          updateLog,
        }),
      );
      // 证据接口失败时视图渲染“暂时加载失败”降级块，整页同样按降级页只缓存 5 秒
      return { html: rendered, degraded: isClusterPageDegraded(evidence) };
    },
  });

  return (
    <>
      <div dangerouslySetInnerHTML={{ __html: html }} />
      <SitePortals
        favoriteClusterId={Number(id)}
        feedbackTargetType="cluster"
        feedbackTargetId={Number(id)}
      />
    </>
  );
}
