// 浏览器端鉴权请求辅助单测（DR-042 / TD-083）：401 自动刷新重试与登录跳转地址。
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";

import { authFetch, currentPagePath, loginPath } from "../lib/auth-client.ts";

let originalFetch;
let calls;

beforeEach(() => {
  originalFetch = globalThis.fetch;
  calls = [];
});

afterEach(() => {
  globalThis.fetch = originalFetch;
});

function jsonResponse(status) {
  if (status === 204) {
    return new Response(null, { status });
  }
  const body = status === 401 ? { code: "unauthorized" } : { ok: status === 200 };
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

test("loginPath：生成带安全站内 next 的登录地址", () => {
  assert.equal(loginPath("/cluster/12", "?rating=2"), "/login?next=%2Fcluster%2F12%3Frating%3D2");
  assert.equal(loginPath("/account", ""), "/login?next=%2Faccount");
  assert.equal(currentPagePath("//evil.example", "?x=1"), "/");
});

test("authFetch：401 时调用刷新接口成功后重试原请求一次", async () => {
  let protectedCalls = 0;
  globalThis.fetch = async (input, init) => {
    calls.push({ input: String(input), method: init?.method ?? "GET" });
    if (String(input) === "/api/auth/refresh") {
      return jsonResponse(200);
    }
    protectedCalls += 1;
    return protectedCalls === 1 ? jsonResponse(401) : jsonResponse(200);
  };
  const resp = await authFetch("/api/favorites", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cluster_id: 12 }),
  });
  assert.equal(resp.status, 200);
  assert.deepEqual(
    calls.map((item) => [item.input, item.method]),
    [
      ["/api/favorites", "POST"],
      ["/api/auth/refresh", "POST"],
      ["/api/favorites", "POST"],
    ],
  );
});

test("authFetch：刷新失败时返回原 401，不重试原请求", async () => {
  let protectedCalls = 0;
  globalThis.fetch = async (input) => {
    calls.push(String(input));
    if (String(input) === "/api/auth/refresh") {
      return jsonResponse(401);
    }
    protectedCalls += 1;
    return jsonResponse(401);
  };
  const resp = await authFetch("/api/feedback", { method: "POST" });
  assert.equal(resp.status, 401);
  assert.equal(protectedCalls, 1);
  assert.deepEqual(calls, ["/api/feedback", "/api/auth/refresh"]);
});

test("authFetch：密码错误等业务 401（invalid_credentials）不刷新也不重试", async () => {
  let protectedCalls = 0;
  globalThis.fetch = async (input) => {
    calls.push(String(input));
    protectedCalls += 1;
    return new Response(JSON.stringify({ code: "invalid_credentials" }), {
      status: 401,
      headers: { "Content-Type": "application/json" },
    });
  };
  const resp = await authFetch("/api/auth/account", {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password: "wrong" }),
  });
  assert.equal(resp.status, 401);
  assert.equal(protectedCalls, 1);
  assert.deepEqual(calls, ["/api/auth/account"]);
});

test("authFetch：非 401 直接返回，不触发刷新", async () => {
  globalThis.fetch = async (input) => {
    calls.push(String(input));
    return jsonResponse(204);
  };
  const resp = await authFetch("/api/favorites/12", { method: "DELETE" });
  assert.equal(resp.status, 204);
  assert.deepEqual(calls, ["/api/favorites/12"]);
});
