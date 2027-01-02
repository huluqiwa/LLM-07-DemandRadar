/**
 * /admin SSR 续期入口（DR-042 / TD-083）：
 * refresh Cookie 的 Path=/api/auth，浏览器不会把它发给 /admin；由 Proxy 在 access 过期时
 * 跳到这里完成刷新、回写 Set-Cookie 后再跳回原 /admin 地址。
 */

import { randomUUID } from "node:crypto";

import { NextResponse } from "next/server";

import { isSameOriginRequest, safeNextPath } from "@/lib/auth-proxy";

const API_BASE =
  process.env.API_INTERNAL_BASE ??
  process.env.NEXT_PUBLIC_API_BASE ??
  "http://127.0.0.1:8000";

function timeoutMs(): number {
  const raw = Number(process.env.API_FETCH_TIMEOUT_MS ?? "3000");
  return Number.isFinite(raw) && raw > 0 ? raw : 3000;
}

function safeTarget(rawNext: string | null): string {
  const next = safeNextPath(rawNext);
  if (/^\/(?:admin|account)(?:[/?#]|$)/.test(next)) {
    return next;
  }
  if (/^\/opportunity\/[1-9]\d*\/print(?:[?#]|$)/.test(next)) {
    return next;
  }
  return "/admin";
}

function publicOrigin(request: Request): string {
  const host = request.headers.get("x-forwarded-host") ?? request.headers.get("host");
  const forwardedProto = request.headers.get("x-forwarded-proto");
  const proto = forwardedProto?.split(",")[0]?.trim() || new URL(request.url).protocol.replace(":", "");
  return host ? `${proto}://${host}` : new URL(request.url).origin;
}

function loginRedirect(origin: string, next: string): URL {
  const url = new URL("/login", origin);
  url.searchParams.set("next", next);
  return url;
}

function appendSetCookies(response: NextResponse, upstream: Response): void {
  const cookies =
    typeof upstream.headers.getSetCookie === "function" ? upstream.headers.getSetCookie() : [];
  for (const cookie of cookies) {
    response.headers.append("Set-Cookie", cookie);
  }
}

export async function GET(request: Request): Promise<NextResponse> {
  if (!isSameOriginRequest(request)) {
    const traceId = request.headers.get("x-trace-id")?.trim() || randomUUID();
    return NextResponse.json(
      { code: "forbidden", message: "请求来源不被允许", trace_id: traceId },
      { status: 403, headers: { "X-Trace-Id": traceId, "Cache-Control": "no-store" } },
    );
  }
  const url = new URL(request.url);
  const next = safeTarget(url.searchParams.get("next"));
  const cookie = request.headers.get("cookie");
  const headers: Record<string, string> = { Accept: "application/json" };
  if (cookie) {
    headers.Cookie = cookie;
  }
  try {
    const upstream = await fetch(`${API_BASE}/api/auth/refresh`, {
      method: "POST",
      cache: "no-store",
      headers,
      signal: AbortSignal.timeout(timeoutMs()),
    });
    const origin = publicOrigin(request);
    let response: NextResponse;
    if (upstream.ok) {
      const destination = new URL(next, origin);
      destination.searchParams.set("auth_refreshed", "1");
      response = NextResponse.redirect(destination);
    } else {
      response = NextResponse.redirect(loginRedirect(origin, next));
    }
    response.headers.set("Cache-Control", "no-store");
    appendSetCookies(response, upstream);
    return response;
  } catch {
    return NextResponse.redirect(loginRedirect(publicOrigin(request), next));
  }
}
