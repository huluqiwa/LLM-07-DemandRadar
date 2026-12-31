/**
 * 收藏/反馈/删除用户 同源代理的公共校验与转发（DR-042）。
 * 复用 auth-proxy 的同源、JSON、体积与严格 UTF-8 读取，统一错误体带 trace_id。
 */

import { randomUUID } from "node:crypto";

import { NextResponse } from "next/server";

import {
  JSON_MEDIA_TYPE,
  authBodyLimit,
  authRequestTimeoutMs,
  isSameOriginRequest,
  mediaTypeOf,
  readBodyWithin,
} from "@/lib/auth-proxy";

const API_BASE =
  process.env.API_INTERNAL_BASE ??
  process.env.NEXT_PUBLIC_API_BASE ??
  "http://127.0.0.1:8000";

export function rejectJson(
  request: Request,
  status: number,
  code: string,
  message: string,
): NextResponse {
  const traceId = request.headers.get("x-trace-id")?.trim() || randomUUID();
  return NextResponse.json(
    { code, message, trace_id: traceId },
    { status, headers: { "X-Trace-Id": traceId, "Cache-Control": "no-store" } },
  );
}

/** 校验同源（只对写请求）并返回错误响应；通过返回 null。 */
export function requireSameOrigin(request: Request): NextResponse | null {
  if (!isSameOriginRequest(request)) {
    return rejectJson(request, 403, "forbidden", "请求来源不被允许");
  }
  return null;
}

/** 校验 JSON POST/DELETE 入站请求体；成功返回原始 JSON 文本。 */
export async function readJsonRequest(
  request: Request,
  limit: number = authBodyLimit(),
): Promise<{ ok: true; raw: string } | { ok: false; response: NextResponse }> {
  if (mediaTypeOf(request) !== JSON_MEDIA_TYPE) {
    return {
      ok: false,
      response: rejectJson(request, 415, "unsupported_media_type", "请求必须使用 JSON 格式"),
    };
  }
  let raw: string | null;
  try {
    raw = await readBodyWithin(request, limit);
  } catch (err) {
    console.error(`[engagement] body read error=${err instanceof Error ? err.name : "unknown"}`);
    return {
      ok: false,
      response: rejectJson(request, 400, "invalid_request", "请求内容无法读取"),
    };
  }
  if (raw === null) {
    return {
      ok: false,
      response: rejectJson(request, 413, "payload_too_large", "请求内容过大"),
    };
  }
  try {
    JSON.parse(raw);
  } catch {
    return {
      ok: false,
      response: rejectJson(request, 422, "invalid_request", "请求参数不合法"),
    };
  }
  return { ok: true, raw };
}

function relayHeaders(upstream: Response): Headers {
  const headers = new Headers();
  headers.set("Content-Type", upstream.headers.get("content-type") ?? "application/json");
  headers.set("Cache-Control", "no-store");
  for (const name of ["retry-after", "x-trace-id"]) {
    const value = upstream.headers.get(name);
    if (value !== null) {
      headers.set(name, value);
    }
  }
  const setCookies =
    typeof upstream.headers.getSetCookie === "function" ? upstream.headers.getSetCookie() : [];
  for (const cookie of setCookies) {
    headers.append("Set-Cookie", cookie);
  }
  return headers;
}

/** 转发到内部 API，透传 Cookie、可选幂等键与所选请求头。 */
export async function forwardToBackend(
  request: Request,
  path: string,
  options: {
    method: "GET" | "POST" | "DELETE" | "PATCH";
    body?: string;
    idempotencyKey?: string | null;
    timeoutMs?: number;
  },
): Promise<NextResponse> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.method !== "GET" && options.body !== undefined) {
    headers["Content-Type"] = JSON_MEDIA_TYPE;
  }
  if (options.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }
  const cookie = request.headers.get("cookie");
  if (cookie) {
    headers.Cookie = cookie;
  }
  try {
    const upstream = await fetch(`${API_BASE}${path}`, {
      method: options.method,
      headers,
      body: options.body,
      cache: "no-store",
      signal: AbortSignal.timeout(options.timeoutMs ?? authRequestTimeoutMs()),
    });
    const text = await upstream.text();
    const body = upstream.status === 204 || upstream.status === 304 ? null : text;
    return new NextResponse(body, { status: upstream.status, headers: relayHeaders(upstream) });
  } catch (err) {
    console.error(`[engagement] api error=${err instanceof Error ? err.name : "unknown"}`);
    return rejectJson(request, 502, "service_unavailable", "服务暂时不可用，请稍后重试");
  }
}
