"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import {
  WatchApiError,
  createWatchKeyword,
  deleteWatchKeyword,
  listWatchKeywords,
  watchLoginHref,
} from "@/lib/watch-keywords";
import type { WatchKeywordItem } from "@/lib/types";

function formatTime(value: string | null): string {
  if (!value) {
    return "尚未检查";
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(parsed);
}

export function WatchKeywordManager() {
  const router = useRouter();
  const [items, setItems] = useState<WatchKeywordItem[]>([]);
  const [maxKeywords, setMaxKeywords] = useState(5);
  const [maxChars, setMaxChars] = useState(30);
  const [loadError, setLoadError] = useState(false);
  const [loading, setLoading] = useState(true);
  const [pending, setPending] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load(): Promise<void> {
    try {
      const data = await listWatchKeywords();
      setItems(data.items);
      setMaxKeywords(data.max_keywords);
      setMaxChars(data.keyword_max_chars);
      setLoadError(false);
      setError(null);
    } catch (err) {
      if (err instanceof WatchApiError && err.status === 401) {
        router.replace(watchLoginHref());
        return;
      }
      setLoadError(true);
      setError(err instanceof Error ? err.message : "监控词暂时不可用");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    const timer = setTimeout(() => void load(), 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (pending) {
      return;
    }
    const value = keyword.trim();
    if (!value) {
      setError("请输入监控词");
      return;
    }
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      const item = await createWatchKeyword(value);
      setKeyword("");
      setMessage(item.status === "disabled" ? "该词已被后台停用" : "已加入监控词");
      await load();
    } catch (err) {
      if (err instanceof WatchApiError && err.status === 401) {
        router.replace(watchLoginHref());
        return;
      }
      setError(err instanceof Error ? err.message : "添加失败，请稍后重试");
    } finally {
      setPending(false);
    }
  }

  async function remove(id: number): Promise<void> {
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      await deleteWatchKeyword(id);
      setMessage("已删除");
      await load();
    } catch (err) {
      if (err instanceof WatchApiError && err.status === 401) {
        router.replace(watchLoginHref());
        return;
      }
      setError(err instanceof Error ? err.message : "删除失败，请稍后重试");
    } finally {
      setPending(false);
    }
  }

  if (loading) {
    return <p className="text-sm text-slate-500">正在读取监控词…</p>;
  }

  if (loadError) {
    return (
      <section
        data-testid="watch-keyword-unavailable"
        className="rounded-2xl border border-amber-200 bg-amber-50 px-6 py-10 text-center"
      >
        <h2 className="text-lg font-semibold text-amber-950">监控词暂时不可用</h2>
        <p className="mt-2 text-sm text-amber-900">
          暂时无法读取监控词，请稍后重试；已有词不会被删除。
        </p>
        <button
          type="button"
          onClick={() => void load()}
          className="mt-4 min-h-10 rounded-lg border border-amber-400/40 px-3 text-sm font-medium text-amber-950"
        >
          重试
        </button>
      </section>
    );
  }

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-cyan-400/25 bg-slate-950/70 p-5 ring-1 ring-cyan-400/15">
        <p className="cyber-eyebrow">WATCH KEYWORDS // DAILY INTENT CHECK</p>
        <h2 className="mt-2 text-xl font-black tracking-tight text-slate-900">监控你关心的词</h2>
        <p className="mt-2 text-sm leading-relaxed text-slate-600">
          每天日批后检查公开联想接口，只做站内命中，不推送；命中是搜索意图信号，不是评论证据或搜索量。
          最多 {maxKeywords} 个词，安全词自动通过，后台可停用恶意词。
        </p>
        <form
          data-testid="watch-keyword-form"
          onSubmit={(event) => void submit(event)}
          className="mt-4 flex flex-col gap-3 sm:flex-row"
        >
          <input
            data-testid="watch-keyword-input"
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            maxLength={maxChars}
            placeholder="例如：记账 广告"
            className="min-h-11 flex-1 rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900 outline-none transition focus:border-cyan-400 focus:ring-2 focus:ring-cyan-400/20"
            aria-label="监控词"
          />
          <button
            data-testid="watch-keyword-submit"
            type="submit"
            disabled={pending || items.length >= maxKeywords}
            className="inline-flex min-h-11 items-center justify-center rounded-lg border border-cyan-400/50 bg-cyan-400/15 px-4 text-sm font-semibold text-cyan-100 transition hover:border-cyan-300 hover:bg-cyan-400/25 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {pending ? "处理中…" : "加入监控"}
          </button>
        </form>
        {message ? (
          <p role="status" className="mt-3 text-sm text-emerald-300">
            {message}
          </p>
        ) : null}
        {error ? (
          <p role="alert" data-testid="watch-keyword-error" className="mt-3 text-sm text-rose-300">
            {error}
          </p>
        ) : null}
      </section>

      {items.length === 0 ? (
        <section
          data-testid="watch-keyword-empty"
          className="rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-10 text-center text-sm text-slate-600"
        >
          还没有监控词。添加一个词后，日批会开始积累公开联想命中。
        </section>
      ) : (
        <section aria-labelledby="watch-list-heading" className="space-y-4">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <h2 id="watch-list-heading" className="text-lg font-semibold text-slate-900">
              已监控 {items.length} / {maxKeywords}
            </h2>
            <span className="font-mono text-[0.62rem] tracking-[0.14em] text-slate-500">
              DAILY CHECK · 站内命中
            </span>
          </div>
          {items.map((item) => (
            <article
              key={item.id}
              data-testid="watch-keyword-item"
              className="rounded-2xl border border-slate-200 bg-white p-5"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-lg font-semibold text-slate-900">{item.keyword}</h3>
                    <span
                      className={
                        item.status === "active"
                          ? "rounded-full border border-emerald-400/30 bg-emerald-400/10 px-2 py-0.5 text-xs text-emerald-200"
                          : "rounded-full border border-rose-400/30 bg-rose-400/10 px-2 py-0.5 text-xs text-rose-200"
                      }
                    >
                      {item.status === "active" ? "监控中" : "已停用"}
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-slate-500">
                    最后检查 {formatTime(item.last_checked_at)} · 命中 {item.hit_count} 条
                  </p>
                  {item.last_error ? (
                    <p className="mt-1 text-xs text-amber-300">最近检查失败：{item.last_error}</p>
                  ) : null}
                </div>
                <button
                  type="button"
                  data-testid="watch-keyword-delete"
                  disabled={pending}
                  onClick={() => void remove(item.id)}
                  className="min-h-9 rounded-lg border border-rose-400/30 px-3 text-xs text-rose-200 transition hover:border-rose-300 hover:bg-rose-400/10 disabled:opacity-50"
                >
                  删除
                </button>
              </div>

              {item.hits.length > 0 ? (
                <ul className="mt-4 space-y-2">
                  {item.hits.map((hit) => (
                    <li key={hit.id}>
                      <Link
                        href={`/search?q=${encodeURIComponent(hit.term)}`}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-700 transition hover:border-cyan-400/40 hover:bg-cyan-400/5"
                      >
                        <span>{hit.term}</span>
                        <span className="font-mono text-xs text-slate-500">
                          {hit.source}
                          {hit.position ? ` #${hit.position}` : ""} · 出现 {hit.seen_count} 次
                        </span>
                      </Link>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-4 text-sm text-slate-500">
                  还没有命中；下次日批检查后会出现在这里。
                </p>
              )}
            </article>
          ))}
        </section>
      )}
    </div>
  );
}
