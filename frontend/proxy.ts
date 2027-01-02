/**
 * Next 16 Proxy（原 middleware）：/admin 的 SSR 登录态刷新（DR-042 / TD-083）。
 * access 过期但 refresh Cookie 仍有效时，调内部刷新并把新 Set-Cookie 回写浏览器，
 * 再重定向回原 /admin 地址；其他情况交给页面自身处理（跳登录或显示降级）。
 */

import { NextResponse, type NextRequest } from "next/server";

const API_BASE =
  process.env.API_INTERNAL_BASE ??
  process.env.NEXT_PUBLIC_API_BASE ??
  "http://127.0.0.1:8000";

function timeoutMs(): number {
  const raw = Number(process.env.API_FETCH_TIMEOUT_MS ?? "3000");
  return Number.isFinite(raw) && raw > 0 ? raw : 3000;
}

function cookieHeaderOf(request: NextRequest): string {
  return request.cookies
    .getAll()
    .map((item) => `${item.name}=${item.value}`)
    .join("; ");
}

function publicOrigin(request: NextRequest): string {
  const host = request.headers.get("x-forwarded-host") ?? request.headers.get("host");
  const forwardedProto = request.headers.get("x-forwarded-proto");
  const proto =
    forwardedProto?.split(",")[0]?.trim() || new URL(request.url).protocol.replace(":", "");
  return host ? `${proto}://${host}` : new URL(request.url).origin;
}

function refreshRedirect(request: NextRequest): NextResponse {
  // refresh Cookie 的 Path=/api/auth，/admin 与 /account 请求不会携带它；
  // 跳到同源 /api/auth/session-refresh 完成刷新与回写 Cookie，再跳回原地址。
  const refreshUrl = new URL("/api/auth/session-refresh", publicOrigin(request));
  refreshUrl.searchParams.set("next", `${request.nextUrl.pathname}${request.nextUrl.search}`);
  return NextResponse.redirect(refreshUrl);
}

export async function proxy(request: NextRequest): Promise<NextResponse> {
  const alreadyRefreshed = request.nextUrl.searchParams.get("auth_refreshed") === "1";
  const cookieHeader = cookieHeaderOf(request);
  if (!cookieHeader) {
    // access Cookie 过期后浏览器会删除它，此时 /admin 请求可能一个 Cookie 都没有；
    // 仍要交给 session-refresh（它位于 /api/auth 下，能收到 refresh Cookie）判断能否续期。
    return alreadyRefreshed ? NextResponse.next() : refreshRedirect(request);
  }
  const headers: Record<string, string> = { Accept: "application/json", Cookie: cookieHeader };
  try {
    const me = await fetch(`${API_BASE}/api/auth/me`, {
      cache: "no-store",
      headers,
      signal: AbortSignal.timeout(timeoutMs()),
    });
    if (me.ok || me.status !== 401) {
      return NextResponse.next();
    }
    if (alreadyRefreshed) {
      return NextResponse.next();
    }
    return refreshRedirect(request);
  } catch {
    return NextResponse.next();
  }
}

export const config = {
  matcher: [
    "/admin",
    "/admin/:path*",
    "/account",
    "/account/:path*",
    "/opportunity/:id/print",
  ],
};
