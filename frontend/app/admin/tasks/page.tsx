import type { Metadata } from "next";
import Link from "next/link";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { AdminTasksWorkbench } from "@/components/AdminTasksWorkbench";
import { LogoutButton } from "@/components/LogoutButton";
import { fetchAdminLogs, fetchAdminTasks } from "@/lib/admin-server";
import { buildCookieHeader, fetchCurrentUser } from "@/lib/auth-server";

export const metadata: Metadata = {
  title: "任务监控与更新日志 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export const dynamic = "force-dynamic";

export default async function AdminTasksPage() {
  const cookieStore = await cookies();
  const cookieHeader = buildCookieHeader(cookieStore.getAll());
  const current = await fetchCurrentUser(cookieHeader);

  if (current.kind === "unauthorized") {
    redirect("/login?next=/admin/tasks");
  }
  if (current.kind === "error") {
    return (
      <main
        data-testid="admin-tasks-unavailable"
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

  const [tasks, logs] = await Promise.all([
    fetchAdminTasks(cookieHeader),
    fetchAdminLogs(cookieHeader),
  ]);
  if (tasks.kind === "unauthorized" || logs.kind === "unauthorized") {
    redirect("/login?next=/admin/tasks");
  }

  return (
    <main
      data-testid="admin-tasks-page"
      className="mx-auto flex min-h-screen w-full max-w-6xl flex-col px-4 py-10"
    >
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-900">
            任务监控与更新日志
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            当前登录：{current.user.email}（管理员）
          </p>
        </div>
        <div className="flex items-center gap-3">
          <Link href="/admin" className="text-sm text-slate-700 underline">
            返回后台首页
          </Link>
          <LogoutButton />
        </div>
      </header>

      <div className="mt-5 flex-1">
        {tasks.kind === "error" || logs.kind === "error" ? (
          <p
            data-testid="admin-tasks-error"
            className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
          >
            任务监控或更新日志暂时加载失败，请稍后刷新。
          </p>
        ) : (
          <AdminTasksWorkbench
            initialTasks={tasks.data}
            initialLogs={logs.data}
          />
        )}
      </div>
    </main>
  );
}
