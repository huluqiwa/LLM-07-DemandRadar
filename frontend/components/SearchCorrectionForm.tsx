"use client";

import { useRef, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import type { SearchProductOption } from "@/lib/types";

type SubmitState =
  | { kind: "idle" }
  | { kind: "pending" }
  | { kind: "success"; message: string }
  | { kind: "error"; message: string };

function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `fallback-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function errorMessageFor(status: number): string {
  if (status === 429) {
    return "提交过于频繁，请稍后再试";
  }
  if (status === 404) {
    return "没有找到所选产品，请重新选择";
  }
  return "提交暂未成功，请稍后重试";
}

/** 低分兜底时的“这其实是某产品”纠错表单：游客可提交，幂等防重复。 */
export function SearchCorrectionForm({
  query,
  options,
}: {
  query: string;
  options: SearchProductOption[];
}) {
  const [selected, setSelected] = useState(options.length > 0 ? String(options[0].id) : "");
  const [state, setState] = useState<SubmitState>({ kind: "idle" });
  const keyRef = useRef<string | null>(null);
  const success = state.kind === "success";

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected) {
      setState({ kind: "error", message: "请先选择一个产品" });
      return;
    }
    if (state.kind === "pending" || success) {
      return;
    }
    if (keyRef.current === null) {
      keyRef.current = newIdempotencyKey();
    }
    setState({ kind: "pending" });
    try {
      const trimmedQuery = Array.from(query.trim()).slice(0, 100).join("");
      const resp = await fetch("/api/search/corrections", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          query: trimmedQuery,
          product_id: Number(selected),
          idempotency_key: keyRef.current,
        }),
      });
      if (resp.ok) {
        setState({ kind: "success", message: "已记录，运营会核实" });
        return;
      }
      setState({ kind: "error", message: errorMessageFor(resp.status) });
    } catch {
      setState({ kind: "error", message: "提交暂未成功，请稍后重试" });
    }
  }

  return (
    <form
      data-testid="search-correction"
      onSubmit={handleSubmit}
      className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
    >
      <h2 className="text-base font-semibold tracking-tight text-slate-900">这其实是某产品</h2>
      <p className="mt-1 text-sm leading-relaxed text-slate-600">
        如果这次搜索其实是在找某个具体产品，可以告诉我们；运营核实后会改进匹配。
      </p>
      <div className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-end">
        <div className="min-w-0 flex-1">
          <label htmlFor="search-correction-product" className="text-xs font-medium text-slate-600">
            选择产品
          </label>
          <select
            id="search-correction-product"
            data-testid="search-correction-select"
            value={selected}
            disabled={options.length === 0 || state.kind === "pending" || success}
            onChange={(event) => {
              setSelected(event.target.value);
              keyRef.current = null;
              setState({ kind: "idle" });
            }}
            className="mt-1 min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900 focus:border-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900/15 disabled:opacity-60"
          >
            {options.length === 0 ? <option value="">暂无可选产品</option> : null}
            {options.map((option) => (
              <option key={option.id} value={String(option.id)}>
                {option.name}
              </option>
            ))}
          </select>
        </div>
        <Button
          type="submit"
          data-testid="search-correction-submit"
          disabled={!selected || state.kind === "pending" || success}
          className="w-full shrink-0 sm:w-auto"
        >
          {state.kind === "pending" ? "提交中…" : success ? "已提交" : "提交纠错"}
        </Button>
      </div>
      {state.kind === "success" ? (
        <p
          role="status"
          data-testid="search-correction-success"
          className="mt-3 text-sm font-medium text-emerald-700"
        >
          {state.message}
        </p>
      ) : null}
      {state.kind === "error" ? (
        <p
          role="alert"
          data-testid="search-correction-error"
          className="mt-3 text-sm font-medium text-rose-700"
        >
          {state.message}
        </p>
      ) : null}
    </form>
  );
}