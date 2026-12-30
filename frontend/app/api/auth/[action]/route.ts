import { randomUUID } from "node:crypto";

import { NextResponse } from "next/server";

import {
  AUTH_POST_ACTIONS,
  JSON_MEDIA_TYPE,
  authBodyLimit,
  authRequestTimeoutMs,
  isAllowedAuthAction,
  isBodylessPostAction,
  isSameOriginRequest,
  mediaTypeOf,
  readBodyWithin,
} from "@/lib/auth-proxy";

const API_BASE =
  process.env.API_INTERNAL_BASE ??
  process.env.NEXT_PUBLIC_API_BASE ??
  "http://127.0.0.1:8000";

function reject(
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

function relayHeaders(upstream: Response): Headers {
  const headers = new Headers();
  headers.set("Content-Type", upstream.headers.get("content-type") ?? "application/json");
  headers.set("Cache-Control", "no-store");
  const retryAfter = upstream.headers.get("retry-after");
  if (retryAfter !== null) {
    headers.set("Retry-After", retryAfter);
  }
  const traceId = upstream.headers.get("x-trace-id");
  if (traceId !== null) {
    headers.set("X-Trace-Id", traceId);
  }
  // getSetCookie 在 Node 22/undici 可用；逐个 append 以保留多个 Set-Cookie
  const setCookies =
    typeof upstream.headers.getSetCookie === "function" ? upstream.headers.getSetCookie() : [];
  for (const cookie of setCookies) {
    headers.append("Set-Cookie", cookie);
  }
  return headers;
}

async function forward(
  request: Request,
  action: string,
  options: { method: "GET" | "POST"; body?: string },
): Promise<NextResponse> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.method === "POST" && options.body !== undefined) {
    headers["Content-Type"] = JSON_MEDIA_TYPE;
  }
  const cookie = request.headers.get("cookie");
  if (cookie) {
    headers["Cookie"] = cookie;
  }
  try {
    const upstream = await fetch(`${API_BASE}/api/auth/${action}`, {
      method: options.method,
      headers,
      body: options.body,
      cache: "no-store",
      signal: AbortSignal.timeout(authRequestTimeoutMs()),
    });
    const text = await upstream.text();
    // 204/304 等状态不允许带响应体，必须传 null，否则 Response 构造抛错变成 502
    const body = upstream.status === 204 || upstream.status === 304 ? null : text;
    return new NextResponse(body, {
      status: upstream.status,
      headers: relayHeaders(upstream),
    });
  } catch (err) {
    console.error(`[auth] api error=${err instanceof Error ? err.name : "unknown"}`);
    return reject(request, 502, "auth_unavailable", "服务暂时不可用，请稍后重试");
  }
}

/** 读取动态路由里的 action 名（Next 16 的 params 是 Promise）。 */
async function actionFrom(context: { params: Promise<{ action: string }> }): Promise<string> {
  const { action } = await context.params;
  return action;
}

export async function GET(
  request: Request,
  context: { params: Promise<{ action: string }> },
): Promise<NextResponse> {
  const action = await actionFrom(context);
  if (!isAllowedAuthAction(action)) {
    return reject(request, 404, "not_found", "接口不存在");
  }
  if (action !== "me") {
    return reject(request, 405, "method_not_allowed", "请求方法不允许");
  }
  return forward(request, action, { method: "GET" });
}

export async function POST(
  request: Request,
  context: { params: Promise<{ action: string }> },
): Promise<NextResponse> {
  const action = await actionFrom(context);
  if (!isAllowedAuthAction(action)) {
    return reject(request, 404, "not_found", "接口不存在");
  }
  if (!AUTH_POST_ACTIONS.includes(action)) {
    return reject(request, 405, "method_not_allowed", "请求方法不允许");
  }
  if (!isSameOriginRequest(request)) {
    return reject(request, 403, "forbidden", "请求来源不被允许");
  }
  const mediaType = mediaTypeOf(request);
  const bodyless = isBodylessPostAction(action);
  // refresh/logout 按契约无 body：允许空 body 且不带 Content-Type；其余 POST 必须是 JSON
  if (mediaType !== JSON_MEDIA_TYPE && !(bodyless && mediaType === "")) {
    return reject(request, 415, "unsupported_media_type", "请求必须使用 JSON 格式");
  }
  let raw: string | null;
  try {
    raw = await readBodyWithin(request, authBodyLimit());
  } catch (err) {
    console.error(`[auth] body read error=${err instanceof Error ? err.name : "unknown"}`);
    return reject(request, 400, "invalid_request", "请求内容无法读取");
  }
  if (raw === null) {
    return reject(request, 413, "payload_too_large", "请求内容过大");
  }
  if (bodyless && raw === "") {
    return forward(request, action, { method: "POST" });
  }
  if (raw === "") {
    return reject(request, 422, "invalid_request", "请求参数不合法");
  }
  try {
    JSON.parse(raw);
  } catch {
    return reject(request, 422, "invalid_request", "请求参数不合法");
  }
  return forward(request, action, { method: "POST", body: raw });
}
