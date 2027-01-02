import { createElement } from "react";
import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { OpportunityActions } from "@/components/OpportunityActions";
import { getLatestUpdateLogCached, getOpportunityBrief } from "@/lib/api";
import { isValidClusterId } from "@/lib/cluster-url";
import { getCachedPageHtml, pageCacheTtlMs } from "@/lib/page-html-cache";
import { ssrCacheGetOrLoad, ssrCacheTtlMs } from "@/lib/ssr-data-cache";

export const dynamic = "force-dynamic";

const OPPORTUNITY_HTML_CACHE_TTL_MS = pageCacheTtlMs(
  "OPPORTUNITY_HTML_CACHE_TTL_MS",
  300_000,
);
const OPPORTUNITY_META_CACHE_TTL_MS = ssrCacheTtlMs(
  "OPPORTUNITY_META_CACHE_TTL_MS",
  30_000,
);

async function getOpportunityBriefCached(id: string) {
  return ssrCacheGetOrLoad(
    `opportunity-meta:${id}`,
    OPPORTUNITY_META_CACHE_TTL_MS,
    () => getOpportunityBrief(id),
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
    return { title: "未找到机会简报 · 需求雷达 Demand Radar" };
  }
  const result = await getOpportunityBriefCached(id);
  if (result.kind !== "ok") {
    return { title: "机会简报 · 需求雷达 Demand Radar" };
  }
  return {
    title: `${result.data.summary.title} · 机会简报 · 需求雷达 Demand Radar`,
    description:
      result.data.summary.one_liner ??
      "按当前证据给出下一步验证建议、竞品缺口与证据清单。",
  };
}

export default async function OpportunityBriefPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  if (!isValidClusterId(id)) {
    notFound();
  }
  const html = await getCachedPageHtml({
    key: `opportunity:${id}`,
    ttlMs: OPPORTUNITY_HTML_CACHE_TTL_MS,
    render: async () => {
      const [result, updateLog] = await Promise.all([
        getOpportunityBriefCached(id),
        getLatestUpdateLogCached(),
      ]);
      if (result.kind === "not_found") {
        notFound();
      }
      const [{ renderToStaticMarkup }, views] = await Promise.all([
        import("react-dom/server"),
        import("@/components/OpportunityBriefView"),
      ]);
      if (result.kind === "error") {
        return {
          html: renderToStaticMarkup(
            createElement(views.OpportunityBriefDegraded, {
              clusterId: Number(id),
              updateLog,
            }),
          ),
          degraded: true,
        };
      }
      try {
        return {
          html: renderToStaticMarkup(
            createElement(views.OpportunityBriefView, {
              dataset: result.data,
              updateLog,
            }),
          ),
          degraded: false,
        };
      } catch (err) {
        console.error(
          `[opportunity] render error=${err instanceof Error ? err.name : "unknown"}`,
        );
        return {
          html: renderToStaticMarkup(
            createElement(views.OpportunityBriefDegraded, {
              clusterId: Number(id),
              updateLog,
            }),
          ),
          degraded: true,
        };
      }
    },
  });

  return (
    <>
      <div dangerouslySetInnerHTML={{ __html: html }} />
      <OpportunityActions clusterId={Number(id)} />
    </>
  );
}
