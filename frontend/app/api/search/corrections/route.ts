import { NextResponse } from "next/server";

const API_BASE =
  process.env.API_INTERNAL_BASE ??
  process.env.NEXT_PUBLIC_API_BASE ??
  "http://127.0.0.1:8000";

/** 调内部 API 的超时毫秒数；未配置、非正数或无法解析时回落到 3000。 */
const DEFAULT_TIMEOUT_MS = 3000;

/** 请求体字节上限的默认值；合法请求远小于它（查询词 ≤100 字、幂等键 ≤64 字）。 */
const DEFAULT_MAX_BODY_BYTES = 2048;

/** 浏览器标注的发起站点：只认同源请求与地址栏直接发起。 */
const ALLOWED_FETCH_SITES = new Set(["same-origin", "none"]);

/** 只转发 JSON 请求体：跨站表单提交发不出这种内容类型，从源头挡掉页面外的刷量。 */
const JSON_MEDIA_TYPE = "application/json";

function requestTimeoutMs(): number {
  const raw = Number(process.env.API_FETCH_TIMEOUT_MS ?? String(DEFAULT_TIMEOUT_MS));
  return Number.isFinite(raw) && raw > 0 ? raw : DEFAULT_TIMEOUT_MS;
}

function maxBodyBytes(): number {
  const raw = Number(process.env.CORRECTION_MAX_BODY_BYTES ?? String(DEFAULT_MAX_BODY_BYTES));
  return Number.isInteger(raw) && raw > 0 ? raw : DEFAULT_MAX_BODY_BYTES;
}

function reject(status: number, code: string, message: string): NextResponse {
  return NextResponse.json({ code, message }, { status });
}

/**
 * 请求是否由本站页面发起：浏览器带 sec-fetch-site 时必须是同源；
 * 带 Origin 时必须与访问主机一致（经反向代理时以 x-forwarded-host 为准）。
 * 两者都不带的请求不是浏览器发出的，不存在跨站冒用页面身份的问题，交给后面的检查。
 *
 * 这项校验防的是“冒用别人浏览器里的页面身份”（跨站请求），不是鉴权：
 * 反向代理可能改写 Host（例如只保留内网地址），而浏览器发出的 Origin 仍是用户访问的主机，
 * 所以 x-forwarded-host 也算合法来源。浏览器发不出自定义的 x-forwarded-host
 * （会触发跨站预检并被拒）；命令行客户端虽然能伪造它，但这类客户端本来就可以不带 Origin 直接提交。
 */
function isSameOriginRequest(request: Request): boolean {
  const site = request.headers.get("sec-fetch-site");
  if (site !== null && !ALLOWED_FETCH_SITES.has(site)) {
    return false;
  }
  const origin = request.headers.get("origin");
  if (origin === null) {
    return true;
  }
  // 主机名不区分大小写：浏览器对 URL 与 Host 头的大小写处理不保证完全一致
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

/**
 * 分段读取请求体，超过上限立即停止读取并返回 null（不把超大请求体整体读进内存）。
 * Content-Length 已声明超限时不读直接拒绝。
 */
async function readBodyWithin(request: Request, limit: number): Promise<string | null> {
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
  // 严格按 UTF-8 解码：非法字节序列直接抛错（页面表单发出的请求体一定是合法 UTF-8），
  // 不让被替换成乱码的内容继续往后端走
  return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
}

/**
 * 搜索纠错代理：浏览器只访问同源 /api/search/corrections，由这里校验后转发到内部 API。
 *
 * 入站检查（命中即在本地拒绝，不转发）：来源必须是本站、内容类型必须是 JSON、请求体不超过上限。
 * 客户端地址：只原样转发放行头 x-forwarded-for——它只有经可信网关写入才有意义，
 * 是否采信由 API 的可信跳数配置决定；不读取 x-real-ip，也不伪造占位地址
 * （否则所有匿名请求会共用同一个限流桶）。
 */
export async function POST(request: Request) {
  if (!isSameOriginRequest(request)) {
    return reject(403, "forbidden", "请求来源不被允许");
  }
  const mediaType = (request.headers.get("content-type") ?? "")
    .split(";")[0]
    .trim()
    .toLowerCase();
  if (mediaType !== JSON_MEDIA_TYPE) {
    return reject(415, "unsupported_media_type", "请求必须使用 JSON 格式");
  }
  let raw: string | null;
  try {
    raw = await readBodyWithin(request, maxBodyBytes());
  } catch (err) {
    // 客户端中途断开、请求体不是合法 UTF-8 等读取失败按请求不合法处理，不让它变成 500；
    // 只记错误名，便于线上区分“对方发坏了”和“我们读代码出了 bug”
    console.error(`[correction] body read error=${err instanceof Error ? err.name : "unknown"}`);
    return reject(400, "invalid_request", "请求内容无法读取");
  }
  if (raw === null) {
    return reject(413, "payload_too_large", "请求内容过大");
  }
  let payload: unknown;
  try {
    payload = JSON.parse(raw);
  } catch {
    return reject(422, "invalid_request", "请求参数不合法");
  }

  const headers: Record<string, string> = {
    "Content-Type": JSON_MEDIA_TYPE,
    Accept: "application/json",
  };
  const forwardedFor = request.headers.get("x-forwarded-for")?.trim();
  if (forwardedFor) {
    headers["x-forwarded-for"] = forwardedFor;
  }

  try {
    const upstream = await fetch(`${API_BASE}/api/search/corrections`, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      cache: "no-store",
      signal: AbortSignal.timeout(requestTimeoutMs()),
    });
    const contentType = upstream.headers.get("content-type") ?? "application/json";
    const text = await upstream.text();
    return new NextResponse(text, {
      status: upstream.status,
      headers: { "Content-Type": contentType, "Cache-Control": "no-store" },
    });
  } catch (err) {
    // 不把内部地址、堆栈等细节写进响应或日志
    console.error(`[correction] api error=${err instanceof Error ? err.name : "unknown"}`);
    return NextResponse.json(
      { code: "search_correction_unavailable", message: "提交暂未成功，请稍后重试" },
      { status: 502 },
    );
  }
}
