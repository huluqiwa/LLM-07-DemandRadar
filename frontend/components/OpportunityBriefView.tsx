/* eslint-disable @next/next/no-html-link-for-pages -- 本组件由 renderToStaticMarkup 渲染，不能用客户端 Link */
import { AngleList } from "@/components/AngleList";
import { EvidenceSummary } from "@/components/EvidenceSummary";
import { FooterUpdateLog } from "@/components/FooterUpdateLog";
import { SearchForm } from "@/components/SearchForm";
import type {
  OpportunityBriefResponse,
  OpportunityVerdictCode,
  UpdateLogItem,
} from "@/lib/types";

const SOURCE_NOTE = "数据来源：App Store 公开评论与搜索联想词";

const VERDICT_STYLE: Record<
  OpportunityVerdictCode,
  { badge: string; panel: string; label: string }
> = {
  priority_validate: {
    badge: "bg-emerald-50 text-emerald-800 ring-emerald-200",
    panel: "border-emerald-200 bg-emerald-50",
    label: "优先验证",
  },
  observe: {
    badge: "bg-amber-50 text-amber-900 ring-amber-200",
    panel: "border-amber-200 bg-amber-50",
    label: "持续观察",
  },
  hold: {
    badge: "bg-slate-100 text-slate-800 ring-slate-300",
    panel: "border-slate-200 bg-slate-50",
    label: "暂不投入",
  },
};

function formatGap(value: number | null): string {
  return value === null ? "—" : value.toFixed(2);
}

