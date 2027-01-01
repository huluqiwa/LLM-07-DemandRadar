import type { Metadata } from "next";
import Link from "next/link";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { WatchKeywordManager } from "@/components/WatchKeywordManager";
import { buildCookieHeader, fetchCurrentUser } from "@/lib/auth-server";

export const metadata: Metadata = {
  title: "监控词 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export const dynamic = "force-dynamic";

export default async function WatchKeywordsPage() {
  const cookieStore = await cookies();
  const current = await fetchCurrentUser(buildCookieHeader(cookieStore.getAll()));

  if (current.kind === "unauthorized") {
    redirect("/login?next=/account/watches");
  }

  if (current.kind === "error") {
    return (
      <main className="mx-auto flex min-h-screen w-full max-w-lg flex-col justify-center px-4 py-10">
        <section className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-center">
          <h1 className="text-lg font-semibold text-amber-950">监控词暂时不可用</h1>
          <p className="mt-2 text-sm text-amber-900">暂时无法确认登录状态，请稍后重试。</p>
          <Link href="/" className="mt-4 inline-block text-sm font-medium text-slate-900 underline">
            返回首页
          </Link>
        </section>
      </main>
    );
  }

  return (
    <main
      data-testid="watch-page"
      className="mx-auto flex min-h-screen w-full max-w-3xl flex-col px-4 py-10"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-4">
        <div>
          <p className="cyber-eyebrow">ACCOUNT // WATCH KEYWORDS</p>
          <h1 className="mt-1 text-2xl font-black tracking-tight text-slate-900">监控词</h1>
          <p className="mt-1 text-sm text-slate-600">当前登录：{current.user.email}</p>
        </div>
        <div className="flex items-center gap-3 text-sm">
          <Link href="/account" className="text-slate-700 underline">
            账号与数据
          </Link>
          <Link href="/demand" className="text-cyan-300 underline">
            需求探针
          </Link>
        </div>
      </div>
      <div className="mt-6">
        <WatchKeywordManager />
      </div>
    </main>
  );
}
