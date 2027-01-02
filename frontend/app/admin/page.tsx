import type { Metadata } from "next";
import Link from "next/link";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { LogoutButton } from "@/components/LogoutButton";
import { fetchPendingFeedback } from "@/lib/admin-server";
import { buildCookieHeader, fetchCurrentUser } from "@/lib/auth-server";

export const metadata: Metadata = {
  title: "运营后台 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export const dynamic = "force-dynamic";

export default async function AdminPage() {
  const cookieStore = await cookies();
  const cookieHeader = buildCookieHeader(cookieStore.getAll());
  const current = await fetchCurrentUser(cookieHeader);

  if (current.kind === "unauthorized") {
    redirect("/login?next=/admin");
  }

  if (current.kind === "error") {
    return (
      <main
        data-testid="admin-unavailable"
        className="mx-auto flex min-h-screen w-full max-w-lg flex-col justify-center px-4 py-10"
      >
        <section className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-center">
          <h1 className="text-lg font-semibold text-amber-950">后台暂时不可用</h1>
          <p className="mt-2 text-sm text-amber-900">暂时无法确认登录状态，请稍后重试。</p>
          <Link href="/" className="mt-4 inline-block text-sm font-medium text-slate-900 underline">
            返回榜单首页
          </Link>
        </section>
      </main>
    );
  }

  if (current.user.role !== "admin") {
    return (
      <main
        data-testid="admin-forbidden"
        className="mx-auto flex min-h-screen w-full max-w-lg flex-col justify-center px-4 py-10"
      >
        <section className="space-y-4 rounded-2xl border border-rose-200 bg-rose-50 p-6 text-center">
          <h1 className="text-lg font-semibold text-rose-950">无权限访问运营后台</h1>
          <p className="text-sm text-rose-900">
            当前登录用户 {current.user.email} 不是运营管理员。
          </p>
          <div className="flex flex-wrap items-center justify-center gap-3">
            <Link href="/" className="text-sm font-medium text-slate-900 underline">
              返回榜单首页
            </Link>
            <LogoutButton />
          </div>
        </section>
      </main>
    );
  }

  const feedback = await fetchPendingFeedback(cookieHeader);

  return (
    <main
      data-testid="admin-shell"
      className="mx-auto flex min-h-screen w-full max-w-3xl flex-col px-4 py-10"
    >
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-900">运营后台</h1>
          <p className="mt-1 text-sm text-slate-600">
            当前登录：{current.user.email}（管理员）
          </p>
        </div>
        <LogoutButton />
      </header>
      <section className="mt-6 rounded-2xl border border-slate-200 bg-white p-6">
        <h2 className="text-base font-semibold text-slate-900">后台功能建设中</h2>
        <p className="mt-2 text-sm leading-relaxed text-slate-600">
          登录与角色校验已接入。簇审核发布、主题词表配置、任务监控与采集目录管理将随
          DR-043 ~ DR-047 陆续开放。
        </p>
        <div className="mt-4 flex flex-wrap items-center gap-4">
          <Link
            href="/admin/clusters"
            data-testid="admin-clusters-link"
            className="text-sm font-medium text-slate-900 underline"
          >
            进入簇审核发布 →
          </Link>
          <Link
            href="/admin/themes"
            data-testid="admin-themes-link"
            className="text-sm font-medium text-slate-900 underline"
          >
            进入词表配置 →
          </Link>
          <Link
            href="/admin/tasks"
            data-testid="admin-tasks-link"
            className="text-sm font-medium text-slate-900 underline"
          >
            进入任务监控与更新日志 →
          </Link>
          <Link
            href="/admin/catalog"
            data-testid="admin-catalog-link"
            className="text-sm font-medium text-slate-900 underline"
          >
            进入采集目录 →
          </Link>
          <Link
            href="/admin/tags"
            data-testid="admin-tags-link"
            className="text-sm font-medium text-slate-900 underline"
          >
            进入结构化标签 →
          </Link>
          <Link href="/" className="text-sm font-medium text-slate-900 underline">
            返回榜单首页
          </Link>
        </div>
      </section>
      <section
        data-testid="admin-feedback-section"
        className="mt-6 rounded-2xl border border-slate-200 bg-white p-6"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900">待处理反馈</h2>
          {feedback.kind === "ok" ? (
            <span className="text-xs text-slate-500">待处理 {feedback.total} 条</span>
          ) : null}
        </div>
        {feedback.kind === "error" ? (
          <p data-testid="admin-feedback-unavailable" className="mt-3 text-sm text-amber-800">
            待处理反馈暂时加载失败，请稍后刷新。
          </p>
        ) : feedback.items.length === 0 ? (
          <p data-testid="admin-feedback-empty" className="mt-3 text-sm text-slate-600">
            暂无待处理反馈
          </p>
        ) : (
          <ul data-testid="admin-feedback-list" className="mt-3 space-y-3">
            {feedback.items.map((item) => (
              <li
                key={item.id}
                className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-sm"
              >
                <p className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
                  <span>#{item.id}</span>
                  <span>{item.target_type}{item.target_id !== null ? ` #${item.target_id}` : ""}</span>
                  <span>{item.created_at}</span>
                </p>
                <p className="mt-1 whitespace-pre-wrap break-words text-slate-800">
                  {item.content}
                </p>
              </li>
            ))}
          </ul>
        )}
      </section>
    </main>
  );
}
