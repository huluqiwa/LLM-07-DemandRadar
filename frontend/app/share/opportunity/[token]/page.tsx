import { createElement } from "react";
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { getSharedOpportunity } from "@/lib/api";
import { formatShanghaiDate } from "@/lib/date-format";

export const dynamic = "force-dynamic";

const TOKEN_RE = /^[A-Za-z0-9_-]{20,128}$/;

export const metadata: Metadata = {
  title: "只读分享 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export default async function SharedOpportunityPage({
  params,
}: {
  params: Promise<{ token: string }>;
}) {
  const { token } = await params;
  if (!TOKEN_RE.test(token)) {
    notFound();
  }
  const result = await getSharedOpportunity(token);
  if (result.kind === "not_found") {
    notFound();
  }
  if (result.kind === "error") {
    return (
      <main
        data-testid="share-unavailable"
        className="mx-auto flex min-h-screen max-w-lg flex-col justify-center px-4 py-10"
      >
        <section className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-center">
          <h1 className="text-lg font-semibold text-amber-950">分享页暂时不可用</h1>
          <p className="mt-2 text-sm text-amber-900">数据暂时没有加载出来，请稍后重试。</p>
          <Link href="/" className="mt-4 inline-block text-sm font-medium text-slate-900 underline">
            返回榜单首页
          </Link>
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
      dataset: result.data.brief,
      readOnly: true,
      shareNotice: `只读分享 · 有效期至 ${formatShanghaiDate(result.data.expires_at)}`,
    }),
  );
  return <div dangerouslySetInnerHTML={{ __html: html }} />;
}
