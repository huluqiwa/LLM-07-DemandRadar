import { ClusterCard } from "@/components/ClusterCard";
import { FooterUpdateLog } from "@/components/FooterUpdateLog";
import { SearchForm } from "@/components/SearchForm";
import type {
  ClusterListResponse,
  DemandProbeListResponse,
  UpdateLogItem,
} from "@/lib/types";

const SOURCE_NOTE = "数据来源：App Store 公开评论与百度 / 360 / 搜狗 / B 站公开搜索联想";

function CutoffBadge({ cutoff }: { cutoff: string | null }) {
  return (
    <span
      data-testid="data-cutoff"
      className="inline-flex items-center rounded-full bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-800 ring-1 ring-emerald-200"
    >
      {cutoff ? `数据截止 ${cutoff}` : "数据截止时间待更新"}
    </span>
  );
}

function SiteHeader({ cutoff, total }: { cutoff: string | null; total: number }) {
  return (
    <header className="relative overflow-hidden border-b border-slate-200 bg-white">
      <div className="pointer-events-none absolute -right-24 -top-40 h-96 w-96 rounded-full bg-cyan-400/15 blur-3xl" />
      <div className="pointer-events-none absolute -left-24 top-24 h-72 w-72 rounded-full bg-violet-500/15 blur-3xl" />
      <div className="cyber-radar pointer-events-none absolute -right-20 top-8 hidden lg:block" aria-hidden>
        <span className="cyber-radar-sweep" />
      </div>
      <div className="relative mx-auto max-w-6xl px-4 py-5 sm:px-6 sm:py-7 lg:px-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <span className="cyber-live-dot" aria-hidden />
            <p className="cyber-eyebrow">DEMAND RADAR // LIVE INTELLIGENCE</p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <CutoffBadge cutoff={cutoff} />
            <span data-auth-nav-slot />
          </div>
        </div>
        <h1 className="cyber-display mt-4 max-w-4xl text-3xl font-black leading-[1.06] tracking-[-0.04em] sm:text-5xl">
          把用户的真实抱怨，
          <br className="hidden sm:block" />
          变成可溯源的需求判断。
        </h1>
        <p className="mt-3 max-w-2xl text-sm leading-relaxed text-slate-600">
          每天从应用商店公开评论里采集真实反馈，按主题归簇，让产品经理在 3 分钟内判断一个痛点值不值得做。
        </p>
        <div className="mt-5 max-w-2xl">
          <SearchForm />
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-1 font-mono text-[0.65rem] tracking-[0.12em] text-slate-500">
          <span>
            <span className="text-cyan-300">PUBLISHED</span>{" "}
            <b className="text-base font-semibold text-slate-900">{total}</b>
          </span>
          <span className="text-slate-400">/</span>
          <span>
            <span className="text-cyan-300">SIGNAL</span> LIVE
          </span>
          <span className="text-slate-400">/</span>
          <span>
            <span className="text-cyan-300">LATENCY</span> ≤3 MIN
          </span>
          <span className="text-slate-400">/</span>
          <a
            href="/demand"
            data-testid="home-demand-link"
            className="text-cyan-300 transition hover:text-cyan-100"
          >
            需求探针 DEMAND PROBE →
          </a>
        </div>
        <div className="mt-5 hidden flex-wrap gap-x-6 gap-y-2 border-t border-slate-200 pt-3 font-mono text-[0.6rem] tracking-[0.16em] text-slate-500 2xl:flex">
          <span>SOURCE / APP STORE REVIEWS</span>
          <span>SOURCE / BAIDU SUGGEST</span>
          <span>CYCLE / DAILY 03:00</span>
          <span className="text-cyan-300">STATUS / ONLINE</span>
        </div>
      </div>
    </header>
  );
}

