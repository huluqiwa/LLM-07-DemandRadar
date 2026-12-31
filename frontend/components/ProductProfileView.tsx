
import { EvidenceSummary } from "@/components/EvidenceSummary";
import { ThemeEvidencePanel } from "@/components/ProductEvidencePanel";
import { SearchForm } from "@/components/SearchForm";
import { ThemeStackedBar } from "@/components/ThemeStackedBar";
import { buildProfileHref } from "@/lib/profile-url";
import { FooterUpdateLog } from "@/components/FooterUpdateLog";
import type {
  ComparisonRow,
  ProductProfileResponse,
  UpdateLogItem,
  SampleReason,
  ThemeEvidenceResponse,
} from "@/lib/types";

const SOURCE_NOTE = "数据来源：App Store 公开评论与搜索联想词";

const SAMPLE_REASON_TEXT: Record<SampleReason, string> = {
  coverage_lt_30d: "评论覆盖天数少于 30 天",
  evidence_lt_30: "近 30 日评论少于 30 条",
};

function formatPercent(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(1)}%`;
}

function formatRating(value: number | null): string {
  return value === null ? "—" : value.toFixed(2);
}

function formatGap(value: number | null): string {
  return value === null ? "—" : value.toFixed(2);
}

function SampleInsufficientBadge({ testId }: { testId?: string }) {
  return (
    <span
      data-testid={testId}
      className="rounded-full bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-900 ring-1 ring-amber-200"
    >
      样本区间不足
    </span>
  );
}

function coverageRange(row: ComparisonRow): string {
  if (!row.coverage_start || !row.coverage_end) {
    return "—";
  }
  return `${row.coverage_start} 至 ${row.coverage_end}`;
}

function resolveThemeLabel(profile: ProductProfileResponse, activeTheme: string | null): string {
  if (!activeTheme) {
    return "";
  }
  const matched = profile.themes.find((theme) =>
    theme.is_unclassified || theme.theme_id === null
      ? activeTheme === "unclassified"
      : String(theme.theme_id) === activeTheme,
  );
  if (matched) {
    return matched.theme_name;
  }
  return activeTheme === "unclassified" ? "未归类" : `主题 #${activeTheme}`;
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