function formatShare(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(1)}%`;
}

function safeExternalUrl(url: string): string | null {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? url : null;
  } catch {
    return null;
  }
}

function PageHeader({
  cutoff,
  showSearch = true,
}: {
  cutoff: string | null;
  showSearch?: boolean;
}) {
  return (
    <header className="border-b border-slate-200 bg-white print:hidden">
      <div className="mx-auto max-w-6xl px-4 py-5 sm:px-6 sm:py-6 lg:px-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <a
            href="/"
            className="text-sm font-semibold tracking-wide text-slate-500 transition hover:text-slate-900"
          >
            需求雷达 Demand Radar
          </a>
          <span
            data-testid="data-cutoff"
            className="inline-flex items-center rounded-full bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-800 ring-1 ring-emerald-200"
          >
            {cutoff ? `数据截止 ${cutoff}` : "数据截止时间待更新"}
          </span>
        </div>
        {showSearch ? (
          <div className="mt-4 max-w-2xl">
            <SearchForm />
          </div>
        ) : null}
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
    <footer className="mt-12 border-t border-slate-200 bg-white print:hidden">
      <div className="mx-auto flex max-w-6xl flex-col gap-1 px-4 py-6 text-xs text-slate-500 sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-8">
        <span>{SOURCE_NOTE}</span>
        <div className="flex flex-wrap items-center gap-3">
          {displayCutoff ? <span>数据截止 {displayCutoff}</span> : null}
          <FooterUpdateLog log={updateLog} />
        </div>
      </div>
    </footer>
  );
}

/** 公开机会简报页：首屏先给判断，再给证据、竞品与验证动作（SSR 纯展示）。 */
export function OpportunityBriefView({
  dataset,
  updateLog = null,
  readOnly = false,
  shareNotice = null,
}: {
  dataset: OpportunityBriefResponse;
  updateLog?: UpdateLogItem | null;
  readOnly?: boolean;
  shareNotice?: string | null;
}) {
  const { verdict, summary, why_now, audience, alternatives, competitor_gap } = dataset;
  const structuredTags = dataset.structured_tags?.items ?? [];
  const segmentTags = structuredTags.filter((item) => item.tag_type === "segment");
  const alternativeTags = structuredTags.filter((item) =>
    ["workaround", "switching_intent"].includes(item.tag_type),
  );
  const style = VERDICT_STYLE[verdict.code];
  return (
    <div className="flex min-h-screen flex-col bg-slate-50 print:bg-white">
      <PageHeader cutoff={dataset.data_cutoff} showSearch={!readOnly} />
      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6 sm:py-8 lg:px-8 print:max-w-none print:px-0 print:py-0">
        <nav aria-label="面包屑" className="text-xs text-slate-500 print:hidden">
          <a href="/" className="hover:text-slate-900">
            榜单首页
          </a>
          <span className="mx-2">/</span>
          <a href={`/cluster/${dataset.cluster_id}`} className="hover:text-slate-900">
            需求卡
          </a>
          <span className="mx-2">/</span>
          <span>机会简报</span>
        </nav>

        <p className="mb-3 hidden text-xs text-slate-500 print:block">
          {SOURCE_NOTE} · 数据截止 {dataset.data_cutoff ?? "待更新"}
        </p>

        {shareNotice ? (
          <p
            data-testid="share-notice"
            className="mt-3 inline-flex rounded-full bg-cyan-50 px-3 py-1 text-xs font-medium text-cyan-900 ring-1 ring-cyan-200 print:hidden"
          >
            {shareNotice}
          </p>
        ) : null}

        {!readOnly ? (
          <div data-opportunity-actions-slot className="mt-4 print:hidden" />
        ) : null}

        <div className="mt-4 space-y-5">
          <section
            data-testid="opportunity-verdict"
            className={`rounded-2xl border p-5 shadow-sm sm:p-6 ${style.panel}`}
          >
            <div className="flex flex-wrap items-center gap-3">
              <span
                data-testid="opportunity-verdict-label"
                className={`inline-flex rounded-full px-3 py-1 text-sm font-semibold ring-1 ${style.badge}`}
              >
                {verdict.label}
              </span>
              <span
                data-testid="opportunity-confidence"
                className="inline-flex rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-700 ring-1 ring-slate-200"
              >
                置信度 {verdict.confidence_label}
              </span>
            </div>
            <h1
              data-testid="opportunity-title"
              className="mt-3 break-words text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl"
            >
              {summary.title}
            </h1>
            <p className="mt-2 text-sm leading-relaxed text-slate-700">{verdict.note}</p>
            <ul className="mt-4 space-y-1.5">
              {verdict.reasons.map((reason) => (
                <li
                  key={reason}
                  data-testid="opportunity-reason"
                  className="text-sm leading-relaxed text-slate-700"
                >
                  · {reason}
                </li>
              ))}
            </ul>
            {verdict.data_gaps.length > 0 ? (
              <div className="mt-4 rounded-xl border border-amber-200 bg-slate-50 px-4 py-3">
                <p className="text-xs font-semibold text-amber-900">还需要补的数据</p>
                <ul className="mt-1 space-y-1">
                  {verdict.data_gaps.map((gap) => (
                    <li
                      key={gap}
                      data-testid="opportunity-data-gap"
                      className="text-sm leading-relaxed text-amber-900"
                    >
                      · {gap}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 className="text-lg font-semibold tracking-tight text-slate-900">机会一句话</h2>
              <span className="text-xs text-slate-500">
                {summary.category_name ?? "未分类"} · {summary.theme_name ?? "未分类主题"} · v
                {summary.version}
              </span>
            </div>
            <p
              data-testid="opportunity-one-liner"
              className="mt-3 rounded-xl bg-slate-50 px-4 py-3 text-base font-medium leading-relaxed text-slate-800"
            >
              {summary.one_liner ?? "一句话定义待补充"}
            </p>
            <dl className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
              <Metric label="缺口分" value={formatGap(summary.gap_score)} note={summary.gap_grade} />
              <Metric label="信号强度" value={summary.signal_level ?? "—"} note={summary.signal_label} />
              <Metric label="趋势" value={summary.trend_label ?? "—"} note={null} />
              <Metric label="证据 / 产品" value={`${summary.evidence_count} / ${summary.product_count}`} note={null} />
              <Metric
                label="覆盖区间"
                value={
                  summary.coverage_start && summary.coverage_end
                    ? `${summary.coverage_start} 至 ${summary.coverage_end}`
                    : "待补充"
                }
                note={null}
              />
            </dl>
          </section>

          <section
            data-testid="opportunity-why-now"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <h2 className="text-lg font-semibold tracking-tight text-slate-900">为什么是现在</h2>
            <p className="mt-3 text-sm leading-relaxed text-slate-700">{why_now.note}</p>
            {why_now.coverage_stale || why_now.coverage_short ? (
              <p
                data-testid="opportunity-coverage-flag"
                className="mt-2 inline-flex rounded-full bg-amber-50 px-3 py-1 text-xs font-medium text-amber-900 ring-1 ring-amber-200"
              >
                {why_now.coverage_stale
                  ? `样本区间不足：${
                      why_now.recent_scope === "category_theme" ? "同品类" : "本簇"
                    }数据止于 ${why_now.coverage_end ?? "未知"}`
                  : `样本区间不足：${
                      why_now.recent_scope === "category_theme" ? "同品类" : "本簇"
                    }覆盖未完整覆盖最近窗口`}
              </p>
            ) : null}
            <p className="mt-2 text-xs text-slate-500">
              最近 {why_now.recent_days} 天新增 {why_now.recent_evidence_count} 条
              {why_now.recent_scope === "category_theme" ? "同品类同主题" : "同批产品"}证据
              {why_now.published_at ? ` · 当前版本发布于 ${why_now.published_at.slice(0, 10)}` : ""}
            </p>
          </section>

          <section
            data-testid="opportunity-audience"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <h2 className="text-lg font-semibold tracking-tight text-slate-900">谁最痛</h2>
            <p className="mt-2 text-xs text-slate-500">{audience.note}</p>
            <div className="mt-3 flex flex-wrap gap-2">
              {[...audience.audience_tags, ...audience.scene_tags].length === 0 ? (
                <span
                  data-testid="opportunity-audience-empty"
                  className="rounded-full bg-amber-50 px-3 py-1 text-xs text-amber-900 ring-1 ring-amber-200"
                >
                  运营尚未标注人群/场景
                </span>
              ) : (
                <>
                  {audience.audience_tags.map((tag) => (
                    <span
                      key={`audience-${tag}`}
                      className="rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-700"
                    >
                      人群 · {tag}
                    </span>
                  ))}
                  {audience.scene_tags.map((tag) => (
                    <span
                      key={`scene-${tag}`}
                      className="rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-700"
                    >
                      场景 · {tag}
                    </span>
                  ))}
                </>
              )}
            </div>
            {segmentTags.length > 0 ? (
              <p className="mt-3 text-xs text-slate-600">
                结构化人群：{segmentTags.map((item) => item.value).join("、")}
              </p>
            ) : null}
          </section>

          <section
            data-testid="opportunity-structured-tags"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 className="text-lg font-semibold tracking-tight text-slate-900">结构化需求标签</h2>
              <span className="text-xs text-slate-500">{dataset.structured_tags?.note ?? "来自已审核证据标签"}</span>
            </div>
            {structuredTags.length === 0 ? (
              <p
                data-testid="opportunity-tags-empty"
                className="mt-4 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-4 py-5 text-sm text-slate-500"
              >
                暂无结构化标签（待抽取/审核）
              </p>
            ) : (
              <div className="mt-4 space-y-3">
                {Array.from(new Set(structuredTags.map((item) => item.label))).map((label) => (
                  <div key={label}>
                    <p className="text-xs font-semibold text-slate-500">{label}</p>
                    <div className="mt-1.5 flex flex-wrap gap-2">
                      {structuredTags
                        .filter((item) => item.label === label)
                        .map((item) => (
                          <span
                            key={`${item.tag_type}-${item.value}`}
                            data-testid="opportunity-tag-item"
                            className="rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-700"
                          >
                            {item.value} · {item.evidence_count} 条
                            {item.evidence_ids.length > 0 ? (
                              <a
                                href={`/cluster/${dataset.cluster_id}`}
                                className="ml-1 underline underline-offset-2"
                              >
                                证据 #{item.evidence_ids.join("、#")}
                              </a>
                            ) : null}
                          </span>
                        ))}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section
            data-testid="opportunity-alternatives"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <h2 className="text-lg font-semibold tracking-tight text-slate-900">现有替代（推断）</h2>
            <p className="mt-2 text-xs text-slate-500">{alternatives.note}</p>
            {alternativeTags.length > 0 ? (
              <div
                data-testid="opportunity-alternative-tags"
                className="mt-3 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3"
              >
                <p className="text-xs font-semibold text-slate-500">来自已审核证据标签</p>
                <div className="mt-1.5 flex flex-wrap gap-2">
                  {alternativeTags.map((item) => (
                    <span
                      key={`${item.tag_type}-${item.value}`}
                      className="rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-700"
                    >
                      {item.label}：{item.value} · {item.evidence_count} 条
                    </span>
                  ))}
                </div>
              </div>
            ) : null}
            {alternatives.items.length === 0 ? (
              <p className="mt-4 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-4 py-5 text-sm text-slate-500">
                暂无同主题替代候选
              </p>
            ) : (
              <ul className="mt-4 grid gap-2 sm:grid-cols-3">
                {alternatives.items.map((item) => (
                  <li
                    key={item.product_id}
                    className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3"
                  >
                    <a
                      href={`/product/${item.product_id}`}
                      className="break-words text-sm font-medium text-slate-900 underline underline-offset-2"
                    >
                      {item.name}
                    </a>
                    <p className="mt-1 text-xs text-slate-500">
                      缺口分 {formatGap(item.gap_score)} · 占比 {formatShare(item.theme_share)}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section
            data-testid="opportunity-competitors"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <h2 className="text-lg font-semibold tracking-tight text-slate-900">竞品缺口</h2>
            <p className="mt-2 text-xs text-slate-500">{competitor_gap.note}</p>
            {competitor_gap.items.length === 0 ? (
              <p className="mt-4 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-4 py-5 text-sm text-slate-500">
                暂无可比竞品快照
              </p>
            ) : (
              <div className="mt-4 overflow-x-auto">
                <table className="w-full min-w-[320px] text-left text-sm">
                  <thead className="text-xs text-slate-500">
                    <tr>
                      <th className="px-2 py-2">产品</th>
                      <th className="px-2 py-2">主题占比</th>
                      <th className="px-2 py-2">缺口分</th>
                    </tr>
                  </thead>
                  <tbody>
                    {competitor_gap.items.map((item) => (
                      <tr key={item.product_id} className="border-t border-slate-100">
                        <td className="px-2 py-2">
                          <a
                            href={`/product/${item.product_id}`}
                            className="break-words font-medium text-slate-900 underline underline-offset-2"
                          >
                            {item.name}
                          </a>
                        </td>
                        <td className="px-2 py-2 text-slate-700">{formatShare(item.theme_share)}</td>
                        <td className="px-2 py-2 text-slate-700">
                          {formatGap(item.gap_score)}
                          {item.gap_label ? `（${item.gap_label}）` : ""}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <AngleList angles={dataset.wedge.items} />

          <section
            data-testid="opportunity-risks"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <h2 className="text-lg font-semibold tracking-tight text-slate-900">反证与风险</h2>
            <div className="mt-3 rounded-xl bg-slate-50 px-4 py-3">
              <p className="text-xs font-semibold text-slate-500">反证记录</p>
              <p
                data-testid="opportunity-counter-evidence"
                className="mt-1 text-sm leading-relaxed text-slate-800"
              >
                {dataset.risks.counter_evidence ?? "暂无反证记录"}
              </p>
            </div>
            <ul className="mt-3 space-y-1.5">
              {dataset.risks.items.map((risk) => (
                <li key={risk} className="text-sm leading-relaxed text-slate-600">
                  · {risk}
                </li>
              ))}
            </ul>
          </section>

          <section
            data-testid="opportunity-validation"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <h2 className="text-lg font-semibold tracking-tight text-slate-900">下一步验证</h2>
            <p className="mt-2 text-xs text-slate-500">{dataset.validation.note}</p>
            <ol className="mt-3 space-y-2">
              {dataset.validation.items.map((item, index) => (
                <li
                  key={item}
                  className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm leading-relaxed text-slate-800"
                >
                  {index + 1}. {item}
                </li>
              ))}
            </ol>
          </section>

          <section
            data-testid="opportunity-evidence"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
          >
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 className="text-lg font-semibold tracking-tight text-slate-900">证据清单</h2>
              <a
                href={`/cluster/${dataset.cluster_id}`}
                className="text-xs text-slate-500 underline underline-offset-2 hover:text-slate-900"
              >
                查看全部证据 →
              </a>
            </div>
            <p className="mt-2 text-xs text-slate-500">
              仅展示 ≤60 字摘要，可点回公开来源；不展示评论正文。
            </p>
            {dataset.evidence.length === 0 ? (
              <p className="mt-4 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-4 py-5 text-sm text-slate-500">
                暂无公开证据
              </p>
            ) : (
              <ul className="mt-4 space-y-2">
                {dataset.evidence.map((item) => {
                  const href = safeExternalUrl(item.source_url);
                  return (
                    <li
                      key={item.id}
                      data-testid="opportunity-evidence-item"
                      className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3"
                    >
                      {href ? (
                        <a
                          href={href}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="block break-words text-sm leading-relaxed text-slate-800 underline underline-offset-2"
                        >
                          <EvidenceSummary text={item.summary_60} />
                        </a>
                      ) : (
                        <span className="block break-words text-sm leading-relaxed text-slate-800">
                          <EvidenceSummary text={item.summary_60} />
                        </span>
                      )}
                      <span className="hidden break-all text-xs text-slate-500 print:block">
                        {item.source_url}
                      </span>
                      <p className="mt-1 text-xs text-slate-500">
                        {item.product_name} · {item.rating ?? "—"} 星 · {item.review_date}
                      </p>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          <section
            data-testid="opportunity-methodology"
            className="rounded-2xl border border-slate-200 bg-white p-5 text-xs leading-relaxed text-slate-500 shadow-sm sm:p-6"
          >
            <h2 className="text-sm font-semibold text-slate-800">方法论</h2>
            <p className="mt-2">{dataset.methodology.gap_score_note}</p>
            <p className="mt-1">{dataset.methodology.sample_note}</p>
            <p className="mt-2">
              版本 {dataset.methodology.version} · 生成于 {dataset.generated_at.slice(0, 19)} UTC ·
              数据截止 {dataset.data_cutoff ?? "待更新"}
            </p>
          </section>
        </div>
      </main>
      <PageFooter cutoff={dataset.data_cutoff} updateLog={updateLog} />
    </div>
  );
}

function Metric({
  label,
  value,
  note,
}: {
  label: string;
  value: string;
  note: string | null;
}) {
  return (
    <div className="rounded-xl bg-slate-50 px-4 py-3">
      <dt className="text-xs text-slate-500">{label}</dt>
      <dd className="mt-1 break-words text-sm font-semibold text-slate-900">{value}</dd>
      {note ? <dd className="mt-0.5 text-xs text-slate-500">{note}</dd> : null}
    </div>
  );
}

/** 机会简报接口异常时的降级视图，不显示裸报错。 */
export function OpportunityBriefDegraded({
  clusterId,
  updateLog = null,
}: {
  clusterId: number;
  updateLog?: UpdateLogItem | null;
}) {
  return (
    <div className="flex min-h-screen flex-col bg-slate-50">
      <PageHeader cutoff={updateLog?.data_cutoff ?? null} />
      <main className="mx-auto w-full max-w-3xl flex-1 px-4 py-10 sm:px-6">
        <h1 className="text-2xl font-bold text-slate-900">机会简报暂时不可用</h1>
        <p className="mt-3 text-sm leading-relaxed text-slate-600">
          数据暂时没有加载出来；你仍然可以回到需求卡查看证据，或稍后再试。
        </p>
        <div className="mt-5 flex flex-wrap gap-3">
          <a
            href={`/cluster/${clusterId}`}
            className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white"
          >
            回到需求卡
          </a>
          <a
            href="/"
            className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700"
          >
            返回榜单首页
          </a>
        </div>
      </main>
      <PageFooter cutoff={updateLog?.data_cutoff ?? null} updateLog={updateLog} />
    </div>
  );
}
