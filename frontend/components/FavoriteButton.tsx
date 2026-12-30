"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { authFetch, loginPath } from "@/lib/auth-client";

/** 需求卡收藏按钮（DR-042）：登录后可收藏/取消；游客点击收到 401 并被引导登录。 */
export function FavoriteButton({ clusterId }: { clusterId: number }) {
  const router = useRouter();
  const [favorited, setFavorited] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const resp = await authFetch("/api/favorites", { method: "GET" });
        if (!resp.ok) {
          return;
        }
        const body = (await resp.json()) as { cluster_ids?: number[] };
        if (!cancelled && Array.isArray(body.cluster_ids)) {
          setFavorited(body.cluster_ids.includes(clusterId));
        }
      } catch {
        // 状态读取失败时按钮保持未收藏，点击仍由服务端幂等兜底
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [clusterId]);

  async function toggle(): Promise<void> {
    if (pending) {
      return;
    }
    setPending(true);
    setError(null);
    try {
      const resp = favorited
        ? await authFetch(`/api/favorites/${clusterId}`, { method: "DELETE" })
        : await authFetch("/api/favorites", {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "Idempotency-Key": crypto.randomUUID(),
            },
            body: JSON.stringify({ cluster_id: clusterId }),
          });
      if (resp.status === 401) {
        router.replace(loginPath(window.location.pathname, window.location.search));
        return;
      }
      if (!resp.ok) {
        setError("操作失败，请稍后重试");
        return;
      }
      setFavorited(!favorited);
    } catch {
      setError("网络异常，请稍后重试");
    } finally {
      setPending(false);
    }
  }

  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <button
        type="button"
        data-testid="favorite-button"
        onClick={() => void toggle()}
        disabled={pending}
        aria-pressed={favorited}
        className={
          favorited
            ? "inline-flex min-h-9 items-center rounded-full border border-amber-300 bg-amber-50 px-3 text-xs font-medium text-amber-900 transition hover:bg-amber-100 disabled:opacity-60"
            : "inline-flex min-h-9 items-center rounded-full border border-slate-300 bg-white px-3 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-60"
        }
      >
        {pending ? "处理中…" : favorited ? "★ 已收藏" : "☆ 收藏"}
      </button>
      {error ? (
        <span role="alert" data-testid="favorite-error" className="text-xs text-rose-700">
          {error}
        </span>
      ) : null}
    </span>
  );
}
