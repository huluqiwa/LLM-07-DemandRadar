import type { Metadata } from "next";
import Link from "next/link";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { AccountDeleteForm } from "@/components/AccountDeleteForm";
import { LogoutButton } from "@/components/LogoutButton";
import { buildCookieHeader, fetchCurrentUser } from "@/lib/auth-server";

export const metadata: Metadata = {
  title: "账号与数据 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export const dynamic = "force-dynamic";

export default async function AccountPage() {
  const cookieStore = await cookies();
  const current = await fetchCurrentUser(buildCookieHeader(cookieStore.getAll()));

  if (current.kind === "unauthorized") {
    redirect("/login?next=/account");
  }

  if (current.kind === "error") {
    return (
      <main
        data-testid="account-unavailable"
        className="mx-auto flex min-h-screen w-full max-w-lg flex-col justify-center px-4 py-10"
      >
        <section className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-center">
          <h1 className="text-lg font-semibold text-amber-950">账号页暂时不可用</h1>
          <p className="mt-2 text-sm text-amber-900">暂时无法确认登录状态，请稍后重试。</p>
          <Link href="/" className="mt-4 inline-block text-sm font-medium text-slate-900 underline">
            返回榜单首页
          </Link>
        </section>
      </main>
    );
  }

  return (
    <main
      data-testid="account-page"
      className="mx-auto flex min-h-screen w-full max-w-2xl flex-col px-4 py-10"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-900">账号与数据</h1>
          <p className="mt-1 text-sm text-slate-600">当前登录：{current.user.email}</p>
        </div>
        <div className="flex items-center gap-3">
          <Link href="/" className="text-sm text-slate-700 underline">
            返回首页
          </Link>
          <LogoutButton />
        </div>
      </div>

      <section className="mt-6 rounded-2xl border border-slate-200 bg-white p-6">
        <h2 className="text-base font-semibold text-slate-900">收藏与反馈</h2>
        <p className="mt-2 text-sm leading-relaxed text-slate-600">
          删除账号时会同时清除你的收藏、反馈、监控词与登录会话；该操作立即生效且不可恢复。
        </p>
      </section>

      <section className="mt-6 rounded-2xl border border-cyan-400/25 bg-slate-950/60 p-6">
        <h2 className="text-base font-semibold text-slate-900">监控词</h2>
        <p className="mt-2 text-sm leading-relaxed text-slate-600">
          每天检查公开联想，命中只做站内展示；数量与长度按配置，安全词自动通过。
        </p>
        <Link
          href="/account/watches"
          className="mt-4 inline-flex min-h-10 items-center rounded-lg border border-cyan-400/40 bg-cyan-400/10 px-3 text-sm font-medium text-cyan-100 transition hover:border-cyan-300 hover:bg-cyan-400/20"
        >
          管理监控词 →
        </Link>
      </section>

      <section className="mt-6 rounded-2xl border border-rose-200 bg-white p-6">
        <h2 className="text-base font-semibold text-rose-900">删除账号</h2>
        {current.user.role === "admin" ? (
          <p data-testid="account-admin-notice" className="mt-2 text-sm text-slate-600">
            管理员账号不能自助删除，请联系负责人处理。
          </p>
        ) : (
          <div className="mt-3">
            <AccountDeleteForm />
          </div>
        )}
      </section>
    </main>
  );
}
