"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import type { AdminEvidenceTagItem } from "@/lib/admin-server";
import { authFetch, loginPath } from "@/lib/auth-client";

const STATUS_TABS: Array<{ value: string; label: string }> = [
  { value: "pending", label: "待审核" },
  { value: "approved", label: "已批准" },
  { value: "rejected", label: "已拒绝" },
];

const TAG_TYPES = [
  { value: "jtbd", label: "任务场景" },
  { value: "trigger", label: "触发时机" },
  { value: "workaround", label: "现有替代" },
  { value: "switching_intent", label: "迁移意图" },
  { value: "requested_feature", label: "功能诉求" },
  { value: "willingness_to_pay", label: "支付意愿" },
  { value: "segment", label: "人群细分" },
];

type ApiError = { message?: string; code?: string };

export function AdminEvidenceTagsWorkbench({
  initialItems,
  initialTotal,
  initialStatus,
}: {
  initialItems: AdminEvidenceTagItem[];
  initialTotal: number;
  initialStatus: string;
}) {
  const router = useRouter();
  const [status, setStatus] = useState(initialStatus);
  const [items, setItems] = useState(initialItems);
  const [total, setTotal] = useState(initialTotal);
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mergeType, setMergeType] = useState("switching_intent");
  const [sourceValues, setSourceValues] = useState("");
  const [targetValue, setTargetValue] = useState("");

  async function callApi(
    path: string,
    method: "GET" | "PATCH" | "POST",
    body?: Record<string, unknown>,
  ): Promise<unknown> {
    const init: RequestInit = { method };
    if (method !== "GET") {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(body ?? {});
    }
    const resp = await authFetch(path, init);
    if (resp.status === 401) {
      router.replace(loginPath(window.location.pathname, window.location.search));
      throw new Error("登录已失效，请重新登录");
    }
    let payload: unknown = {};
    try {
      payload = await resp.json();
    } catch {
      payload = {};
    }
    if (!resp.ok) {
      const err = payload as ApiError;
      throw new Error(err.message ?? `请求失败（${resp.status}）`);
    }
    return payload;
  }

  async function load(nextStatus: string): Promise<void> {
    setPending(true);
    setError(null);
    try {
      const payload = (await callApi(
        `/api/admin/evidence-tags?status=${encodeURIComponent(nextStatus)}&limit=100`,
        "GET",
      )) as { items?: AdminEvidenceTagItem[]; total?: number };
      setStatus(nextStatus);
      setItems(Array.isArray(payload.items) ? payload.items : []);
      setTotal(typeof payload.total === "number" ? payload.total : 0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载失败");
    } finally {
      setPending(false);
    }
  }

  async function review(id: number, nextStatus: "approved" | "rejected"): Promise<void> {
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      await callApi(`/api/admin/evidence-tags/${id}`, "PATCH", { status: nextStatus });
      setMessage(nextStatus === "approved" ? "已批准，机会简报将展示该标签" : "已拒绝");
      await load(status);
    } catch (err) {
      setError(err instanceof Error ? err.message : "审核失败");
    } finally {
      setPending(false);
    }
  }

  async function merge(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      const sources = sourceValues
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean);
      if (sources.length === 0 || !targetValue.trim()) {
        throw new Error("请填写要合并的值和目标值");
      }
      const payload = (await callApi("/api/admin/evidence-tags/merge", "POST", {
        tag_type: mergeType,
        source_values: sources,
        target_value: targetValue.trim(),
      })) as { updated?: number; deleted?: number };
      setMessage(`合并完成：更新 ${payload.updated ?? 0} 条，去重 ${payload.deleted ?? 0} 条`);
      setSourceValues("");
      setTargetValue("");
      await load(status);
    } catch (err) {
      setError(err instanceof Error ? err.message : "合并失败");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="space-y-5">
      <section className="rounded-2xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap gap-2">
            {STATUS_TABS.map((tab) => (
              <button
                key={tab.value}
                type="button"
                data-testid={`tag-tab-${tab.value}`}
                disabled={pending}
                onClick={() => void load(tab.value)}
                className={`rounded-full px-3 py-1 text-sm ring-1 ${
                  status === tab.value
                    ? "bg-slate-900 text-white ring-slate-900"
                    : "bg-slate-50 text-slate-700 ring-slate-200"
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>
          <span className="text-xs text-slate-500" data-testid="tag-total">
            共 {total} 条
          </span>
        </div>
        {message ? (
          <p role="status" data-testid="tag-message" className="mt-3 text-sm text-emerald-700">
            {message}
          </p>
        ) : null}
        {error ? (
          <p role="alert" data-testid="tag-error" className="mt-3 text-sm text-rose-700">
            {error}
          </p>
        ) : null}
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-5">
        <h2 className="text-base font-semibold text-slate-900">同义标签合并</h2>
        <form onSubmit={(event) => void merge(event)} className="mt-3 grid gap-3 sm:grid-cols-4">
          <select
            aria-label="合并标签类型"
            value={mergeType}
            onChange={(event) => setMergeType(event.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
          >
            {TAG_TYPES.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>
          <input
            aria-label="来源值"
            value={sourceValues}
            onChange={(event) => setSourceValues(event.target.value)}
            placeholder="来源值，逗号分隔"
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
          />
          <input
            aria-label="目标值"
            value={targetValue}
            onChange={(event) => setTargetValue(event.target.value)}
            placeholder="目标值"
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
          />
          <button
            type="submit"
            disabled={pending}
            className="rounded-lg bg-slate-900 px-3 py-2 text-sm font-medium text-white disabled:opacity-50"
          >
            合并
          </button>
        </form>
      </section>

      <section className="space-y-3" data-testid="tag-list">
        {items.length === 0 ? (
          <p
            data-testid="tag-empty"
            className="rounded-2xl border border-dashed border-slate-300 bg-white px-4 py-8 text-center text-sm text-slate-500"
          >
            当前筛选下暂无标签；可先运行 CLI `tags extract` 抽取待审核标签。
          </p>
        ) : (
          items.map((item) => (
            <article
              key={item.id}
              data-testid="tag-item"
              className="rounded-2xl border border-slate-200 bg-white p-4"
            >
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-700">
                  {item.tag_label}
                </span>
                <span className="text-sm font-semibold text-slate-900">{item.value}</span>
                <span className="text-xs text-slate-500">
                  {item.confidence} · {item.method} · #{item.id}
                </span>
              </div>
              <p className="mt-2 text-sm leading-relaxed text-slate-700">“{item.quote_60}”</p>
              <p className="mt-1 text-xs text-slate-500">
                证据 #{item.evidence_id} · {item.product_name} · {item.rating ?? "—"} 星 ·{" "}
                {item.review_date}
              </p>
              <p className="mt-1 break-words text-xs text-slate-500">
                摘要：{item.summary_60}
              </p>
              {item.status === "pending" ? (
                <div className="mt-3 flex flex-wrap gap-2">
                  <button
                    type="button"
                    data-testid={`tag-approve-${item.id}`}
                    disabled={pending}
                    onClick={() => void review(item.id, "approved")}
                    className="rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
                  >
                    批准
                  </button>
                  <button
                    type="button"
                    data-testid={`tag-reject-${item.id}`}
                    disabled={pending}
                    onClick={() => void review(item.id, "rejected")}
                    className="rounded-lg border border-rose-300 px-3 py-1.5 text-sm font-medium text-rose-700 disabled:opacity-50"
                  >
                    拒绝
                  </button>
                </div>
              ) : (
                <p className="mt-2 text-xs text-slate-500">
                  状态：{item.status === "approved" ? "已批准" : "已拒绝"}
                </p>
              )}
            </article>
          ))
        )}
      </section>
    </div>
  );
}
