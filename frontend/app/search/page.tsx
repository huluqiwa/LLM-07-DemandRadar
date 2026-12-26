import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "搜索 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

function normalizeKeyword(value: string | string[] | undefined): string {
  const raw = Array.isArray(value) ? value[0] : value;
  return (raw ?? "").trim().slice(0, 100);
}

/** 搜索占位页：完整搜索三分支在 DR-034 实现，这里避免提交后 404。 */
export default async function SearchPlaceholderPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = await searchParams;
  const keyword = normalizeKeyword(params.q);

  return (
    <main className="mx-auto flex min-h-screen max-w-2xl flex-col justify-center px-4 py-16 sm:px-6">
      <p className="text-sm font-semibold tracking-wide text-slate-500">需求雷达 Demand Radar</p>
      <h1 className="mt-3 text-2xl font-bold tracking-tight text-slate-900">
        搜索功能正在建设中
      </h1>
      {keyword ? (
        <p className="mt-3 text-sm text-slate-600">
          你搜索的关键词：<span className="font-medium text-slate-900">{keyword}</span>
        </p>
      ) : null}
      <p className="mt-2 text-sm leading-relaxed text-slate-600">
        搜索三分支（查竞品、验证假设、宽泛探索）将在后续版本开放，可以先回到榜单查看已发布的需求簇。
      </p>
      <div className="mt-6">
        <Link
          href="/"
          className="inline-flex min-h-11 items-center rounded-lg bg-slate-900 px-4 text-sm font-medium text-white transition hover:bg-slate-700"
        >
          返回榜单首页
        </Link>
      </div>
    </main>
  );
}