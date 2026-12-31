import type { Metadata } from "next";
import Link from "next/link";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { LogoutButton } from "@/components/LogoutButton";
import { fetchAdminClusters } from "@/lib/admin-server";
import { buildCookieHeader, fetchCurrentUser } from "@/lib/auth-server";

export const metadata: Metadata = {
  title: "簇审核发布 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export const dynamic = "force-dynamic";

const STATUS_TABS = [
  { value: "draft", label: "草稿" },
  { value: "published", label: "已发布" },
  { value: "archived", label: "已归档" },
  { value: "all", label: "全部" },
] as const;

function parseStatus(raw: string | string[] | undefined): string {
  const value = typeof raw === "string" ? raw : "draft";
  return STATUS_TABS.some((tab) => tab.value === value) ? value : "draft";
}

export default async function AdminClustersPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const raw = await searchParams;
  const cookieStore = await cookies();
  const cookieHeader = buildCookieHeader(cookieStore.getAll());
  const current = await fetchCurrentUser(cookieHeader);

  if (current.kind === "unauthorized") {
    redirect("/login?next=/admin/clusters");
  }
  if (current.kind === "error") {
    return (
      <main
        data-testid="admin-clusters-unavailable"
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

  const status = parseStatus(raw.status);
  const keyword = typeof raw.q === "string" ? raw.q.slice(0, 100) : "";
  const pageRaw = typeof raw.page === "string" ? Number(raw.page) : 1;
  const page = Number.isInteger(pageRaw) && pageRaw >= 1 ? pageRaw : 1;
  const fetched = await fetchAdminClusters(cookieHeader, {
    status,
    q: keyword,
    page,
  });

  function hrefFor(nextStatus: string, nextPage = 1): string {
    const params = new URLSearchParams({ status: nextStatus, page: String(nextPage) });
    if (keyword) {
      params.set("q", keyword);
    }
    return `/admin/clusters?${params.toString()}`;
  }

  return (
    <main
      data-testid="admin-clusters-page"
      className="mx-auto flex min-h-screen w-full max-w-5xl flex-col px-4 py-10"
    >
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-slate-900">簇审核发布</h1>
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

      <div className="mt-5 flex flex-wrap items-center gap-2">
        {STATUS_TABS.map((tab) => (
          <Link
            key={tab.value}
            href={hrefFor(tab.value)}
            data-testid={`admin-cluster-tab-${tab.value}`}
            className={
              status === tab.value
                ? "rounded-full bg-slate-900 px-3 py-1 text-xs font-medium text-white"
                : "rounded-full border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
            }
          >
            {tab.label}
          </Link>
        ))}
      </div>

      <form method="get" action="/admin/clusters" className="mt-4 flex flex-wrap items-center gap-2">
        <input type="hidden" name="status" value={status} />
        <input
          name="q"
          defaultValue={keyword}
          placeholder="按簇编号或标题搜索"
          aria-label="搜索簇编号或标题"
          className="w-64 rounded-lg border border-slate-300 px-3 py-2 text-sm"
        />
        <button
          type="submit"
          className="inline-flex min-h-9 items-center rounded-lg bg-slate-900 px-3 text-sm font-medium text-white"
        >
          搜索
        </button>
      </form>

      <section className="mt-5 flex-1">
        {fetched.kind === "error" ? (
          <p
            data-testid="admin-clusters-error"
            className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
          >
            簇列表暂时加载失败，请稍后重试。
          </p>
        ) : fetched.data.items.length === 0 ? (
          <p
            data-testid="admin-clusters-empty"
            className="rounded-2xl border border-dashed border-slate-300 bg-white px-4 py-10 text-center text-sm text-slate-600"
          >
            没有符合条件的簇
          </p>
        ) : (
          <ul data-testid="admin-cluster-list" className="space-y-3">
            {fetched.data.items.map((item) => (
              <li
                key={item.id}
                data-testid="admin-cluster-row"
                className="rounded-2xl border border-slate-200 bg-white p-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-xs text-slate-500">簇 #{item.id}</p>
                    <Link
                      href={`/admin/clusters/${item.id}`}
                      data-testid="admin-cluster-link"
                      className="mt-1 block break-words text-base font-semibold text-slate-900 underline decoration-slate-300 underline-offset-2 hover:text-slate-700"
                    >
                      {item.title}
                    </Link>
                    <p className="mt-1 text-xs text-slate-600">
                      状态 {item.status} · 工作版本 v{item.version}
                      {item.published_version !== null
                        ? ` · 最新发布 v${item.published_version}`
                        : ""}
                      {" · "}证据 {item.evidence_count} 条 / 产品 {item.product_count} 款
                    </p>
                    {item.status === "archived" ? (
                      <p className="mt-1 text-xs text-slate-500">已归档（不可发布）</p>
                    ) : item.gate_blockers.length > 0 ? (
                      <p className="mt-1 text-xs text-amber-800">
                        门禁缺口：{item.gate_blockers.join("；")}
                      </p>
                    ) : (
                      <p className="mt-1 text-xs text-emerald-800">门禁满足</p>
                    )}
                  </div>
                  <Link
                    href={`/admin/clusters/${item.id}`}
                    className="text-sm font-medium text-slate-900 underline"
                  >
                    审核 / 操作
                  </Link>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      {fetched.kind === "ok" && fetched.data.total_pages > 1 ? (
        <nav className="mt-5 flex flex-wrap items-center gap-3 text-sm">
          {page > 1 ? (
            <Link href={hrefFor(status, page - 1)} className="underline">
              ← 上一页
            </Link>
          ) : null}
          <span>
            第 {page} / {fetched.data.total_pages} 页（共 {fetched.data.total} 条）
          </span>
          {page < fetched.data.total_pages ? (
            <Link href={hrefFor(status, page + 1)} className="underline">
              下一页 →
            </Link>
          ) : null}
        </nav>
      ) : null}
    </main>
  );
}
