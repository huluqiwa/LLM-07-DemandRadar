
import { AngleList } from "@/components/AngleList";
import { ClusterEvidenceChain } from "@/components/ClusterEvidenceChain";
import { ReferenceProducts } from "@/components/ReferenceProducts";
import { SearchForm } from "@/components/SearchForm";
import { FooterUpdateLog } from "@/components/FooterUpdateLog";
import type {
  ClusterDetailResponse,
  UpdateLogItem,
  ClusterEvidenceResponse,
  Trend,
} from "@/lib/types";

const SOURCE_NOTE = "数据来源：App Store 公开评论与搜索联想词";

const TREND_META: Record<Exclude<Trend, null>, { symbol: string; label: string }> = {
  up: { symbol: "↑", label: "上升" },
  down: { symbol: "↓", label: "下降" },
  flat: { symbol: "→", label: "持平" },
};

function formatGap(value: number | null): string {
  return value === null ? "—" : value.toFixed(2);
}

function PageHeader({ cutoff }: { cutoff: string | null }) {
  return (
    <header className="border-b border-slate-200 bg-white">
      <div className="mx-auto max-w-6xl px-4 py-5 sm:px-6 sm:py-6 lg:px-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <a
            href="/"
            className="text-sm font-semibold tracking-wide text-slate-500 transition hover:text-slate-900"
          >
            需求雷达 Demand Radar
          </a>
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
          <SearchForm />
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

/** 需求卡页的固定顺序视图（SSR 纯展示，不请求数据）。 */
export function ClusterDetailView({
  dataset,
  evidence,
  activeRating,
  activePage,
  updateLog = null,
}: {
  dataset: ClusterDetailResponse;
  evidence: ClusterEvidenceResponse | null;
  activeRating: number | null;
  activePage: number;
  updateLog?: UpdateLogItem | null;
}) {
  const cluster = dataset.cluster;
  const trendMeta = cluster.trend ? TREND_META[cluster.trend] : null;
  const trendLabel = cluster.trend_label ?? trendMeta?.label ?? null;
  const coverageText =
    cluster.coverage_start && cluster.coverage_end
      ? `${cluster.coverage_start} 至 ${cluster.coverage_end}`
      : "—";

  return (
    <div className="flex min-h-screen flex-col">
      <PageHeader cutoff={dataset.data_cutoff} />

      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6 sm:py-8 lg:px-8">
        <nav aria-label="面包屑" className="text-xs text-slate-500">
          <a href="/" className="hover:text-slate-900">
            榜单首页
          </a>
          <span className="mx-2">/</span>
          <span>需求卡 · {cluster.title}</span>
        </nav>

        <div className="mt-4 space-y-5">
          {/* 1. 顶部四块：定义 / 缺口分 / 趋势箭头 / 信号强度（始终渲染） */}
          <section
            data-testid="cluster-top-blocks"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <div data-testid="definition-block">
              <p className="text-xs font-semibold tracking-wide text-slate-500">
                {cluster.category_name ?? "未分类"} · {cluster.theme_name ?? "未分类主题"} · 需求卡
              </p>
              <h1
                data-testid="cluster-title"
                className="mt-2 break-words text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl"
              >
                {cluster.title}
              </h1>
              {cluster.one_liner ? (
                <p
                  data-testid="cluster-one-liner"
                  className="mt-3 rounded-xl bg-slate-50 px-4 py-3 text-base font-medium leading-relaxed text-slate-800"
                >
                  {cluster.one_liner}
                </p>
              ) : (
                <p
                  data-testid="one-liner-missing"
                  className="mt-3 inline-flex rounded-full bg-amber-50 px-3 py-1 text-xs font-medium text-amber-900 ring-1 ring-amber-200"
                >
                  一句话定义待补充
                </p>
              )}
              <div data-favorite-slot className="mt-3" />
              <a
                data-testid="opportunity-brief-link"
                href={`/opportunity/${cluster.id}`}
                className="mt-3 inline-flex items-center gap-1 rounded-lg bg-slate-900 px-3 py-2 text-sm font-medium text-white transition hover:bg-slate-700"
              >
                生成机会简报
                <span aria-hidden="true">→</span>
              </a>
            </div>

            <dl className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-3">
              <div data-testid="gap-block" className="rounded-xl bg-slate-50 px-4 py-3">
                <dt className="text-xs text-slate-500">缺口分</dt>
                <dd className="mt-1 flex flex-wrap items-baseline gap-2">
                  <span
                    data-testid="gap-value"
                    className="text-2xl font-bold tabular-nums text-slate-900"
                  >
                    {formatGap(cluster.gap_score)}
                  </span>
                  {cluster.gap_grade ? (
                    <span
                      data-testid="gap-grade"
                      className="rounded-full bg-sky-50 px-2 py-0.5 text-xs font-medium text-sky-800 ring-1 ring-sky-200"
                    >
                      档位 {cluster.gap_grade}
                    </span>
                  ) : null}
                </dd>
              </div>

              <div data-testid="trend-block" className="rounded-xl bg-slate-50 px-4 py-3">
                <dt className="text-xs text-slate-500">趋势</dt>
                <dd className="mt-1">
                  {trendMeta ? (
                    <span
                      data-testid="trend-value"
                      aria-label={`趋势：${trendLabel ?? trendMeta.label}`}
                      className={`text-2xl font-bold ${
                        cluster.trend === "up"
                          ? "text-emerald-700"
                          : cluster.trend === "down"
                            ? "text-rose-700"
                            : "text-slate-700"
                      }`}
                    >
                      {trendMeta.symbol} {trendLabel ?? trendMeta.label}
                    </span>
                  ) : (
                    <span data-testid="trend-value" className="text-2xl font-bold text-slate-500">
                      —
                      <span
                        data-testid="trend-insufficient"
                        className="ml-2 align-middle text-xs font-normal text-slate-500"
                      >
                        趋势样本不足
                      </span>
                    </span>
                  )}
                </dd>
              </div>

              <div
                data-testid="signal-block"
                className="col-span-2 rounded-xl bg-slate-50 px-4 py-3 sm:col-span-1"
              >
                <dt className="text-xs text-slate-500">信号强度</dt>
                <dd className="mt-1 flex flex-wrap items-baseline gap-2">
                  <span
                    data-testid="signal-value"
                    className="text-2xl font-bold text-slate-900"
                  >
                    {cluster.signal_level ?? "—"}
                  </span>
                  {cluster.signal_label ? (
                    <span data-testid="signal-label" className="text-sm font-medium text-slate-700">
                      {cluster.signal_label}
                    </span>
                  ) : null}
                </dd>
              </div>
            </dl>

            <p data-testid="cluster-meta" className="mt-4 text-xs text-slate-500">
              {cluster.evidence_count} 条证据 · {cluster.product_count} 款产品 · 评论覆盖{" "}
              {coverageText}
            </p>
          </section>

          {/* 2. 反证记录（为空也必须渲染区块） */}
          <section
            data-testid="counter-evidence"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <h2 className="text-lg font-semibold tracking-tight text-slate-900">反证记录</h2>
            {dataset.counter_evidence ? (
              <p
                data-testid="counter-evidence-text"
                className="mt-3 whitespace-pre-line text-sm leading-relaxed text-slate-800"
              >
                {dataset.counter_evidence}
              </p>
            ) : (
              <p
                data-testid="counter-evidence-empty"
                className="mt-3 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-4 py-4 text-sm text-slate-500"
              >
                暂无反证记录
              </p>
            )}
          </section>

          {/* 3. 证据链：按产品分组 + 星级过滤 + 分页 */}
          <ClusterEvidenceChain
            clusterId={cluster.id}
            activeRating={activeRating}
            activePage={activePage}
            evidence={evidence}
          />

          {/* 4. 可切入角度（主题级配置模板） */}
          <AngleList angles={dataset.angles} />

          {/* 5. 同赛道参照产品（低缺口推断） */}
          <ReferenceProducts items={dataset.reference_products} />

          {/* 6. 页脚说明：数据截止、覆盖区间、发布版本 */}
          <section
            data-testid="cluster-footer"
            className="rounded-2xl border border-slate-200 bg-white p-5 text-xs text-slate-500 shadow-sm sm:p-6"
          >
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <span data-testid="footer-cutoff">
                数据截止 {dataset.data_cutoff ?? "待更新"}
              </span>
              <span data-testid="footer-coverage">簇覆盖区间 {coverageText}</span>
              <span data-testid="footer-version">簇数据为已发布版本 v{cluster.version}</span>
            </div>
          </section>
        </div>
      </main>

      <PageFooter cutoff={dataset.data_cutoff} updateLog={updateLog} />
    </div>
  );
}

/** 需求卡接口不可用时的友好降级态（不暴露裸报错）。 */
export function ClusterDetailDegraded({
  updateLog = null,
}: {
  updateLog?: UpdateLogItem | null;
}) {
  return (
    <div className="flex min-h-screen flex-col">
      <PageHeader cutoff={null} />
      <main className="mx-auto flex w-full max-w-4xl flex-1 px-4 py-10 sm:px-6">
        <section
          data-testid="cluster-degraded"
          className="w-full rounded-2xl border border-amber-200 bg-amber-50 px-6 py-10 text-center"
        >
          <h1 className="text-lg font-semibold text-amber-950">需求卡暂时加载失败</h1>
          <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-amber-900">
            暂时无法加载这张需求卡，请稍后重试；你仍然可以使用搜索框。
          </p>
          <div className="mt-6">
            <a
              href="/"
              className="inline-flex min-h-11 items-center rounded-lg bg-slate-900 px-4 text-sm font-medium text-white transition hover:bg-slate-700"
            >
              返回榜单首页
            </a>
          </div>
        </section>
      </main>
      <PageFooter cutoff={null} updateLog={updateLog} />
    </div>
  );
}