"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { authFetch, loginPath } from "@/lib/auth-client";
import type { OnDemandJob } from "@/lib/types";

function statusText(status: OnDemandJob["status"]): string {
  if (status === "queued") return "排队中";
  if (status === "running") return "正在补采";
  if (status === "success") return "补采完成";
  if (status === "partial") return "部分完成";
  return "补采失败";
}

export function OnDemandCollector({ query }: { query: string }) {
  const [job, setJob] = useState<OnDemandJob | null>(null);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [needLogin, setNeedLogin] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const cancelledRef = useRef(false);

  useEffect(() => {
    cancelledRef.current = false;
    return () => {
      cancelledRef.current = true;
      if (timerRef.current) {
        clearTimeout(timerRef.current);
      }
    };
  }, []);

  function schedulePoll(id: number, seconds = 2): void {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
    }
    timerRef.current = setTimeout(() => void poll(id), Math.max(1, seconds) * 1000);
  }

  async function poll(id: number): Promise<void> {
    try {
      const resp = await authFetch(`/api/on-demand-jobs/${id}`, { cache: "no-store" });
      if (cancelledRef.current) {
        return;
      }
      if (resp.status === 401) {
        setNeedLogin(true);
        return;
      }
      if (!resp.ok) {
        setMessage("补采状态暂时不可用");
        return;
      }
      const body = (await resp.json()) as OnDemandJob;
      setJob(body);
      if (body.status === "queued" || body.status === "running") {
        schedulePoll(body.id, body.poll_seconds);
      }
    } catch {
      setMessage("补采状态暂时不可用");
    }
  }

  async function start(): Promise<void> {
    if (loading) {
      return;
    }
    setLoading(true);
    setMessage(null);
    try {
      const resp = await authFetch("/api/on-demand-jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ keyword: query }),
      });
      if (cancelledRef.current) {
        return;
      }
      if (resp.status === 401) {
        setNeedLogin(true);
        return;
      }
      if (resp.status === 429) {
        setMessage("补采次数或排队已满，请稍后再试");
        return;
      }
      if (!resp.ok) {
        setMessage("补采任务创建失败，请稍后再试");
        return;
      }
      const body = (await resp.json()) as OnDemandJob;
      setJob(body);
      schedulePoll(body.id, body.poll_seconds);
    } catch {
      setMessage("补采任务创建失败，请稍后再试");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="mt-4 border-t border-slate-100 pt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-slate-500">
          临时结果，不进榜单证据库；7 天后不再展示。最多 3 个 App、20 条摘要。
        </p>
        <button
          type="button"
          data-testid="on-demand-start"
          onClick={() => void start()}
          disabled={loading}
          className="min-h-10 rounded-lg border border-slate-300 px-3 text-sm font-medium text-slate-700 transition hover:border-cyan-400/50 hover:text-cyan-200 disabled:opacity-50"
        >
          {loading ? "提交中…" : "补采相关 App 评论"}
        </button>
      </div>
      {needLogin ? (
        <p className="mt-2 text-sm text-amber-200">
          请先登录后再补采。{" "}
          <Link href={loginPath("/search", `?q=${encodeURIComponent(query)}`)} className="underline">
            去登录
          </Link>
        </p>
      ) : null}
      {message ? (
        <p role="status" data-testid="on-demand-message" className="mt-2 text-sm text-amber-200">
          {message}
        </p>
      ) : null}
      {job ? (
        <div data-testid="on-demand-job" className="mt-3 space-y-2">
          <p className="text-sm text-slate-600">
            <span className="font-medium text-slate-900">{statusText(job.status)}</span>
            {job.item_count > 0 ? ` · ${job.item_count} 条临时摘要` : ""}
          </p>
          {job.status === "failed" ? (
            <p className="text-sm text-rose-300">补采暂时失败，请稍后再试。</p>
          ) : null}
          {job.status === "success" && job.item_count === 0 ? (
            <p className="text-sm text-slate-500">
              没有公开评论可补采（也可能上游限流，请稍后再试）。
            </p>
          ) : null}
          {job.items.length > 0 ? (
            <ul className="space-y-2">
              {job.items.map((item) => (
                <li key={item.id} className="rounded-lg border border-slate-200 bg-white px-3 py-2">
                  <a
                    href={item.source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="block break-words text-sm text-slate-800 underline underline-offset-2"
                  >
                    {item.summary_60}
                  </a>
                  <p className="mt-1 text-xs text-slate-500">
                    {item.product_name} · {item.rating ?? "—"} 星 · {item.review_date}
                  </p>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
