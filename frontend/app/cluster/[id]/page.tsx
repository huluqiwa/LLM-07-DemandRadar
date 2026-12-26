import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { cache } from "react";

import {
  ClusterDetailDegraded,
  ClusterDetailView,
} from "@/components/ClusterDetailView";
import { getClusterDetail, getClusterEvidence } from "@/lib/api";
import { isValidClusterId, parseClusterQuery } from "@/lib/cluster-url";

// 需求卡页每次请求现做 SSR，仅由后端 Redis 做 300s 单层缓存（不加前端 HTML 缓存）。
export const dynamic = "force-dynamic";

const getClusterDetailForPage = cache(getClusterDetail);

export async function generateMetadata({
  params,
}: {
  params: Promise<{ id: string }>;
}): Promise<Metadata> {
  const { id } = await params;
  if (!isValidClusterId(id)) {
    return { title: "未找到需求卡 · 需求雷达 Demand Radar" };
  }
  const result = await getClusterDetailForPage(id);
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

  const result = await getClusterDetailForPage(id);
  if (result.kind === "not_found") {
    notFound();
  }
  if (result.kind === "error") {
    return <ClusterDetailDegraded />;
  }

  const rawSearch = await searchParams;
  const query = parseClusterQuery(rawSearch);
  const evidence = await getClusterEvidence(id, {
    rating: query.rating,
    page: query.page,
  });

  return (
    <ClusterDetailView
      dataset={result.data}
      evidence={evidence}
      activeRating={query.rating}
      activePage={query.page}
    />
  );
}