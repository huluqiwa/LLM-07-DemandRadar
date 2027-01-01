import Link from "next/link";
import type { ReactNode } from "react";

import { FooterUpdateLog } from "@/components/FooterUpdateLog";
import { SearchForm } from "@/components/SearchForm";
import { SitePortals } from "@/components/SitePortals";
import { WatchCta } from "@/components/WatchCta";
import type { DemandProbeItem, DemandProbeListResponse, UpdateLogItem } from "@/lib/types";

const SOURCE_NOTE = "数据来源：App Store 公开评论与百度 / 360 / 搜狗 / B 站公开搜索联想";

function PageHeader({ updatedAt }: { updatedAt: string | null }) {
  return (
    <header className="relative overflow-hidden border-b border-slate-200 bg-white">
      <div className="pointer-events-none absolute -right-24 -top-40 h-96 w-96 rounded-full bg-cyan-400/15 blur-3xl" />
      <div className="pointer-events-none absolute -left-24 top-24 h-72 w-72 rounded-full bg-violet-500/15 blur-3xl" />
      <div className="relative mx-auto max-w-6xl px-4 py-5 sm:px-6 sm:py-6 lg:px-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <p className="cyber-eyebrow flex items-center gap-2">
              <span className="cyber-live-dot" aria-hidden />
              DEMAND RADAR // DEMAND PROBE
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
              data-testid="demand-updated-at"
              className="inline-flex items-center rounded-full bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-800 ring-1 ring-emerald-200"
            >
              {updatedAt ? `数据更新于 ${updatedAt}` : "数据更新时间待定"}
            </span>
            <span data-auth-nav-slot />
          </div>
        </div>
        <div className="mt-4 max-w-2xl">
          <SearchForm />
        </div>
      </div>
    </header>
  );
}

function PageFooter({ updateLog }: { updateLog?: UpdateLogItem | null }) {
  return (
    <footer className="mt-12 border-t border-slate-200 bg-white">
      <div className="mx-auto flex max-w-6xl flex-col gap-1 px-4 py-6 text-xs text-slate-500 sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-8">
        <span>{SOURCE_NOTE}</span>
        <div className="flex flex-wrap items-center gap-3">
          {updateLog?.data_cutoff ? <span>数据截止 {updateLog.data_cutoff}</span> : null}
          <FooterUpdateLog log={updateLog} />
          <span data-feedback-slot />
        </div>
      </div>
    </footer>
  );
}

/** 页面外壳：品牌栏、搜索框、页脚；数据为空/降级时也保持完整站点结构。 */
export function DemandPageShell({
  updatedAt,
  updateLog = null,
  children,
}: {
  updatedAt: string | null;
  updateLog?: UpdateLogItem | null;
  children: ReactNode;
}) {
  return (
    <div className="flex min-h-screen flex-col">
      <PageHeader updatedAt={updatedAt} />
      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6 sm:py-8 lg:px-8">
        {children}
      </main>
      <PageFooter updateLog={updateLog} />
      <SitePortals />
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-cyan-400/15 bg-slate-950/60 px-3 py-2">
      <p className="font-mono text-[0.55rem] tracking-[0.18em] text-cyan-300/80">{label}</p>
      <p className="mt-1 text-lg font-black leading-none text-slate-900">{value}</p>
    </div>
  );
}

