/**
 * 纠错代理的入站防护（游客纠错防刷修复）。
 *
 * 场景：有人不通过页面表单，直接向站点的 /api/search/corrections 发请求——
 * 用纯文本格式、冒充外站来源、或塞一个超大请求体。代理必须在本地直接拒绝，
 * 不转发给内部 API；而页面表单发出的同源 JSON 请求照常送达。
 *
 * 被本地拒绝的请求，响应里的 code 是代理自己的取值，内部 API 从不返回这些值；
 * 据此区分“本地拒绝”与“已转发”。验证“已转发”时用幂等键过短的请求体：
 * 内部 API 会在防刷计数之前返回 422，所以这些用例既不写候选池，也不消耗全站额度。
 * 唯一会真实写入的是最后一条放行用例，幂等键带 `e2e-` 前缀。
 */
import { request as httpRequest } from "node:http";

import { expect, test, type APIRequestContext } from "@playwright/test";

import { GWT_QUERIES, SITE_BASE_URL, fetchSearch } from "./helpers";

const PROXY_PATH = "/api/search/corrections";

/** 代理的请求体上限（字节）：与 docker-compose 传给前端的 CORRECTION_MAX_BODY_BYTES 一致。 */
const MAX_BODY_BYTES = Number(process.env.CORRECTION_MAX_BODY_BYTES ?? "2048");

/** 页面表单发出的请求头：同源、JSON。 */
const BROWSER_HEADERS = {
  "Content-Type": "application/json",
  Accept: "application/json",
  Origin: SITE_BASE_URL,
  "Sec-Fetch-Site": "same-origin",
};

function payload(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    query: GWT_QUERIES.fallback,
    product_id: 1,
    idempotency_key: `e2e-proxy-${crypto.randomUUID()}`,
    ...overrides,
  };
}

/** 代理必须转发、但内部 API 会以 422 拒绝（幂等键过短）的请求体。 */
function forwardedThenRejected(): Record<string, unknown> {
  return payload({ idempotency_key: "short" });
}

/**
 * 断言请求“确实被转发到了内部 API 并被它拒绝”：内部 API 的错误体带 trace_id，
 * 而代理本地拒绝的响应只有 code 与 message，据此区分两者。
 */
async function expectForwardedAndRejected(resp: Awaited<ReturnType<APIRequestContext["post"]>>) {
  expect(resp.status(), "应被转发到内部 API，并由内部 API 以 422 拒绝").toBe(422);
  const json = (await resp.json()) as { code?: string; trace_id?: string };
  expect(json.code).toBe("invalid_request");
  expect(json.trace_id, "内部 API 的错误体应带追踪编号").toBeTruthy();
}

/** 构造总字节数恰好为 totalBytes 的请求体（只用 ASCII，字节数等于字符数）；多余字段后端会忽略。 */
function bodyOfExactBytes(totalBytes: number): string {
  const skeleton = JSON.stringify(forwardedThenRejected());
  // 追加 `,"pad":"…"` 自身占 9 个字节
  const padding = totalBytes - skeleton.length - 9;
  expect(padding, "基础请求体应小于上限，留得出填充空间").toBeGreaterThan(0);
  const body = JSON.stringify({ ...forwardedThenRejected(), pad: "x".repeat(padding) });
  expect(Buffer.byteLength(body, "utf8"), "请求体字节数应恰好等于目标值").toBe(totalBytes);
  return body;
}

/**
 * 不带 Content-Length、分块发送的 POST：用来验证“边读边拦”的请求体上限。
 * 服务端读到上限后不再读完请求体；此时客户端可能先看到连接被重置而不是 413 响应，
 * 这种情况按 `{ status: 0 }` 返回，由用例一并视为“被拒绝”。
 */
function postChunked(
  headers: Record<string, string>,
  chunks: string[],
): Promise<{ status: number; body: string }> {
  return new Promise((resolve, reject) => {
    const req = httpRequest(new URL(PROXY_PATH, SITE_BASE_URL), { method: "POST", headers }, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (part: string) => {
        body += part;
      });
      res.on("end", () => resolve({ status: res.statusCode ?? 0, body }));
    });
    req.on("error", (error: NodeJS.ErrnoException) => {
      if (error.code === "ECONNRESET" || error.code === "EPIPE") {
        resolve({ status: 0, body: "" });
        return;
      }
      reject(error);
    });
    for (const chunk of chunks) {
      req.write(chunk);
    }
    req.end();
  });
}

