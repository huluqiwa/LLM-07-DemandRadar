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
      className="block h-full rounded-2xl focus:outline-none focus-visible:ring-2 focus-visible:ring-slate-900 focus-visible:ring-offset-2"
    >
      <Card
        className="flex h-full cursor-pointer flex-col transition hover:shadow-md hover:ring-slate-300"
        data-testid="cluster-card"
      >
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs font-semibold tracking-wide text-slate-400">
          #{String(rank).padStart(2, "0")}
        </span>
        <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs text-slate-600">
          {cluster.category_name ?? "未分类"}
        </span>
      </div>

      <h2 className="mt-3 text-lg font-semibold leading-snug text-slate-900">{cluster.title}</h2>
      {showOneLiner ? (
        <p className="mt-2 line-clamp-3 text-sm leading-relaxed text-slate-600">{oneLiner}</p>
      ) : null}

      {cluster.theme_name ? (
        <div className="mt-3 flex flex-wrap gap-1.5">
          <span className="rounded-md bg-sky-50 px-2 py-0.5 text-xs text-sky-800">
            {cluster.theme_name}
          </span>
        </div>
      ) : null}

      <dl className="mt-auto grid grid-cols-2 gap-x-4 gap-y-3 border-t border-slate-100 pt-4 text-sm">
        <div>
          <dt className="text-xs text-slate-500">缺口分</dt>
          <dd className="mt-0.5 font-semibold tabular-nums text-slate-900">
            {formatGap(cluster.gap_score)}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-slate-500">趋势</dt>
          <dd className={`mt-0.5 font-medium ${trend?.tone ?? "text-slate-500"}`}>
            {trend ? (
              <span aria-label={`趋势：${trend.label}`}>
                {trend.symbol} {trend.label}
              </span>
            ) : (
              <span aria-label="趋势：暂无">—</span>
            )}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-slate-500">证据强度</dt>
          <dd className="mt-0.5 font-medium text-slate-900">
            {cluster.signal_level ? `${cluster.signal_level} 级` : "—"}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-slate-500">样本</dt>
          <dd className="mt-0.5 text-slate-900">
            {cluster.evidence_count} 条 · {cluster.product_count} 款
          </dd>
        </div>
      </dl>

      {coverage ? (
        <p className="mt-3 text-xs leading-relaxed text-slate-500">评论覆盖 {coverage}</p>
      ) : null}

      <p className="mt-4 text-xs font-medium text-sky-700">查看需求卡 →</p>
      </Card>
    </a>
  );
}