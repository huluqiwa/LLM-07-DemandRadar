"use client";

import { authFetch, loginPath } from "@/lib/auth-client";
import type {
  WatchKeywordItem,
  WatchKeywordListResponse,
} from "@/lib/types";

export class WatchApiError extends Error {
  status: number;
  code: string;

  constructor(message: string, status: number, code: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function parseError(resp: Response): Promise<WatchApiError> {
  let message = "请求失败，请稍后重试";
  let code = "request_failed";
  try {
    const body: unknown = await resp.json();
    if (typeof body === "object" && body !== null) {
      const record = body as Record<string, unknown>;
      if (typeof record.message === "string" && record.message) {
        message = record.message;
      }
      if (typeof record.code === "string" && record.code) {
        code = record.code;
      }
    }
  } catch {
    // 保留兜底文案
  }
  return new WatchApiError(message, resp.status, code);
}

export async function listWatchKeywords(): Promise<WatchKeywordListResponse> {
  const resp = await authFetch("/api/watch-keywords", { cache: "no-store" });
  if (resp.status === 401) {
    throw new WatchApiError("请先登录", 401, "unauthorized");
  }
  if (!resp.ok) {
    throw await parseError(resp);
  }
  return (await resp.json()) as WatchKeywordListResponse;
}

export async function createWatchKeyword(keyword: string): Promise<WatchKeywordItem> {
  const resp = await authFetch("/api/watch-keywords", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": newIdempotencyKey(),
    },
    body: JSON.stringify({ keyword }),
  });
  if (resp.status === 401) {
    throw new WatchApiError("请先登录", 401, "unauthorized");
  }
  if (!resp.ok) {
    throw await parseError(resp);
  }
  return (await resp.json()) as WatchKeywordItem;
}

export async function deleteWatchKeyword(id: number): Promise<void> {
  const resp = await authFetch(`/api/watch-keywords/${id}`, { method: "DELETE" });
  if (resp.status === 401) {
    throw new WatchApiError("请先登录", 401, "unauthorized");
  }
  if (!resp.ok && resp.status !== 204) {
    throw await parseError(resp);
  }
}

export function watchLoginHref(): string {
  return loginPath("/account/watches", "");
}

function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;
}
