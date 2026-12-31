/**
 * 鉴权代理的纯函数与入站校验（DR-041，供 /api/auth/[...action] 路由与单测共用）。
 *
 * 防的是“跨站冒用页面身份”（CSRF），不是身份校验本身：
 * - 浏览器带 sec-fetch-site 时只接受 same-origin / none；
 * - 带 Origin 时主机必须与访问主机一致（忽略大小写，经反向代理时用 x-forwarded-host）；
 * - 只接受 JSON 请求体并限制体积，读取中断/非法 UTF-8 按 400 处理。
 */

export const AUTH_ACTIONS = ["login", "logout", "refresh", "me", "register"] as const;
export type AuthAction = (typeof AUTH_ACTIONS)[number];
export const AUTH_POST_ACTIONS: readonly AuthAction[] = ["login", "logout", "refresh", "register"];
/** 契约上无请求体的 POST 动作（代理允许空 body / 不带 Content-Type）。 */
export const AUTH_BODYLESS_POST_ACTIONS: readonly AuthAction[] = ["logout", "refresh"];

const DEFAULT_TIMEOUT_MS = 3000;
const DEFAULT_MAX_BODY_BYTES = 4096;
const ALLOWED_FETCH_SITES = new Set(["same-origin", "none"]);
const JSON_MEDIA_TYPE = "application/json";

/** 当前动作是否在允许名单内。 */
export function isAllowedAuthAction(value: string): value is AuthAction {
  return (AUTH_ACTIONS as readonly string[]).includes(value);
}

/** POST 动作是否按契约不需要请求体（refresh/logout）。 */
export function isBodylessPostAction(value: AuthAction): boolean {
  return AUTH_BODYLESS_POST_ACTIONS.includes(value);
}

/** 调内部 API 的超时毫秒数；未配置、空串、非正数或非法值回落 3000。 */
export function authRequestTimeoutMs(): number {
  const rawValue = process.env.API_FETCH_TIMEOUT_MS;
  if (rawValue === undefined || rawValue.trim() === "") {
    return DEFAULT_TIMEOUT_MS;
  }
  const raw = Number(rawValue);
  return Number.isFinite(raw) && raw > 0 ? raw : DEFAULT_TIMEOUT_MS;
}

/** 登录/注册代理的请求体上限（字节）；空串/非法回落 4096。 */
export function authBodyLimit(): number {
  const rawValue = process.env.AUTH_MAX_BODY_BYTES;
  if (rawValue === undefined || rawValue.trim() === "") {
    return DEFAULT_MAX_BODY_BYTES;
  }
  const raw = Number(rawValue);
  return Number.isInteger(raw) && raw > 0 ? raw : DEFAULT_MAX_BODY_BYTES;
}

/** 后台管理代理的请求体上限（字节）；默认 1 MiB，兼容词表全量草稿试跑（DR-044）与字段上限的中文 JSON 载荷。 */
export function adminBodyLimit(): number {
  const rawValue = process.env.ADMIN_MAX_BODY_BYTES;
  if (rawValue === undefined || rawValue.trim() === "") {
    return 1048576;
  }
  const raw = Number(rawValue);
  return Number.isInteger(raw) && raw > 0 ? raw : 1048576;
}

/**
 * 登录后跳转目标只允许站内绝对路径：以单个 `/` 开头，不含反斜杠/控制字符，
 * 解析后仍是本站（防 `//evil.com`、`https://evil.com`、`javascript:` 等开放跳转）。
 */
export function safeNextPath(raw: string | null | undefined): string {
  if (!raw) {
    return "/";
  }
  if (!raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\")) {
    return "/";
  }
  if ([...raw].some((ch) => ch.charCodeAt(0) < 0x20 || ch.charCodeAt(0) === 0x7f)) {
    return "/";
  }
  try {
    const resolved = new URL(raw, "http://demand-radar.local");
    if (resolved.origin !== "http://demand-radar.local") {
      return "/";
    }
  } catch {
    return "/";
  }
  return raw;
}

/** 请求是否由本站页面发起（规则见文件头注释）。 */
export function isSameOriginRequest(request: Request): boolean {
  const site = request.headers.get("sec-fetch-site");
  if (site !== null && !ALLOWED_FETCH_SITES.has(site)) {
    return false;
  }
  const origin = request.headers.get("origin");
  if (origin === null) {
    return true;
  }
  const hosts = ["x-forwarded-host", "host"]
    .flatMap((name) => (request.headers.get(name) ?? "").split(","))
    .map((host) => host.trim().toLowerCase())
    .filter((host) => host.length > 0);
  if (hosts.length === 0) {
    return false;
  }
  try {
    return hosts.includes(new URL(origin).host.toLowerCase());
  } catch {
    return false;
  }
}

/** 取 Content-Type 的媒体类型部分（去参数、小写）。 */
export function mediaTypeOf(request: Request): string {
  return (request.headers.get("content-type") ?? "").split(";")[0].trim().toLowerCase();
}

export { JSON_MEDIA_TYPE };

/**
 * 边读边限流：超过上限立即取消读取并返回 null；声明超限的直接返回 null。
 * 严格 UTF-8 解码，非法字节抛错（由调用方按 400 处理）。
 */
export async function readBodyWithin(request: Request, limit: number): Promise<string | null> {
  const declared = Number(request.headers.get("content-length") ?? "0");
  if (Number.isFinite(declared) && declared > limit) {
    return null;
  }
  if (!request.body) {
    return "";
  }
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let received = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    received += value.byteLength;
    if (received > limit) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(received);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
}
