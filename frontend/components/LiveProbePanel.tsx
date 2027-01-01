"use client";

import Link from "next/link";
import { useState } from "react";

import { OnDemandCollector } from "@/components/OnDemandCollector";
import { authFetch, loginPath } from "@/lib/auth-client";
import type { LiveProbeResponse } from "@/lib/types";

export function LiveProbePanel({ query }: { query: string }) {
  const [result, setResult] = useState<LiveProbeResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [needLogin, setNeedLogin] = useState(false);

  async function run(): Promise<void> {
    if (loading) {
      return;
    }
    setLoading(true);
    setMessage(null);
    setNeedLogin(false);
    try {
      const resp = await authFetch(`/api/live-probe?q=${encodeURIComponent(query)}`, {
        cache: "no-store",
      });
      if (resp.status === 401) {
        setNeedLogin(true);
        return;
      }
      if (resp.status === 429) {
        setMessage("操作过于频繁，请稍后再试");
        return;
      }
      if (!resp.ok) {
        try {
          const body = (await resp.json()) as { message?: unknown };
          setMessage(
            typeof body.message === "string" && body.message
              ? body.message
              : "实时联想暂时不可用，请稍后再试",
          );
        } catch {
          setMessage("实时联想暂时不可用，请稍后再试");
        }
        return;
      }
      setResult((await resp.json()) as LiveProbeResponse);
    } catch {
      setMessage("实时联想暂时不可用，请稍后再试");
    } finally {
      setLoading(false);
    }
  }

  return (
    <section
      data-testid="live-probe-panel"
      className="rounded-2xl border border-cyan-400/25 bg-slate-950/60 p-4 sm:p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="cyber-eyebrow">LIVE PROBE // PUBLIC SUGGEST</p>
          <h2 className="mt-1 text-base font-semibold text-slate-900">本地库没有足够证据？</h2>
          <p className="mt-1 text-xs leading-relaxed text-slate-500">
            实时公开联想，未入库；不是搜索量/市场规模，也不是评论证据。只在你点击后查询。
          </p>
        </div>
        <button
          type="button"
          data-testid="live-probe-button"
          onClick={() => void run()}
          disabled={loading}
          className="inline-flex min-h-10 items-center rounded-lg border border-cyan-400/40 bg-cyan-400/10 px-3 text-sm font-medium text-cyan-100 transition hover:border-cyan-300 hover:bg-cyan-400/20 disabled:opacity-50"
        >
          {loading ? "正在探…" : "实时探一下"}
        </button>
      </div>

      {needLogin ? (
        <p data-testid="live-probe-login" className="mt-3 text-sm text-amber-200">
          实时联想需要登录。{" "}
          <Link
            href={loginPath("/search", `?q=${encodeURIComponent(query)}`)}
            className="underline"
          >
            去登录
          </Link>
        </p>
      ) : null}
      {message ? (
        <p data-testid="live-probe-message" className="mt-3 text-sm text-amber-200">
          {message}
        </p>
      ) : null}
      {result ? (
        <div data-testid="live-probe-result" className="mt-4 space-y-3">
          {result.degraded || result.sources.length === 0 ? (
            <p className="text-sm text-amber-200">实时联想暂不可用或没有新词，稍后再试。</p>
          ) : (
            result.sources.map((source) => (
              <div key={source.source}>
                <p className="font-mono text-[0.62rem] tracking-[0.12em] text-cyan-300/80">
                  {source.label}
                </p>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {source.terms.map((term) => (
                    <Link
                      key={term}
                      href={`/search?q=${encodeURIComponent(term)}`}
                      className="rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-700 transition hover:border-cyan-400/50 hover:text-cyan-200"
                    >
                      {term}
                    </Link>
                  ))}
                </div>
              </div>
            ))
          )}
          <p className="text-[0.68rem] text-slate-500">
            {result.cached ? "来自短缓存" : "刚刚查询"} · 实时结果不写库
          </p>
          <OnDemandCollector query={query} />
        </div>
      ) : null}
    </section>
  );
}
