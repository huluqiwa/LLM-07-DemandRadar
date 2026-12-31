import type { Metadata } from "next";
import Link from "next/link";
import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";

import { AdminClusterWorkbench } from "@/components/AdminClusterWorkbench";
import { LogoutButton } from "@/components/LogoutButton";
import { fetchAdminClusterDetail } from "@/lib/admin-server";
import { buildCookieHeader, fetchCurrentUser } from "@/lib/auth-server";

export const metadata: Metadata = {
  title: "簇审核详情 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export const dynamic = "force-dynamic";

function parseId(raw: string): number | null {
  if (!/^[1-9]\d*$/.test(raw)) {
    return null;
  }
  const value = Number(raw);
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

export default async function AdminClusterDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const clusterId = parseId(id);
  if (clusterId === null) {
    notFound();
  }
  const cookieStore = await cookies();
  const cookieHeader = buildCookieHeader(cookieStore.getAll());
  const current = await fetchCurrentUser(cookieHeader);

  if (current.kind === "unauthorized") {
    redirect(`/login?next=/admin/clusters/${clusterId}`);
  }
  if (current.kind === "error") {
    return (
      <main
        data-testid="admin-cluster-unavailable"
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

  const fetched = await fetchAdminClusterDetail(cookieHeader, clusterId);
  if (fetched.kind === "not_found") {
    notFound();
  }
  if (fetched.kind === "error") {
    return (
      <main
        data-testid="admin-cluster-error-page"
        className="mx-auto flex min-h-screen w-full max-w-lg flex-col justify-center px-4 py-10"
      >
        <section className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-center">
          <h1 className="text-lg font-semibold text-amber-950">簇详情暂时不可用</h1>
          <p className="mt-2 text-sm text-amber-900">暂时无法读取该簇，请稍后重试。</p>
          <Link
            href="/admin/clusters"
            className="mt-4 inline-block text-sm font-medium text-slate-900 underline"
          >
            返回审核列表
          </Link>
        </section>
      </main>
    );
  }

  return (
    <main
      data-testid="admin-cluster-detail-page"
      className="mx-auto flex min-h-screen w-full max-w-5xl flex-col px-4 py-10"
    >
      <header className="mb-5 flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-4">
        <div>
          <p className="text-xs text-slate-500">运营后台 · 簇审核详情</p>
          <p className="mt-1 text-sm text-slate-600">当前登录：{current.user.email}（管理员）</p>
        </div>
        <div className="flex items-center gap-3">
          <Link href="/admin/clusters" className="text-sm text-slate-700 underline">
            返回审核列表
          </Link>
          <Link href="/admin" className="text-sm text-slate-700 underline">
            后台首页
          </Link>
          <LogoutButton />
        </div>
      </header>
      <AdminClusterWorkbench initialDetail={fetched.data} />
    </main>
  );
}
