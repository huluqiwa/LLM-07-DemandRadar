import type { Metadata } from "next";
import Link from "next/link";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { AdminCatalogWorkbench } from "@/components/AdminCatalogWorkbench";
import { LogoutButton } from "@/components/LogoutButton";
import { fetchAdminCatalog } from "@/lib/admin-catalog";
import { buildCookieHeader, fetchCurrentUser } from "@/lib/auth-server";

export const metadata: Metadata = {
  title: "采集目录 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export const dynamic = "force-dynamic";

export default async function AdminCatalogPage() {
  const cookieStore = await cookies();
  const cookieHeader = buildCookieHeader(cookieStore.getAll());
  const current = await fetchCurrentUser(cookieHeader);

  if (current.kind === "unauthorized") {
    redirect("/login?next=/admin/catalog");
  }
  if (current.kind === "error") {
    return (
      <main
        data-testid="admin-catalog-unavailable"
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
        data-testid="admin-catalog-forbidden"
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

  const initial = await fetchAdminCatalog(cookieHeader);

  return (
    <main
      data-testid="admin-catalog-page"
      className="mx-auto flex min-h-screen w-full max-w-6xl flex-col px-4 py-10"
    >
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-900">采集目录</h1>
          <p className="mt-1 text-sm text-slate-600">
            搜索 App Store 候选、加入/停用产品与改品类；目录以数据库为准，改完不需要发版。
          </p>
        </div>
        <LogoutButton />
      </header>
      <nav className="mt-4 flex flex-wrap items-center gap-4 text-sm">
        <Link href="/admin/clusters" className="font-medium text-slate-700 underline">
          簇审核
        </Link>
        <Link href="/admin/themes" className="font-medium text-slate-700 underline">
          主题与意图词表
        </Link>
        <Link href="/admin/tasks" className="font-medium text-slate-700 underline">
          任务监控
        </Link>
        <Link href="/admin" className="font-medium text-slate-700 underline">
          后台首页
        </Link>
      </nav>
      {initial.kind === "error" ? (
        <section
          data-testid="admin-catalog-error"
          className="mt-6 rounded-2xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-900"
        >
          目录暂时加载失败，请刷新重试；搜索与写入接口仍可独立使用。
        </section>
      ) : null}
      <AdminCatalogWorkbench
        initialList={initial.kind === "ok" ? initial.list : null}
        initialCategories={initial.kind === "ok" ? initial.categories : []}
      />
    </main>
  );
}
