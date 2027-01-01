import { Card } from "@/components/ui/card";
import type { ClusterListItem, Trend } from "@/lib/types";

const TREND_META: Record<
  Exclude<Trend, null>,
  { symbol: string; label: string; tone: string }
> = {
  up: { symbol: "↑", label: "上升", tone: "text-emerald-700" },
  down: { symbol: "↓", label: "下降", tone: "text-rose-700" },
  flat: { symbol: "→", label: "持平", tone: "text-slate-600" },
};

function formatGap(score: number | null): string {
  return score === null ? "—" : score.toFixed(1);
}

function formatCoverage(cluster: ClusterListItem): string | null {
  if (!cluster.coverage_start || !cluster.coverage_end) {
    return null;
  }
  return `${cluster.coverage_start} 至 ${cluster.coverage_end}`;
}

/** 需求簇卡片：只展示结构化字段与 ≤60 字的一句话，不展示任何评论正文。 */
export function ClusterCard({
  rank,
  cluster,
}: {
  rank: number;
  cluster: ClusterListItem;
}) {
  const oneLiner = cluster.one_liner?.trim();
  const showOneLiner = Boolean(oneLiner && oneLiner !== cluster.title);
  const trend = cluster.trend ? TREND_META[cluster.trend] : null;
  const coverage = formatCoverage(cluster);

  return (
    <a
      href={`/cluster/${cluster.id}`}
      data-testid="cluster-card-link"
      className="group block h-full rounded-2xl focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-300 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-950"
    >
      <Card
        className="relative flex h-full cursor-pointer flex-col overflow-hidden border border-cyan-400/30 bg-slate-950/70 ring-1 ring-cyan-400/20 transition duration-300 hover:-translate-y-1 hover:border-cyan-300/60 hover:ring-cyan-300/40 hover:shadow-[0_0_48px_rgba(34,211,238,0.22)]"
        data-testid="cluster-card"
      >
        <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-cyan-300/70 to-transparent opacity-60 transition group-hover:opacity-100" />
        <div className="pointer-events-none absolute -right-10 -top-16 h-40 w-40 rounded-full bg-cyan-400/10 blur-2xl transition group-hover:bg-cyan-400/20" />

        <div className="relative flex items-center justify-between gap-3">
          <span className="font-mono text-xs font-semibold tracking-[0.18em] text-cyan-300/80">
            #{String(rank).padStart(2, "0")}
          </span>
          <span className="rounded-full border border-cyan-400/15 bg-cyan-400/10 px-2.5 py-1 text-[0.7rem] uppercase tracking-wider text-cyan-200">
            {cluster.category_name ?? "未分类"}
          </span>
        </div>

        <h2 className="relative mt-4 text-lg font-semibold leading-snug text-slate-900 transition group-hover:text-cyan-100">
          {cluster.title}
        </h2>
        {showOneLiner ? (
          <p className="relative mt-2 line-clamp-3 text-sm leading-relaxed text-slate-600">
            {oneLiner}
          </p>
        ) : null}

        {cluster.theme_name ? (
          <div className="relative mt-3 flex flex-wrap gap-1.5">
            <span className="rounded-md border border-sky-400/20 bg-sky-50 px-2 py-0.5 text-xs text-sky-800">
              {cluster.theme_name}
            </span>
          </div>
        ) : null}

        <div className="relative mt-auto flex items-end justify-between gap-3 border-t border-slate-100 pt-4">
          <div>
            <p className="cyber-eyebrow !text-[0.55rem]">GAP SCORE</p>
            <p className="mt-1 font-mono text-2xl font-black leading-none tracking-tighter text-slate-900">
              {formatGap(cluster.gap_score)}
            </p>
          </div>
          <div className="text-right text-xs text-slate-500">
            <p>
              证据 <span className="font-mono text-slate-900">{cluster.evidence_count}</span> 条
            </p>
            <p className="mt-1">
              产品 <span className="font-mono text-slate-900">{cluster.product_count}</span> 款
            </p>
          </div>
        </div>

        <div className="relative mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
          <span>
            趋势{" "}
            <span className={`font-medium ${trend?.tone ?? "text-slate-500"}`}>
              {trend ? (
                <span aria-label={`趋势：${trend.label}`}>
                  {trend.symbol} {trend.label}
                </span>
              ) : (
                <span aria-label="趋势：暂无">—</span>
              )}
            </span>
          </span>
          <span>
            证据强度{" "}
            <span className="font-medium text-slate-900">
              {cluster.signal_level ? `${cluster.signal_level} 级` : "—"}
            </span>
          </span>
        </div>

        {coverage ? (
          <p className="relative mt-2 font-mono text-[0.68rem] leading-relaxed text-slate-500">
            COVERAGE {coverage}
          </p>
        ) : null}

        <p className="relative mt-3 text-xs font-medium text-sky-700 transition group-hover:text-cyan-200">
          查看需求卡 <span aria-hidden>→</span>
        </p>
      </Card>
    </a>
  );
}
