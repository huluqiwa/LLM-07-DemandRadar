/**
 * 浏览器端鉴权请求辅助（DR-042 / TD-083）：受保护请求遇到 401 时自动刷新一次并重试。
 * 刷新失败保留原 401 响应，由调用方决定引导登录；所有请求都走同源 Cookie。
 */

let refreshInFlight: Promise<boolean> | null = null;

/** 同一页面并发 401 时共享一次刷新请求（刷新令牌轮换，重复并发刷新只有一个能成功）。 */
export function refreshSession(): Promise<boolean> {
  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      try {
        const resp = await fetch("/api/auth/refresh", {
          method: "POST",
          credentials: "same-origin",
          cache: "no-store",
        });
        return resp.ok;
      } catch {
        return false;
      }
    })().finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight;
}

/** 带自动刷新重试的 fetch：401 → POST /api/auth/refresh → 成功则重试原请求一次。 */
export async function authFetch(
  input: RequestInfo | URL,
  init?: RequestInit,
): Promise<Response> {
  const options: RequestInit = {
    ...init,
    credentials: "same-origin",
    cache: "no-store",
  };
  const first = await fetch(input, options);
  if (first.status !== 401) {
    return first;
  }
  // 只有登录态失效（unauthorized）才刷新；密码错误等业务 401（invalid_credentials）直接返回
  let code: unknown = null;
  try {
    const body = (await first.clone().json()) as { code?: unknown };
    code = body.code;
  } catch {
    code = null;
  }
  if (code !== "unauthorized") {
    return first;
  }
  const refreshed = await refreshSession();
  if (!refreshed) {
    return first;
  }
  return fetch(input, options);
}

/** 当前页面路径（站内相对地址），作为登录后的返回目标。 */
export function currentPagePath(pathname: string, search: string): string {
  const raw = `${pathname}${search}`;
  return raw.startsWith("/") && !raw.startsWith("//") ? raw : "/";
}

/** 构造登录页地址（带安全站内 next）。 */
export function loginPath(pathname: string, search: string): string {
  const next = currentPagePath(pathname, search);
  return `/login?next=${encodeURIComponent(next)}`;
}
