import type { Metadata } from "next";
import Link from "next/link";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { AdminEvidenceTagsWorkbench } from "@/components/AdminEvidenceTagsWorkbench";
import { LogoutButton } from "@/components/LogoutButton";
import { fetchAdminEvidenceTags } from "@/lib/admin-server";
import { buildCookieHeader, fetchCurrentUser } from "@/lib/auth-server";

export const metadata: Metadata = {
  title: "结构化需求标签 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export const dynamic = "force-dynamic";

export default async function AdminTagsPage() {
  const cookieStore = await cookies();
  const cookieHeader = buildCookieHeader(cookieStore.getAll());
  const current = await fetchCurrentUser(cookieHeader);

  if (current.kind === "unauthorized") {
    redirect("/login?next=/admin/tags");
  }
  if (current.kind === "error") {
    return (
      <main
        data-testid="admin-tags-unavailable"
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

  const tags = await fetchAdminEvidenceTags(cookieHeader, "pending");

  return (
    <main
      data-testid="admin-tags-page"
      className="mx-auto flex min-h-screen w-full max-w-5xl flex-col px-4 py-10"
    >
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-900">
            结构化需求标签
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            仅已批准标签进入公开机会简报；抽取结果默认待审核。
          </p>
        </div>
        <div className="flex items-center gap-3">
          <Link href="/admin" className="text-sm font-medium text-slate-900 underline">
            返回后台
          </Link>
          <LogoutButton />
        </div>
      </header>
      <section className="mt-6">
        {tags.kind === "ok" ? (
          <AdminEvidenceTagsWorkbench
            initialItems={tags.items}
            initialTotal={tags.total}
            initialStatus="pending"
          />
        ) : (
          <p
            data-testid="admin-tags-load-error"
            className="rounded-2xl border border-amber-200 bg-amber-50 p-5 text-sm text-amber-900"
          >
            标签列表暂时加载失败，请稍后刷新。
          </p>
        )}
      </section>
    </main>
  );
}