export function DemandProbeCard({ rank, item }: { rank: number; item: DemandProbeItem }) {
  const searchHref = `/search?q=${encodeURIComponent(item.term)}`;
  return (
    <article
      data-testid="demand-probe-item"
      className="group relative flex h-full flex-col overflow-hidden rounded-2xl border border-cyan-400/30 bg-slate-950/70 p-5 ring-1 ring-cyan-400/20 transition duration-300 hover:-translate-y-0.5 hover:border-cyan-300/60 hover:shadow-[0_0_40px_rgba(34,211,238,0.18)]"
    >
      <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-cyan-300/70 to-transparent" />
      <div className="flex items-center justify-between gap-3">
        <span className="font-mono text-xs font-semibold tracking-[0.18em] text-cyan-300/80">
          #{String(rank).padStart(2, "0")}
        </span>
        <span className="rounded-full border border-cyan-400/15 bg-cyan-400/10 px-2.5 py-1 font-mono text-[0.62rem] tracking-[0.12em] text-cyan-200">
          窗口内出现 {item.days_seen} 天
        </span>
      </div>

      <h2
        data-testid="demand-probe-term"
        className="mt-4 text-lg font-semibold leading-snug text-slate-900 transition group-hover:text-cyan-100"
      >
        {item.term}
      </h2>

      <div className="mt-3 flex flex-wrap gap-1.5">
        {item.sources.map((source) => (
          <span
            key={source.source}
            data-testid="demand-probe-source"
            className="rounded-md border border-sky-400/20 bg-sky-50 px-2 py-0.5 font-mono text-[0.68rem] text-sky-800"
          >
            {source.label} #{source.best_rank}
          </span>
        ))}
      </div>

      <p
        data-testid="demand-probe-related"
        className={
          item.related_evidence_count > 0
            ? "mt-2 text-xs font-medium text-emerald-300"
            : "mt-2 text-xs text-slate-500"
        }
      >
        {item.related_evidence_count > 0
          ? `已有竞品抱怨 ${item.related_evidence_count} 条`
          : "暂无竞品证据"}
      </p>

      <dl className="mt-3 grid grid-cols-2 gap-2 text-xs text-slate-500">
        <div>
          <dt className="font-mono text-[0.55rem] tracking-[0.12em] text-slate-500">COVERAGE</dt>
          <dd className="mt-0.5 text-slate-700">{item.source_count} 个来源</dd>
        </div>
        <div>
          <dt className="font-mono text-[0.55rem] tracking-[0.12em] text-slate-500">BEST RANK</dt>
          <dd className="mt-0.5 text-slate-700">#{item.best_rank}</dd>
        </div>
        <div>
          <dt className="font-mono text-[0.55rem] tracking-[0.12em] text-slate-500">FIRST SEEN</dt>
          <dd className="mt-0.5 font-mono text-slate-700">{item.first_seen ?? "—"}</dd>
        </div>
        <div>
          <dt className="font-mono text-[0.55rem] tracking-[0.12em] text-slate-500">LAST SEEN</dt>
          <dd className="mt-0.5 font-mono text-slate-700">{item.last_seen ?? "—"}</dd>
        </div>
      </dl>

      <div className="mt-auto flex items-center justify-between gap-3 border-t border-slate-100 pt-4">
        <Link
          href={searchHref}
          data-testid="demand-probe-search-link"
          className="inline-flex min-h-10 items-center rounded-lg border border-cyan-400/40 bg-cyan-400/10 px-3 text-sm font-medium text-cyan-100 transition hover:border-cyan-300 hover:bg-cyan-400/20"
        >
          在现有证据里搜 <span aria-hidden>→</span>
        </Link>
        <span className="font-mono text-[0.6rem] text-slate-500">INTENT SIGNAL</span>
      </div>
    </article>
  );
}

function DemandEmptyState() {
  return (
    <section
      data-testid="demand-empty"
      className="rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-12 text-center"
    >
      <p className="cyber-eyebrow">DEMAND PROBE // WAITING FOR NEXT CYCLE</p>
      <h1 className="mt-3 text-xl font-bold tracking-tight text-slate-900">还没有采集到需求探针</h1>
      <p className="mx-auto mt-3 max-w-xl text-sm leading-relaxed text-slate-600">
        每日定时采集任务会用「有没有一个 App / 小程序 / 网站可以」三个模板，向百度、360、搜狗与 B
        站公开联想接口取词。采集完成后，这里会按来源覆盖与排名展示 Top 20。
      </p>
      <div className="mx-auto mt-6 max-w-xl">
        <SearchForm />
      </div>
      <Link
        href="/"
        className="mt-6 inline-flex min-h-11 items-center rounded-lg bg-slate-900 px-4 text-sm font-medium text-white transition hover:bg-slate-700"
      >
        先看现有需求榜
      </Link>
    </section>
  );
}