/** 竞品档案页的八块固定顺序视图（SSR 纯展示，不请求数据）。 */
export function ProductProfileView({
  profile,
  evidence,
  activeTheme,
  activeRating,
  activePage,
  fromSearch = false,
  updateLog = null,
}: {
  profile: ProductProfileResponse;
  evidence: ThemeEvidenceResponse | null;
  activeTheme: string | null;
  activeRating: number | null;
  activePage: number;
  fromSearch?: boolean;
  updateLog?: UpdateLogItem | null;
}) {
  const { product } = profile;
  const stopped = !product.collect_enabled || !product.is_active;
  const themeLabel = resolveThemeLabel(profile, activeTheme);
  const coverageText =
    product.coverage_start && product.coverage_end
      ? `评论覆盖 ${product.coverage_start} 至 ${product.coverage_end}（共 ${profile.coverage_days} 天）`
      : "评论覆盖区间待补充";
  const hasOtherProducts = profile.comparison.some((row) => !row.is_current);
  const themeChanges = profile.recent_theme_changes_7d;
  // 接口没给出文案时不能替它断言“没有变化”：数据可能只是没覆盖到这两个窗口。
  const themeChangeText = themeChanges?.text?.trim() || "主题变化暂时无法给出";

  return (
    <div className="flex min-h-screen flex-col">
      <PageHeader cutoff={profile.data_cutoff} />

      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6 sm:py-8 lg:px-8">
        <nav aria-label="面包屑" className="text-xs text-slate-500">
          <a href="/" className="hover:text-slate-900">
            榜单首页
          </a>
          <span className="mx-2">/</span>
          <span>竞品档案 · {product.name}</span>
        </nav>

        <div className="mt-4 space-y-5">
          {fromSearch ? (
            <section
              data-testid="search-theme-change-banner"
              className="rounded-2xl border border-sky-200 bg-sky-50 px-5 py-4 shadow-sm sm:px-6"
            >
              <div className="flex flex-wrap items-center gap-2">
                <p className="text-sm font-semibold text-sky-950">
                  该产品最近 7 天新增主题变化
                </p>
                {themeChanges?.coverage_short ? (
                  <SampleInsufficientBadge testId="theme-change-coverage-badge" />
                ) : null}
              </div>
              <p
                data-testid="search-theme-change-banner-text"
                className="mt-1 text-sm leading-relaxed text-sky-900"
              >
                {themeChangeText}
              </p>
            </section>
          ) : null}

          {/* 1. 产品头信息 */}
          <section
            data-testid="profile-header"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0">
                <p className="text-xs font-semibold tracking-wide text-slate-500">
                  {product.category_name ?? "未分类"} · 竞品档案
                </p>
                <h1 className="mt-2 break-words text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
                  {product.name}
                </h1>
              </div>
              <dl className="grid grid-cols-2 gap-4 text-sm">
                <div className="rounded-xl bg-slate-50 px-4 py-3">
                  <dt className="text-xs text-slate-500">评分</dt>
                  <dd data-testid="avg-rating" className="mt-1 text-lg font-semibold tabular-nums">
                    {formatRating(product.avg_rating)}
                  </dd>
                </div>
                <div className="rounded-xl bg-slate-50 px-4 py-3">
                  <dt className="text-xs text-slate-500">评分数</dt>
                  <dd className="mt-1 text-lg font-semibold tabular-nums">
                    {product.rating_count !== null
                      ? product.rating_count.toLocaleString("zh-CN")
                      : "—"}
                  </dd>
                </div>
              </dl>
            </div>

            {stopped ? (
              <p
                data-testid="collect-stopped-notice"
                className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
              >
                已停止采集，数据止于 {product.coverage_end ?? "待补充"}。
              </p>
            ) : null}

            <p className="mt-3 text-xs text-slate-500">
              数据截止 {profile.data_cutoff ?? "待更新"}
              {profile.snapshot_date ? ` · 快照日期 ${profile.snapshot_date}` : " · 暂无产品快照"}
            </p>
          </section>

          {/* 2. 一句话状态 */}
          <section
            data-testid="status-line"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <h2 className="text-lg font-semibold tracking-tight text-slate-900">一句话状态</h2>
            <p
              data-testid="status-line-text"
              className="mt-3 text-base font-medium leading-relaxed text-slate-800"
            >
              {profile.status_line}
            </p>
            <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
              <span>近 30 日指标</span>
              {profile.sample_sufficient ? (
                <span className="rounded-full bg-emerald-50 px-2 py-0.5 font-medium text-emerald-800 ring-1 ring-emerald-200">
                  样本充足
                </span>
              ) : (
                <SampleInsufficientBadge testId="sample-insufficient-badge" />
              )}
              <span className="tabular-nums">评论 {profile.evidence_count_30d} 条</span>
              <span className="tabular-nums">差评 {profile.negative_count_30d} 条</span>
            </div>
          </section>

          {/* 3. 差评主题堆叠条 + 主题证据下钻 */}
          <section
            data-testid="theme-stack"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 className="text-lg font-semibold tracking-tight text-slate-900">
                差评主题分布
              </h2>
              <span className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
                <span>
                  近 30 日差评 {profile.negative_count_30d} 条
                </span>
                {!profile.sample_sufficient ? <SampleInsufficientBadge /> : null}
              </span>
            </div>
            <div className="mt-4">
              <ThemeStackedBar
                productId={product.id}
                themes={profile.themes}
                activeTheme={activeTheme}
              />
            </div>
            {activeTheme ? (
              <ThemeEvidencePanel
                productId={product.id}
                themeKey={activeTheme}
                themeLabel={themeLabel}
                activeRating={activeRating}
                activePage={activePage}
                evidence={evidence}
              />
            ) : null}
          </section>

          {/* 4. 近 30 日原声 3 条 */}
          <section
            data-testid="top-evidence"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 className="text-lg font-semibold tracking-tight text-slate-900">
                用户原声（近 30 日差评）
              </h2>
              <span className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
                <span>仅展示 ≤60 字摘要，可点回 App Store 原始来源</span>
                {!profile.sample_sufficient ? <SampleInsufficientBadge /> : null}
              </span>
            </div>
            {profile.top_evidence.length === 0 ? (
              <p
                data-testid="top-evidence-empty"
                className="mt-4 rounded-xl border border-dashed border-slate-200 bg-slate-50 px-4 py-6 text-center text-sm text-slate-500"
              >
                近 30 日暂无差评原声
              </p>
            ) : (
              <ul className="mt-4 space-y-3">
                {profile.top_evidence.map((item) => (
                  <li
                    key={item.id}
                    data-testid="top-evidence-item"
                    className="rounded-xl border border-slate-200 bg-slate-50"
                  >
                    <a
                      href={item.source_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      data-testid="evidence-source-link"
                      className="block rounded-xl px-4 py-3 transition hover:border-slate-400 hover:bg-white"
                    >
                      <p className="text-sm leading-relaxed text-slate-800">
                        <EvidenceSummary text={item.summary_60} />
                      </p>
                      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
                        <span>{item.rating !== null ? `${item.rating} 星` : "星级未知"}</span>
                        <span>{item.review_date}</span>
                        <span className="font-medium text-sky-700 underline underline-offset-2">
                          查看原始来源 ↗
                        </span>
                      </div>
                    </a>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {/* 5. 替代品流向 */}
          <section
            data-testid="substitutes"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <h2 className="text-lg font-semibold tracking-tight text-slate-900">替代品流向</h2>
            <p
              data-testid="substitute-disclaimer"
              className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs leading-relaxed text-amber-900"
            >
              替代候选（同品类同主题缺口推断，不是真实用户迁移数据）
            </p>
            {profile.substitutes.length === 0 ? (
              <p className="mt-4 text-sm text-slate-500">
                同品类暂未发现该主题缺口更低的替代候选。
              </p>
            ) : (
              <ul className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {profile.substitutes.map((item) => (
                  <li
                    key={`${item.product_id}-${item.theme_id}`}
                    data-testid="substitute-item"
                    className="rounded-xl border border-slate-200 bg-slate-50 p-4"
                  >
                    <a
                      href={`/product/${item.product_id}`}
                      className="font-semibold text-slate-900 underline underline-offset-2 hover:text-sky-700"
                    >
                      {item.name}
                    </a>
                    <dl className="mt-3 space-y-1 text-xs text-slate-600">
                      <div className="flex justify-between gap-2">
                        <dt>评分</dt>
                        <dd className="tabular-nums">{formatRating(item.avg_rating)}</dd>
                      </div>
                      <div className="flex justify-between gap-2">
                        <dt>同主题</dt>
                        <dd className="text-right">{item.theme_name}</dd>
                      </div>
                      <div className="flex justify-between gap-2">
                        <dt>缺口分</dt>
                        <dd className="tabular-nums">{item.gap_score.toFixed(2)}</dd>
                      </div>
                      <div className="flex justify-between gap-2">
                        <dt>占差评</dt>
                        <dd className="tabular-nums">{formatPercent(item.share)}</dd>
                      </div>
                    </dl>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {/* 6. 功能缺口清单 */}
          <section
            data-testid="feature-gaps"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <h2 className="text-lg font-semibold tracking-tight text-slate-900">功能缺口清单</h2>
            {profile.feature_gaps.length === 0 ? (
              <p className="mt-4 text-sm text-slate-500">暂无可行动的功能缺口主题。</p>
            ) : (
              <ol className="mt-4 space-y-2">
                {profile.feature_gaps.map((gap, index) => (
                  <li key={gap.theme_id}>
                    <a
                      href={buildProfileHref(product.id, { theme: String(gap.theme_id) })}
                      data-testid="feature-gap-item"
                      className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 px-4 py-3 text-sm transition hover:border-slate-400 hover:bg-slate-50"
                    >
                      <span className="flex min-w-0 items-center gap-2">
                        <span className="text-xs font-semibold text-slate-400">
                          #{index + 1}
                        </span>
                        <span className="truncate font-medium text-slate-900">
                          {gap.theme_name}
                        </span>
                      </span>
                      <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
                        <span className="tabular-nums">缺口分 {gap.gap_score.toFixed(2)}</span>
                        {gap.gap_grade ? <span>档位 {gap.gap_grade}</span> : null}
                        <span className="tabular-nums">差评 {gap.negative_count} 条</span>
                        <span className="tabular-nums">占差评 {formatPercent(gap.share)}</span>
                        <span className="text-sky-700">查看证据 →</span>
                      </span>
                    </a>
                  </li>
                ))}
              </ol>
            )}
          </section>

          {/* 7. 同品类横向对照 */}
          <section
            data-testid="comparison"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <h2 className="text-lg font-semibold tracking-tight text-slate-900">
              同品类横向对照
            </h2>
            {!hasOtherProducts ? (
              <p data-testid="comparison-single-note" className="mt-3 text-xs text-slate-500">
                同品类暂无其他产品
              </p>
            ) : null}
            <div className="mt-4 overflow-x-auto rounded-xl border border-slate-200">
              <table className="w-full min-w-[760px] border-collapse text-left text-sm">
                <thead className="bg-slate-50 text-xs text-slate-500">
                  <tr>
                    <th scope="col" className="px-3 py-2 font-medium">
                      产品
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      评分
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      近 30 日评论数
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      主要主题
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      主题占比
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      缺口分
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      覆盖区间
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      样本状态
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {profile.comparison.map((row) => (
                    <tr
                      key={row.product_id}
                      data-testid="comparison-row"
                      data-current={row.is_current ? "true" : "false"}
                      className={row.is_current ? "bg-sky-50/70" : "bg-white"}
                    >
                      <td className="px-3 py-3 font-medium text-slate-900">
                        <a
                          href={`/product/${row.product_id}`}
                          className="underline underline-offset-2 hover:text-sky-700"
                        >
                          {row.name}
                        </a>
                        {row.is_current ? (
                          <span className="ml-2 rounded-full bg-sky-100 px-2 py-0.5 text-xs font-medium text-sky-800">
                            当前
                          </span>
                        ) : null}
                      </td>
                      <td className="px-3 py-3 tabular-nums">{formatRating(row.avg_rating)}</td>
                      <td className="px-3 py-3 tabular-nums">{row.evidence_count_30d}</td>
                      <td className="px-3 py-3">{row.top_theme_name ?? "—"}</td>
                      <td className="px-3 py-3 tabular-nums">
                        {formatPercent(row.top_theme_share)}
                      </td>
                      <td className="px-3 py-3 tabular-nums">
                        {formatGap(row.top_theme_gap_score)}
                      </td>
                      <td className="whitespace-nowrap px-3 py-3 text-xs text-slate-500">
                        {coverageRange(row)}
                      </td>
                      <td className="px-3 py-3 text-xs">
                        {row.is_active === false ? (
                          <span className="text-amber-800">
                            {row.inactive_label ?? "已停用"}（不参与排序）
                          </span>
                        ) : row.sample_sufficient ? (
                          <span className="text-emerald-700">样本充足</span>
                        ) : (
                          <span className="text-amber-800">
                            {row.sample_label ?? "样本区间不足"}（不参与排序）
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* 8. 覆盖区间声明 */}
          <section
            data-testid="coverage-notice"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <h2 className="text-lg font-semibold tracking-tight text-slate-900">
              评论覆盖区间
            </h2>
            <p data-testid="coverage-text" className="mt-3 text-sm font-medium text-slate-800">
              {coverageText}
            </p>
            {!profile.sample_sufficient ? (
              <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs leading-relaxed text-amber-900">
                <p className="font-medium">样本区间不足，不参与同品类横向排序</p>
                <ul className="mt-1 list-inside list-disc">
                  {profile.sample_insufficient_reasons.map((reason) => (
                    <li key={reason} data-testid={`sample-reason-${reason}`}>
                      {SAMPLE_REASON_TEXT[reason]}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            <p className="mt-3 text-xs text-slate-500">
              {stopped
                ? `已停止采集，数据止于 ${product.coverage_end ?? "待补充"}。`
                : "每日自动采集；页面数字来自最近一次每日快照。"}
            </p>
          </section>
        </div>
      </main>

      <PageFooter cutoff={profile.data_cutoff} updateLog={updateLog} />
    </div>
  );
}

/** 竞品档案接口不可用时的友好降级态（不暴露裸报错）。 */
export function ProductProfileDegraded({
  updateLog = null,
}: {
  updateLog?: UpdateLogItem | null;
}) {
  return (
    <div className="flex min-h-screen flex-col">
      <PageHeader cutoff={null} />
      <main className="mx-auto flex w-full max-w-4xl flex-1 px-4 py-10 sm:px-6">
        <section
          data-testid="profile-degraded"
          className="w-full rounded-2xl border border-amber-200 bg-amber-50 px-6 py-10 text-center"
        >
          <h1 className="text-lg font-semibold text-amber-950">竞品档案暂时加载失败</h1>
          <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-amber-900">
            暂时无法加载这个产品的档案，请稍后重试；你仍然可以使用搜索框。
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