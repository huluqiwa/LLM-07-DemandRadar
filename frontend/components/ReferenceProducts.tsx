import Link from "next/link";

import type { ClusterReferenceProduct } from "@/lib/types";

function formatGap(value: number | null): string {
  return value === null ? "—" : value.toFixed(2);
}

function formatPercent(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(1)}%`;
}

/** 同赛道参照产品：同品类同主题低缺口推断，固定附带免责说明。 */
export function ReferenceProducts({ items }: { items: ClusterReferenceProduct[] }) {
  return (
    <section
      data-testid="reference-products"
      className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
    >
      <h2 className="text-lg font-semibold tracking-tight text-slate-900">同赛道参照产品</h2>
      <p
        data-testid="reference-disclaimer"
        className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs leading-relaxed text-amber-900"
      >
        参照候选（同品类同主题缺口推断，不代表已上线同类功能）
      </p>
      {items.length === 0 ? (
        <p
          data-testid="reference-empty"
          className="mt-4 text-sm text-slate-500"
        >
          暂无合适的同赛道参照产品
        </p>
      ) : (
        <ul className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {items.map((item) => (
            <li
              key={item.product_id}
              data-testid="reference-item"
              className="rounded-xl border border-slate-200 bg-slate-50 p-4"
            >
              <Link
                href={`/product/${item.product_id}`}
                className="font-semibold text-slate-900 underline underline-offset-2 hover:text-sky-700"
              >
                {item.name}
              </Link>
              <dl className="mt-3 space-y-1 text-xs text-slate-600">
                <div className="flex justify-between gap-2">
                  <dt>同主题</dt>
                  <dd className="text-right">{item.theme_name || "—"}</dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt>缺口分</dt>
                  <dd className="tabular-nums">
                    {item.gap_score !== null ? formatGap(item.gap_score) : "—"}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt>占负面</dt>
                  <dd className="tabular-nums">{formatPercent(item.theme_share)}</dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt>覆盖</dt>
                  <dd className="text-right">
                    {item.coverage_start && item.coverage_end
                      ? `${item.coverage_start} 至 ${item.coverage_end}（${item.coverage_days} 天）`
                      : `—（${item.coverage_days} 天）`}
                  </dd>
                </div>
              </dl>
              {item.gap_score === null ? (
                <p
                  data-testid="reference-gap-label"
                  className="mt-2 text-xs leading-relaxed text-amber-900"
                >
                  {item.gap_label ?? "该主题暂无可比缺口数据"}
                </p>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}