test.describe("纠错代理入站防护", () => {
  test("非 JSON 或缺少内容类型都在本地拒绝（415）", async ({ request }) => {
    const text = await request.post(`${SITE_BASE_URL}${PROXY_PATH}`, {
      headers: { ...BROWSER_HEADERS, "Content-Type": "text/plain" },
      data: JSON.stringify(payload()),
    });
    expect(text.status()).toBe(415);
    expect((await text.json()).code).toBe("unsupported_media_type");

    const missing = await request.post(`${SITE_BASE_URL}${PROXY_PATH}`, {
      headers: {
        Accept: BROWSER_HEADERS.Accept,
        Origin: BROWSER_HEADERS.Origin,
        "Sec-Fetch-Site": BROWSER_HEADERS["Sec-Fetch-Site"],
      },
      data: JSON.stringify(payload()),
    });
    expect(missing.status(), "不带内容类型的请求也应被拒绝").toBe(415);
  });

  test("冒充外站来源在本地拒绝（403）", async ({ request }) => {
    const forged = await request.post(`${SITE_BASE_URL}${PROXY_PATH}`, {
      headers: { ...BROWSER_HEADERS, Origin: "http://evil.example" },
      data: payload(),
    });
    expect(forged.status()).toBe(403);
    expect((await forged.json()).code).toBe("forbidden");

    // 来源写成 null（沙箱页面、隐私模式跳转）同样拒绝
    const opaque = await request.post(`${SITE_BASE_URL}${PROXY_PATH}`, {
      headers: { ...BROWSER_HEADERS, Origin: "null" },
      data: payload(),
    });
    expect(opaque.status()).toBe(403);
  });

  test("来源主机与访问主机只是大小写不同时照常放行", async ({ request }) => {
    // 用 localhost 而不是 127.0.0.1：主机名里要有字母才能构造大小写差异
    const { port } = new URL(SITE_BASE_URL);
    const resp = await request.post(`http://localhost:${port}${PROXY_PATH}`, {
      headers: { ...BROWSER_HEADERS, Origin: `http://LOCALHOST:${port}` },
      data: forwardedThenRejected(),
    });
    await expectForwardedAndRejected(resp);
  });

  test("非法 UTF-8 字节的请求体在本地拒绝（400），不往后端送", async ({ request }) => {
    // 请求体中间夹着一段无法按 UTF-8 解码的字节（0xc3 0x28）；长度由 Playwright 自动计算
    const body = Buffer.concat([
      Buffer.from('{"query":"ab', "utf8"),
      Buffer.from([0xc3, 0x28]),
      Buffer.from('cd","product_id":1,"idempotency_key":"bad-utf8-key-01"}', "utf8"),
    ]);
    const resp = await request.post(`${SITE_BASE_URL}${PROXY_PATH}`, {
      headers: BROWSER_HEADERS,
      data: body,
    });
    expect(resp.status()).toBe(400);
    const json = (await resp.json()) as { code?: string; trace_id?: string };
    expect(json.code).toBe("invalid_request");
    expect(json.trace_id, "本地拒绝的响应不带追踪编号").toBeUndefined();
  });

  test("超大请求体在本地拒绝（413），分块发送也一样", async ({ request }) => {
    const oversized = JSON.stringify(payload({ query: "测".repeat(3000) }));

    const declared = await request.post(`${SITE_BASE_URL}${PROXY_PATH}`, {
      headers: BROWSER_HEADERS,
      data: oversized,
    });
    expect(declared.status()).toBe(413);
    expect((await declared.json()).code).toBe("payload_too_large");

    // 不声明长度、分块发送：读到上限时就应停止
    const chunked = await postChunked(BROWSER_HEADERS, [oversized.slice(0, 1000), oversized.slice(1000)]);
    if (chunked.status !== 0) {
      expect(chunked.status).toBe(413);
      expect(JSON.parse(chunked.body).code).toBe("payload_too_large");
    }
  });

  test("请求体恰好等于上限照常转发，多一个字节就在本地拒绝", async ({ request }) => {
    const atLimit = await request.post(`${SITE_BASE_URL}${PROXY_PATH}`, {
      headers: BROWSER_HEADERS,
      data: bodyOfExactBytes(MAX_BODY_BYTES),
    });
    await expectForwardedAndRejected(atLimit);

    const overLimit = await request.post(`${SITE_BASE_URL}${PROXY_PATH}`, {
      headers: BROWSER_HEADERS,
      data: bodyOfExactBytes(MAX_BODY_BYTES + 1),
    });
    expect(overLimit.status()).toBe(413);
    expect((await overLimit.json()).code).toBe("payload_too_large");
  });

  test("页面表单的同源 JSON 请求照常转发并写入候选池", async ({ request }) => {
    const product = await firstProductId(request);
    const resp = await request.post(`${SITE_BASE_URL}${PROXY_PATH}`, {
      headers: BROWSER_HEADERS,
      data: payload({ product_id: product }),
    });
    expect([201, 200], "同源合法请求应被转发并受理").toContain(resp.status());
    const body = (await resp.json()) as { feedback_id?: number };
    expect(body.feedback_id, "响应应带上候选池记录编号").toBeGreaterThan(0);
  });
});

/** 取一个在架产品的 ID（用例不写死 dev 库 ID）。 */
async function firstProductId(request: APIRequestContext): Promise<number> {
  const api = await fetchSearch(request, GWT_QUERIES.product);
  expect(api.intent, "产品名应识别为查竞品").toBe("product");
  if (api.intent !== "product") {
    throw new Error("种子数据缺少产品「喵喵记账」");
  }
  return api.product.id;
}