function SiteFooter({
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

function EmptyState({ data }: { data: ClusterListResponse }) {
  return (
    <section
      data-testid="empty-state"
      className="rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-14 text-center"
    >
      <h2 className="text-lg font-semibold text-slate-900">还没有已发布的需求簇</h2>
      <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-slate-600">
        榜单正在整理中。可以先用搜索框找找你想看的痛点或产品。
      </p>
      <div className="mx-auto mt-6 max-w-xl">
        <SearchForm />
      </div>
      <p className="mt-6 text-xs text-slate-500">
        {data.data_cutoff ? `数据截止 ${data.data_cutoff}` : "数据截止时间待更新"}
      </p>
    </section>
  );
}

function DegradedState() {
  return (
    <section
      data-testid="degraded-state"
      className="rounded-2xl border border-amber-200 bg-amber-50 px-6 py-10 text-center"
    >
      <h2 className="text-lg font-semibold text-amber-950">数据更新延迟</h2>
      <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-amber-900">
        暂时无法加载榜单，请稍后重试；你仍然可以使用搜索框。
      </p>
      <div className="mx-auto mt-6 max-w-xl">
        <SearchForm />
      </div>
    </section>
  );
}

function DemandProbePreview({ data }: { data: DemandProbeListResponse | null }) {
  if (!data || data.items.length === 0) {
    return null;
  }
  return (
    <section
      aria-labelledby="demand-preview-heading"
      data-testid="home-demand-preview"
      className="mt-6 rounded-2xl border border-cyan-400/25 bg-slate-950/70 p-4 ring-1 ring-cyan-400/15 sm:p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="cyber-eyebrow">DEMAND PROBE // SEARCH INTENT</p>
          <h2
            id="demand-preview-heading"
            className="mt-1 text-xl font-black tracking-tight text-slate-900"
          >
            用户正在搜、但还没被满足的需求
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            搜索意图信号，不是搜索量；来自百度 / 360 / 搜狗 / B 站公开联想。
          </p>
        </div>
        <a
          href="/demand"
          className="inline-flex min-h-10 items-center rounded-lg border border-cyan-400/40 bg-cyan-400/10 px-3 text-sm font-medium text-cyan-100 transition hover:border-cyan-300 hover:bg-cyan-400/20"
        >
          查看 Top 20 <span aria-hidden>→</span>
        </a>
      </div>
      <ol className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-3">
        {data.items.slice(0, 3).map((item, index) => (
          <li key={item.id}>
            <a
              href={`/search?q=${encodeURIComponent(item.term)}`}
              className="block h-full rounded-xl border border-slate-200 bg-slate-50 p-4 transition hover:border-cyan-400/50 hover:bg-cyan-400/5"
            >
              <p className="font-mono text-[0.6rem] tracking-[0.16em] text-cyan-300/80">
                #{String(index + 1).padStart(2, "0")} · {item.source_count} 个来源 · 近 {data.window_days} 天出现 {item.days_seen} 天
              </p>
              <p
                data-testid="demand-probe-term"
                className="mt-2 line-clamp-2 text-base font-semibold leading-snug text-slate-900"
              >
                {item.term}
              </p>
              <p className="mt-2 text-xs text-slate-500">
                {item.sources.map((source) => `${source.label} #${source.best_rank}`).join(" / ")}
              </p>
            </a>
          </li>
        ))}
      </ol>
    </section>
  );
}

/** 首页纯展示视图（同步、无数据请求），供首页 HTML 缓存渲染复用。 */
export function HomePageView({
  data,
  demand = null,
  updateLog = null,
}: {
  data: ClusterListResponse | null;
  demand?: DemandProbeListResponse | null;
  updateLog?: UpdateLogItem | null;
}) {
  const cutoff = data?.data_cutoff ?? null;

  return (
    <div className="flex min-h-screen flex-col">
      <SiteHeader cutoff={cutoff} total={data?.total ?? 0} />

      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-3 sm:px-6 lg:px-8">
        {data === null ? (
          <DegradedState />
        ) : data.items.length === 0 ? (
          <EmptyState data={data} />
        ) : (
          <section aria-labelledby="ranking-heading">
            <div className="flex flex-wrap items-end justify-between gap-2">
              <div>
                <p className="cyber-eyebrow">SIGNAL BOARD // RANKED DEMAND</p>
                <h2 id="ranking-heading" className="mt-1 text-2xl font-black tracking-tight text-slate-900">
                  需求榜 Top {data.size}
                </h2>
                <p className="mt-1 text-sm text-slate-600">
                  {data.total > data.items.length
                    ? `共 ${data.total} 个已发布需求簇，展示前 ${data.items.length} 个`
                    : `共 ${data.total} 个已发布需求簇`}
                </p>
              </div>
            </div>

            <div className="mt-5 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 lg:gap-6">
              {data.items.map((cluster, index) => (
                <ClusterCard key={cluster.id} rank={index + 1} cluster={cluster} />
              ))}
            </div>
          </section>
        )}
        <DemandProbePreview data={demand} />
      </main>

      <SiteFooter cutoff={cutoff} updateLog={updateLog} />
    </div>
  );
}