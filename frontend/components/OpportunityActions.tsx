"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";

import { authFetch, loginPath } from "@/lib/auth-client";
import { formatShanghaiDate } from "@/lib/date-format";
import type {
  OpportunityExportResponse,
  PublicExportConfig,
  ShareCreateResponse,
  ShareItem,
} from "@/lib/types";

type ApiError = { message?: string };

function errorMessage(payload: unknown, fallback: string): string {
  if (typeof payload === "object" && payload !== null) {
    const message = (payload as ApiError).message;
    if (typeof message === "string" && message.trim()) {
      return message;
    }
  }
  return fallback;
}

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // 继续尝试降级复制
  }
  try {
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "true");
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(textarea);
    return ok;
  } catch {
    return false;
  }
}

/** 机会简报操作条（DR-054）：导出 Markdown/JSON、复制、打印、只读分享链接。 */
export function OpportunityActions({ clusterId }: { clusterId: number }) {
  const router = useRouter();
  const [target, setTarget] = useState<HTMLElement | null>(null);
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [shareUrl, setShareUrl] = useState<string | null>(null);
  const [createdShareId, setCreatedShareId] = useState<number | null>(null);
  const [shares, setShares] = useState<ShareItem[]>([]);
  const [expiresDays, setExpiresDays] = useState("");
  const [exportConfig, setExportConfig] = useState<PublicExportConfig | null>(null);
  const [configState, setConfigState] = useState<"loading" | "ready" | "error">("loading");

  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      setTarget(document.querySelector<HTMLElement>("[data-opportunity-actions-slot]"));
    });
    return () => cancelAnimationFrame(frame);
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const resp = await fetch("/api/export-config", { cache: "no-store" });
        if (cancelled) {
          return;
        }
        if (!resp.ok) {
          setConfigState("error");
          return;
        }
        const cfg = (await resp.json()) as PublicExportConfig;
        if (
          !cancelled &&
          typeof cfg.enabled === "boolean" &&
          Array.isArray(cfg.share_option_days) &&
          typeof cfg.share_ttl_days === "number"
        ) {
          setExportConfig(cfg);
          setExpiresDays(String(cfg.share_ttl_days));
          setConfigState("ready");
        } else if (!cancelled) {
          setConfigState("error");
        }
      } catch {
        if (!cancelled) {
          setConfigState("error");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (configState !== "ready" || exportConfig === null || !exportConfig.enabled) {
      return;
    }
    let cancelled = false;
    (async () => {
      try {
        const resp = await authFetch(
          `/api/opportunity-shares?cluster_id=${encodeURIComponent(String(clusterId))}`,
          { method: "GET" },
        );
        if (!resp.ok || cancelled) {
          return;
        }
        const body = (await resp.json()) as { items?: ShareItem[] };
        if (Array.isArray(body.items)) {
          setShares(body.items);
        }
      } catch {
        // 列表读取失败不阻塞导出操作
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [clusterId, configState, exportConfig]);

  function handleUnauthorized(resp: Response): boolean {
    if (resp.status === 401) {
      router.replace(loginPath(window.location.pathname, window.location.search));
      return true;
    }
    return false;
  }

  async function requestExport(format: "markdown" | "json"): Promise<OpportunityExportResponse | null> {
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      const resp = await authFetch("/api/opportunity-exports", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cluster_id: clusterId, format }),
      });
      if (handleUnauthorized(resp)) {
        return null;
      }
      let payload: unknown = {};
      try {
        payload = await resp.json();
      } catch {
        payload = {};
      }
      if (!resp.ok) {
        setError(errorMessage(payload, "导出失败，请稍后重试"));
        return null;
      }
      return payload as OpportunityExportResponse;
    } catch {
      setError("网络异常，请稍后重试");
      return null;
    } finally {
      setPending(false);
    }
  }

  async function download(format: "markdown" | "json"): Promise<void> {
    const result = await requestExport(format);
    if (!result) {
      return;
    }
    try {
      const blob = new Blob([result.content], { type: result.content_type });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = result.filename;
      document.body.appendChild(anchor);
      anchor.click();
      document.body.removeChild(anchor);
      URL.revokeObjectURL(url);
      setMessage(format === "markdown" ? "已导出 Markdown" : "已导出 JSON");
    } catch {
      setError("下载失败，请稍后重试");
    }
  }

  async function copyMarkdown(): Promise<void> {
    const result = await requestExport("markdown");
    if (!result) {
      return;
    }
    const ok = await copyText(result.content);
    if (ok) {
      setMessage("已复制 Markdown，可直接粘贴到飞书/Notion");
    } else {
      setError("复制失败，请使用导出 Markdown 下载后复制");
    }
  }

  async function loadShares(): Promise<void> {
    try {
      const resp = await authFetch(
        `/api/opportunity-shares?cluster_id=${encodeURIComponent(String(clusterId))}`,
        { method: "GET" },
      );
      if (!resp.ok) {
        return;
      }
      const body = (await resp.json()) as { items?: ShareItem[] };
      if (Array.isArray(body.items)) {
        setShares(body.items);
      }
    } catch {
      // 忽略列表刷新失败
    }
  }

  async function createShare(): Promise<void> {
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      const resp = await authFetch("/api/opportunity-shares", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          cluster_id: clusterId,
          expires_days: Number(expiresDays),
        }),
      });
      if (handleUnauthorized(resp)) {
        return;
      }
      let payload: unknown = {};
      try {
        payload = await resp.json();
      } catch {
        payload = {};
      }
      if (!resp.ok) {
        setError(errorMessage(payload, "生成分享链接失败，请稍后重试"));
        return;
      }
      const data = payload as ShareCreateResponse;
      setShareUrl(`${window.location.origin}${data.path}`);
      setCreatedShareId(data.id);
      setMessage(`分享链接已生成（有效期至 ${formatShanghaiDate(data.expires_at)}）`);
      await loadShares();
    } catch {
      setError("网络异常，请稍后重试");
    } finally {
      setPending(false);
    }
  }

  async function revokeShare(id: number): Promise<void> {
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      const resp = await authFetch(`/api/opportunity-shares/${id}`, { method: "DELETE" });
      if (handleUnauthorized(resp)) {
        return;
      }
      if (!resp.ok) {
        setError("撤销失败，请稍后重试");
        return;
      }
      if (id === createdShareId) {
        setShareUrl(null);
        setCreatedShareId(null);
      }
      setMessage("分享链接已撤销");
      await loadShares();
    } catch {
      setError("网络异常，请稍后重试");
    } finally {
      setPending(false);
    }
  }

  async function copyShareUrl(): Promise<void> {
    if (!shareUrl) {
      return;
    }
    const ok = await copyText(shareUrl);
    if (ok) {
      setMessage("已复制分享链接");
    } else {
      setError("复制失败，请手动复制链接");
    }
  }

  if (!target) {
    return null;
  }

  if (configState === "error") {
    return createPortal(
      <div data-testid="opportunity-actions" className="space-y-2">
        <p data-testid="opportunity-actions-unavailable" className="text-xs text-amber-800">
          导出与分享配置暂时不可用，请稍后重试
        </p>
      </div>,
      target,
    );
  }
  if (configState === "loading" || exportConfig === null) {
    return null;
  }
  if (!exportConfig.enabled) {
    return createPortal(
      <div data-testid="opportunity-actions" className="space-y-2">
        <p data-testid="opportunity-actions-disabled" className="text-xs text-slate-500">
          导出与分享暂未开放
        </p>
      </div>,
      target,
    );
  }

  const optionDays = Array.from(
    new Set([...exportConfig.share_option_days, exportConfig.share_ttl_days]),
  ).sort((a, b) => a - b);
  const printHref = `/opportunity/${clusterId}/print`;

  return createPortal(
    <div data-testid="opportunity-actions" className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          data-testid="opportunity-export-markdown"
          disabled={pending}
          onClick={() => void download("markdown")}
          className="inline-flex min-h-9 items-center rounded-lg bg-slate-900 px-3 text-xs font-medium text-white transition hover:bg-slate-700 disabled:opacity-50"
        >
          导出 Markdown
        </button>
        <button
          type="button"
          data-testid="opportunity-export-json"
          disabled={pending}
          onClick={() => void download("json")}
          className="inline-flex min-h-9 items-center rounded-lg border border-slate-300 bg-white px-3 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
        >
          导出 JSON
        </button>
        <button
          type="button"
          data-testid="opportunity-copy-markdown"
          disabled={pending}
          onClick={() => void copyMarkdown()}
          className="inline-flex min-h-9 items-center rounded-lg border border-slate-300 bg-white px-3 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
        >
          复制 Markdown
        </button>
        <a
          data-testid="opportunity-print-link"
          href={printHref}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex min-h-9 items-center rounded-lg border border-slate-300 bg-white px-3 text-xs font-medium text-slate-700 transition hover:bg-slate-50"
        >
          打印 / 存为 PDF
        </a>
      </div>

      <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
        <div className="flex flex-wrap items-center gap-2">
          <label className="text-xs font-medium text-slate-600" htmlFor="share-expires-days">
            分享有效期
          </label>
          <select
            id="share-expires-days"
            data-testid="opportunity-share-expires"
            value={expiresDays}
            onChange={(event) => setExpiresDays(event.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800"
          >
            {optionDays.map((days) => (
              <option key={days} value={String(days)}>
                {days} 天
              </option>
            ))}
          </select>
          <button
            type="button"
            data-testid="opportunity-create-share"
            disabled={pending}
            onClick={() => void createShare()}
            className="inline-flex min-h-8 items-center rounded-lg border border-slate-300 bg-white px-3 text-xs font-medium text-slate-700 transition hover:bg-slate-100 disabled:opacity-50"
          >
            生成只读分享链接
          </button>
          <span className="text-xs text-slate-500">分享链接只显示一次；遗失可撤销后重新生成</span>
        </div>
        {shareUrl ? (
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <input
              readOnly
              data-testid="opportunity-share-url"
              value={shareUrl}
              aria-label="只读分享链接"
              className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800"
            />
            <button
              type="button"
              data-testid="opportunity-share-copy"
              onClick={() => void copyShareUrl()}
              className="inline-flex min-h-8 items-center rounded-lg bg-slate-900 px-3 text-xs font-medium text-white"
            >
              复制链接
            </button>
          </div>
        ) : null}
        {shares.length > 0 ? (
          <ul data-testid="opportunity-share-list" className="mt-2 space-y-1">
            {shares.map((item) => (
              <li
                key={item.id}
                className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600"
              >
                <span>
                  #{item.id} · 有效期至 {formatShanghaiDate(item.expires_at)}
                  {item.active
                    ? " · 有效"
                    : item.revoked_at
                      ? " · 已撤销"
                      : !item.cluster_visible
                        ? " · 簇未发布"
                        : " · 已过期"}
                </span>
                {item.active ? (
                  <button
                    type="button"
                    data-testid={`opportunity-share-revoke-${item.id}`}
                    disabled={pending}
                    onClick={() => void revokeShare(item.id)}
                    className="rounded border border-rose-300 px-2 py-0.5 text-rose-700 disabled:opacity-50"
                  >
                    撤销
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        ) : null}
      </div>

      {message ? (
        <p role="status" data-testid="opportunity-action-message" className="text-xs text-emerald-700">
          {message}
        </p>
      ) : null}
      {error ? (
        <p role="alert" data-testid="opportunity-action-error" className="text-xs text-rose-700">
          {error}
        </p>
      ) : null}
    </div>,
    target,
  );
}
