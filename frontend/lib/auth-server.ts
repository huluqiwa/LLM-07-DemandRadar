/** 服务端读取当前登录用户（供 /admin 等 Server Component 使用）。 */

export type AuthUser = {
  id: number;
  email: string;
  role: "user" | "admin";
};

export type CurrentUserResult =
  | { kind: "ok"; user: AuthUser }
  | { kind: "unauthorized" }
  | { kind: "error" };

const API_BASE =
  process.env.API_INTERNAL_BASE ??
  process.env.NEXT_PUBLIC_API_BASE ??
  "http://127.0.0.1:8000";

function timeoutMs(): number {
  const rawValue = process.env.API_FETCH_TIMEOUT_MS;
  if (rawValue === undefined || rawValue.trim() === "") {
    return 3000;
  }
  const raw = Number(rawValue);
  return Number.isFinite(raw) && raw > 0 ? raw : 3000;
}

function isAuthUser(value: unknown): value is AuthUser {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const user = value as Record<string, unknown>;
  return (
    typeof user.id === "number" &&
    typeof user.email === "string" &&
    (user.role === "user" || user.role === "admin")
  );
}

/** 把 Next 的 cookie 列表拼成发给内部 API 的 Cookie 头。 */
export function buildCookieHeader(
  cookies: ReadonlyArray<{ name: string; value: string }>,
): string {
  return cookies.map((item) => `${item.name}=${item.value}`).join("; ");
}

/** 调内部 `/api/auth/me`：401 视为未登录，网络/结构异常视为服务不可用。 */
export async function fetchCurrentUser(cookieHeader: string): Promise<CurrentUserResult> {
  try {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (cookieHeader) {
      headers.Cookie = cookieHeader;
    }
    const resp = await fetch(`${API_BASE}/api/auth/me`, {
      cache: "no-store",
      headers,
      signal: AbortSignal.timeout(timeoutMs()),
    });
    if (resp.status === 401) {
      return { kind: "unauthorized" };
    }
    if (!resp.ok) {
      return { kind: "error" };
    }
    const body: unknown = await resp.json();
    if (
      typeof body !== "object" ||
      body === null ||
      !isAuthUser((body as Record<string, unknown>).user)
    ) {
      return { kind: "error" };
    }
    return { kind: "ok", user: (body as { user: AuthUser }).user };
  } catch {
    return { kind: "error" };
  }
}