export function DemandDegradedState() {
  return (
    <section
      data-testid="demand-degraded"
      className="rounded-2xl border border-amber-200 bg-amber-50 px-6 py-10 text-center"
    >
      <h1 className="text-lg font-semibold text-amber-950">需求探针数据暂时不可用</h1>
      <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-amber-900">
        公开联想采集或数据读取暂时失败，页面不会编造数字。你仍然可以使用上方搜索框，或先回到需求榜。
      </p>
      <Link
        href="/"
        className="mt-6 inline-flex min-h-11 items-center rounded-lg bg-slate-900 px-4 text-sm font-medium text-white transition hover:bg-slate-700"
      >
        返回榜单首页
      </Link>
    </section>
  );
}

/** 需求探针页：Top 20 搜索意图信号、来源覆盖/排名/出现天数与证据互链。 */
export function DemandPageView({ data }: { data: DemandProbeListResponse }) {
  const sources = new Set<string>();
  for (const item of data.items) {
    for (const source of item.sources) {
      sources.add(source.source);
    }
  }

  return (
    <div className="space-y-5">
      <section className="rounded-2xl border border-cyan-400/25 bg-slate-950/70 p-5 ring-1 ring-cyan-400/15 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="max-w-2xl">
            <p className="cyber-eyebrow">SEARCH INTENT // DEMAND PROBE</p>
            <h1 className="cyber-display mt-2 text-3xl font-black tracking-[-0.03em] sm:text-4xl">
              需求探针 Top 20
            </h1>
            <p
              data-testid="demand-probe-disclaimer"
              className="mt-3 rounded-lg border border-amber-400/25 bg-amber-400/10 px-3 py-2 text-sm leading-relaxed text-amber-100"
            >
              这是搜索意图覆盖，不是搜索量或市场规模：它说明有人这样搜，不证明需求大小。数字全部由 SQL/规则计算。
            </p>
          </div>
          <div className="grid w-full grid-cols-3 gap-2 sm:w-auto sm:min-w-72">
            <Stat label="PROBES" value={String(data.total)} />
            <Stat label="SOURCES" value={String(sources.size)} />
            <Stat label="WINDOW" value={`${data.window_days}D`} />
          </div>
        </div>
      </section>

      {data.items.length === 0 ? (
        <DemandEmptyState />
      ) : (
        <section aria-labelledby="demand-list-heading">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <div>
              <p className="cyber-eyebrow">SIGNAL BOARD // UNMET DEMAND</p>
              <h2
                id="demand-list-heading"
                className="mt-1 text-2xl font-black tracking-tight text-slate-900"
              >
                未满足需求信号
              </h2>
              <p className="mt-1 text-sm text-slate-600">
                按来源覆盖数 → 最好排名 → 出现天数排序；同一句跨来源合并。四源联想差异较大，
                覆盖数为 1 时只代表单源命中，不冒充多源共识。
              </p>
            </div>
            <span className="font-mono text-[0.62rem] tracking-[0.14em] text-slate-500">
              UPDATED {data.data_updated_at ?? "UNKNOWN"}
            </span>
          </div>
          <div className="mt-5 grid grid-cols-1 gap-4 md:grid-cols-2">
            {data.items.map((item, index) => (
              <DemandProbeCard key={item.id} rank={index + 1} item={item} />
            ))}
          </div>
        </section>
      )}
      {data.items.length > 0 ? (
        <section className="rounded-2xl border border-cyan-400/20 bg-slate-950/60 p-4 sm:p-5">
          <p className="text-sm font-semibold text-slate-900">想持续关注这些需求？</p>
          <p className="mt-1 text-xs text-slate-500">
            登录后点一次关注，内容会写入运营候选池；不会自动订阅推送。
          </p>
          <div className="mt-3">
            <WatchCta query="需求探针" />
          </div>
        </section>
      ) : null}
    </div>
  );
}
