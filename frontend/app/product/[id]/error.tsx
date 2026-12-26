"use client";

import Link from "next/link";

/** `/product/{id}` 路由段渲染异常时的友好错误边界。 */
export default function ProductError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <main className="mx-auto flex min-h-screen max-w-2xl flex-col justify-center px-4 py-16 sm:px-6">
      <p className="text-sm font-semibold tracking-wide text-slate-500">
        需求雷达 Demand Radar
      </p>
      <h1 className="mt-3 text-2xl font-bold tracking-tight text-slate-900">
        竞品档案暂时无法打开
      </h1>
      <p className="mt-2 text-sm leading-relaxed text-slate-600">
        页面遇到了一点问题，请稍后重试；如果仍无法打开，可以先回到榜单首页。
      </p>
      <div className="mt-6 flex flex-wrap gap-3">
        <button
          type="button"
          onClick={() => reset()}
          className="inline-flex min-h-11 items-center rounded-lg bg-slate-900 px-4 text-sm font-medium text-white transition hover:bg-slate-700"
        >
          重试
        </button>
        <Link
          href="/"
          className="inline-flex min-h-11 items-center rounded-lg border border-slate-300 bg-white px-4 text-sm font-medium text-slate-700 transition hover:border-slate-500"
        >
          返回榜单首页
        </Link>
      </div>
    </main>
  );
}