import Link from "next/link";
import type { UpdateLogItem } from "@/lib/types";
import type { ReactNode } from "react";

import { FooterUpdateLog } from "@/components/FooterUpdateLog";
import { SearchForm } from "@/components/SearchForm";
import { SitePortals } from "@/components/SitePortals";

const SOURCE_NOTE = "数据来源：App Store 公开评论与搜索联想词";

function PageHeader({ cutoff, query }: { cutoff: string | null; query: string }) {
  return (
    <header className="border-b border-slate-200 bg-white">
      <div className="mx-auto max-w-6xl px-4 py-5 sm:px-6 sm:py-6 lg:px-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <p className="cyber-eyebrow flex items-center gap-2">
              <span className="cyber-live-dot" aria-hidden />
              DEMAND RADAR // SEARCH
            </p>
            <Link
              href="/"
              className="mt-1 block text-sm font-semibold tracking-wide text-slate-500 transition hover:text-cyan-200"
            >
              需求雷达 Demand Radar
            </Link>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <span
              data-testid="data-cutoff"
              className="inline-flex items-center rounded-full bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-800 ring-1 ring-emerald-200"
            >
              {cutoff ? `数据截止 ${cutoff}` : "数据截止时间待更新"}
            </span>
            <span data-auth-nav-slot />
          </div>
        </div>
        <div className="mt-4 max-w-2xl">
          <SearchForm defaultValue={query} />
        </div>
      </div>
    </header>
  );
}

function PageFooter({
  cutoff,
  updateLog,
}: {
  cutoff: string | null;
  updateLog?: UpdateLogItem | null;
}) {
  const displayCutoff = updateLog?.data_cutoff ?? cutoff;
  return (
    <footer className="mt-12 border-t border-slate-200 bg-white">
      <div className="mx-auto flex max-w-6xl flex-col gap-1 px-4 py-6 text-xs text-slate-500 sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-8">
        <span>{SOURCE_NOTE}</span>
        <div className="flex flex-wrap items-center gap-3">
          {displayCutoff ? <span>数据截止 {displayCutoff}</span> : null}
          <FooterUpdateLog log={updateLog} />
          <span data-feedback-slot />
        </div>
      </div>
    </footer>
  );
}

/** 搜索页统一外壳：品牌栏、数据截止徽标、回填当前查询的搜索框与页脚。 */
export function SearchPageShell({
  query,
  cutoff,
  updateLog = null,
  children,
}: {
  query: string;
  cutoff: string | null;
  updateLog?: UpdateLogItem | null;
  children: ReactNode;
}) {
  return (
    <div className="flex min-h-screen flex-col">
      <PageHeader cutoff={cutoff} query={query} />
      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6 sm:py-8 lg:px-8">
        {children}
      </main>
      <PageFooter cutoff={cutoff} updateLog={updateLog} />
      <SitePortals />
    </div>
  );
}

/** 空查询态：不调接口，给出输入提示与返回榜单入口，不出现空白页。 */
export function SearchEmptyState() {
  return (
    <section
      data-testid="search-empty"
      className="rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-12 text-center"
    >
      <h1 className="text-xl font-bold tracking-tight text-slate-900">搜一个你正在判断的痛点</h1>
      <p className="mx-auto mt-3 max-w-xl text-sm leading-relaxed text-slate-600">
        可以输入一款竞品名称直接查看档案，也可以输入品类，或一句你想验证的抱怨。
      </p>
      <div className="mt-6 flex flex-wrap justify-center gap-3">
        <Link
          href="/"
          className="inline-flex min-h-11 items-center rounded-lg bg-slate-900 px-4 text-sm font-medium text-white transition hover:bg-slate-700"
        >
          先看需求榜
        </Link>
        <Link
          href="/demand"
          data-testid="search-demand-link"
          className="inline-flex min-h-11 items-center rounded-lg border border-cyan-400/40 bg-cyan-400/10 px-4 text-sm font-medium text-cyan-100 transition hover:border-cyan-300 hover:bg-cyan-400/20"
        >
          看看需求探针
        </Link>
      </div>
    </section>
  );
}

/** 超长查询态：超过 100 字符不调接口，提示缩短后重试。 */
export function SearchTooLongState() {
  return (
    <section
      data-testid="search-too-long"
      className="rounded-2xl border border-amber-200 bg-amber-50 px-6 py-10 text-center"
    >
      <h1 className="text-lg font-semibold text-amber-950">搜索词过长</h1>
      <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-amber-900">
        搜索词最多 100 个字符，请缩短后再试。
      </p>
    </section>
  );
}

/** 搜索接口异常时的友好降级态，不暴露裸报错。 */
export function SearchDegradedState() {
  return (
    <section
      data-testid="search-degraded"
      className="rounded-2xl border border-amber-200 bg-amber-50 px-6 py-10 text-center"
    >
      <h1 className="text-lg font-semibold text-amber-950">搜索暂时不可用</h1>
      <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-amber-900">
        搜索暂时不可用，请稍后重试；你仍然可以使用上方搜索框或先回到榜单首页。
      </p>
      <div className="mt-6 flex flex-wrap justify-center gap-3">
        <Link
          href="/"
          className="inline-flex min-h-11 items-center rounded-lg bg-slate-900 px-4 text-sm font-medium text-white transition hover:bg-slate-700"
        >
          返回榜单首页
        </Link>
        <Link
          href="/demand"
          className="inline-flex min-h-11 items-center rounded-lg border border-cyan-400/40 bg-cyan-400/10 px-4 text-sm font-medium text-cyan-100 transition hover:border-cyan-300 hover:bg-cyan-400/20"
        >
          看看需求探针
        </Link>
      </div>
    </section>
  );
}