import { createElement } from "react";
import type { Metadata } from "next";
import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";

import { PrintTrigger } from "@/components/PrintTrigger";
import { getExportConfig, getLatestUpdateLogCached, getOpportunityBrief } from "@/lib/api";
import { buildCookieHeader, fetchCurrentUser } from "@/lib/auth-server";
import { isValidClusterId } from "@/lib/cluster-url";

export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "打印机会简报 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export default async function OpportunityPrintPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  if (!isValidClusterId(id)) {
    notFound();
  }
  const exportCfg = await getExportConfig();
  if (exportCfg === null) {
    return (
      <main
        data-testid="print-unavailable"
        className="mx-auto flex min-h-screen max-w-lg flex-col justify-center px-4 py-10"
      >
        <section className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-center">
          <h1 className="text-lg font-semibold text-amber-950">打印视图暂时不可用</h1>
          <p className="mt-2 text-sm text-amber-900">导出配置暂时没有加载出来，请稍后重试。</p>
          <a
            href={`/opportunity/${id}`}
            className="mt-4 inline-block text-sm font-medium text-slate-900 underline"
          >
            返回机会简报
          </a>
        </section>
      </main>
    );
  }
  if (!exportCfg.enabled) {
    return (
      <main
        data-testid="print-disabled"
        className="mx-auto flex min-h-screen max-w-lg flex-col justify-center px-4 py-10"
      >
        <section className="rounded-2xl border border-slate-200 bg-slate-50 p-6 text-center">
          <h1 className="text-lg font-semibold text-slate-900">打印与导出暂未开放</h1>
          <p className="mt-2 text-sm text-slate-600">当前已关闭导出与分享能力。</p>
          <a
            href={`/opportunity/${id}`}
            className="mt-4 inline-block text-sm font-medium text-slate-900 underline"
          >
            返回机会简报
          </a>
        </section>
      </main>
    );
  }
  const cookieStore = await cookies();
  const current = await fetchCurrentUser(buildCookieHeader(cookieStore.getAll()));
  if (current.kind === "unauthorized") {
    redirect(`/login?next=${encodeURIComponent(`/opportunity/${id}/print`)}`);
  }
  if (current.kind === "error") {
    return (
      <main className="mx-auto flex min-h-screen max-w-lg flex-col justify-center px-4 py-10">
        <section className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-center">
          <h1 className="text-lg font-semibold text-amber-950">打印视图暂时不可用</h1>
          <p className="mt-2 text-sm text-amber-900">暂时无法确认登录状态，请稍后重试。</p>
          <a
            href={`/opportunity/${id}`}
            className="mt-4 inline-block text-sm font-medium text-slate-900 underline"
          >
            返回机会简报
          </a>
        </section>
      </main>
    );
  }

  const [result, updateLog] = await Promise.all([
    getOpportunityBrief(id),
    getLatestUpdateLogCached(),
  ]);
  if (result.kind === "not_found") {
    notFound();
  }
  if (result.kind === "error") {
    return (
      <main className="mx-auto flex min-h-screen max-w-lg flex-col justify-center px-4 py-10">
        <section className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-center">
          <h1 className="text-lg font-semibold text-amber-950">机会简报暂时不可用</h1>
          <p className="mt-2 text-sm text-amber-900">数据暂时没有加载出来，请稍后再试。</p>
          <a
            href={`/opportunity/${id}`}
            className="mt-4 inline-block text-sm font-medium text-slate-900 underline"
          >
            返回机会简报
          </a>
        </section>
      </main>
    );
  }

  const [{ renderToStaticMarkup }, views] = await Promise.all([
    import("react-dom/server"),
    import("@/components/OpportunityBriefView"),
  ]);
  const html = renderToStaticMarkup(
    createElement(views.OpportunityBriefView, {
      dataset: result.data,
      updateLog,
      readOnly: true,
    }),
  );
  return (
    <>
      <PrintTrigger clusterId={Number(id)} />
      <div dangerouslySetInnerHTML={{ __html: html }} />
    </>
  );
}
