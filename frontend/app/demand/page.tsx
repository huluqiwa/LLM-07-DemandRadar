import type { Metadata } from "next";

import {
  DemandDegradedState,
  DemandPageShell,
  DemandPageView,
} from "@/components/DemandPageView";
import { getDemandProbesCached, getLatestUpdateLogCached } from "@/lib/api";

export const metadata: Metadata = {
  title: "需求探针 · 需求雷达 Demand Radar",
  description: "公开搜索联想里的未满足需求信号：来源覆盖、排名与出现天数，不是搜索量。",
};

export const dynamic = "force-dynamic";

export default async function DemandPage() {
  const [result, updateLog] = await Promise.all([
    getDemandProbesCached(20),
    getLatestUpdateLogCached(),
  ]);

  if (result.kind === "error") {
    return (
      <DemandPageShell updatedAt={null} updateLog={updateLog}>
        <DemandDegradedState />
      </DemandPageShell>
    );
  }

  return (
    <DemandPageShell updatedAt={result.data.data_updated_at} updateLog={updateLog}>
      <DemandPageView data={result.data} />
    </DemandPageShell>
  );
}
