// 鉴权代理纯函数单测（DR-041）：安全跳转、动作名单、同源校验、体积上限与 UTF-8 读取。
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import {
  AUTH_ACTIONS,
  AUTH_BODYLESS_POST_ACTIONS,
  AUTH_POST_ACTIONS,
  authBodyLimit,
  authRequestTimeoutMs,
  isAllowedAuthAction,
  isBodylessPostAction,
  isSameOriginRequest,
  mediaTypeOf,
  readBodyWithin,
  safeNextPath,
} from "../lib/auth-proxy.ts";
import { buildCookieHeader } from "../lib/auth-server.ts";

beforeEach(() => {
  delete process.env.AUTH_MAX_BODY_BYTES;
  delete process.env.API_FETCH_TIMEOUT_MS;
});

test("safeNextPath：只允许站内绝对路径，拒绝开放跳转与协议载荷", () => {
  assert.equal(safeNextPath(null), "/");
  assert.equal(safeNextPath(undefined), "/");
  assert.equal(safeNextPath(""), "/");
  assert.equal(safeNextPath("/admin"), "/admin");
  assert.equal(safeNextPath("/search?q=记账"), "/search?q=记账");
  assert.equal(safeNextPath("/admin?next=/x"), "/admin?next=/x");
  assert.equal(safeNextPath("//evil.com"), "/");
  assert.equal(safeNextPath("//evil.com/admin"), "/");
  assert.equal(safeNextPath("https://evil.com"), "/");
  assert.equal(safeNextPath("http://evil.com/admin"), "/");
  assert.equal(safeNextPath("javascript:alert(1)"), "/");
  assert.equal(safeNextPath("/\\evil.com"), "/");
  assert.equal(safeNextPath(" /admin"), "/");
  assert.equal(safeNextPath("/admin\nLocation: evil"), "/");
  assert.equal(safeNextPath("admin"), "/");
});

test("动作名单：只允许 login/logout/refresh/me/register，POST 不含 me", () => {
  assert.deepEqual([...AUTH_ACTIONS], ["login", "logout", "refresh", "me", "register"]);
  assert.deepEqual([...AUTH_POST_ACTIONS], ["login", "logout", "refresh", "register"]);
  for (const action of AUTH_ACTIONS) {
    assert.equal(isAllowedAuthAction(action), true);
  }
  assert.equal(isAllowedAuthAction("admin"), false);
  assert.equal(isAllowedAuthAction(""), false);
  assert.equal(isAllowedAuthAction("LOGIN"), false);
  assert.deepEqual([...AUTH_BODYLESS_POST_ACTIONS], ["logout", "refresh"]);
  assert.equal(isBodylessPostAction("refresh"), true);
  assert.equal(isBodylessPostAction("logout"), true);
  assert.equal(isBodylessPostAction("login"), false);
  assert.equal(isBodylessPostAction("register"), false);
});

test("isSameOriginRequest：同源/无头放行，跨站与伪造 Origin 拒绝，主机名大小写不敏感", () => {
  const make = (headers) => new Request("http://localhost:3000/api/auth/login", { headers });
  assert.equal(isSameOriginRequest(make({ host: "localhost:3000" })), true);
  assert.equal(
    isSameOriginRequest(make({ host: "localhost:3000", "sec-fetch-site": "same-origin" })),
    true,
  );
  assert.equal(
    isSameOriginRequest(make({ host: "localhost:3000", "sec-fetch-site": "none" })),
    true,
  );
  assert.equal(
    isSameOriginRequest(make({ host: "localhost:3000", "sec-fetch-site": "cross-site" })),
    false,
  );
  assert.equal(
    isSameOriginRequest(
      make({ host: "localhost:3000", origin: "http://localhost:3000" }),
    ),
    true,
  );
  assert.equal(
    isSameOriginRequest(
      make({ host: "localhost:3000", origin: "http://LOCALHOST:3000" }),
    ),
    true,
  );
  assert.equal(
    isSameOriginRequest(
      make({ host: "localhost:3000", origin: "http://evil.example" }),
    ),
    false,
  );
  assert.equal(isSameOriginRequest(make({ origin: "http://evil.example" })), false);
  assert.equal(
    isSameOriginRequest(
      make({ "x-forwarded-host": "public.example, proxy.internal", origin: "http://public.example" }),
    ),
    true,
  );
});

test("mediaTypeOf 与体积上限：空串/非法值回落默认", () => {
  const req = new Request("http://localhost/api/auth/login", {
    headers: { "content-type": "Application/JSON; charset=utf-8" },
  });
  assert.equal(mediaTypeOf(req), "application/json");
  assert.equal(authBodyLimit(), 4096);
  process.env.AUTH_MAX_BODY_BYTES = "";
  assert.equal(authBodyLimit(), 4096);
  process.env.AUTH_MAX_BODY_BYTES = "1024";
  assert.equal(authBodyLimit(), 1024);
  process.env.AUTH_MAX_BODY_BYTES = "abc";
  assert.equal(authBodyLimit(), 4096);
  process.env.AUTH_MAX_BODY_BYTES = "-1";
  assert.equal(authBodyLimit(), 4096);
  assert.equal(authRequestTimeoutMs(), 3000);
  process.env.API_FETCH_TIMEOUT_MS = "2500";
  assert.equal(authRequestTimeoutMs(), 2500);
  process.env.API_FETCH_TIMEOUT_MS = "";
  assert.equal(authRequestTimeoutMs(), 3000);
});

test("readBodyWithin：边界内读取、超限返回 null、声明超限直接拒绝、非法 UTF-8 抛错", async () => {
  const body = JSON.stringify({ email: "a@example.com", password: "12345678" });
  const within = new Request("http://localhost/api/auth/login", {
    method: "POST",
    body,
    headers: { "content-type": "application/json" },
  });
  assert.equal(await readBodyWithin(within, body.length), body);
  const over = new Request("http://localhost/api/auth/login", {
    method: "POST",
    body,
    headers: { "content-type": "application/json" },
  });
  assert.equal(await readBodyWithin(over, body.length - 1), null);
  const declared = new Request("http://localhost/api/auth/login", {
    method: "POST",
    body: "small",
    headers: { "content-type": "application/json", "content-length": "999999" },
  });
  assert.equal(await readBodyWithin(declared, 4096), null);
  const bad = new Uint8Array([0xff, 0xfe, 0x00, 0x41]);
  const invalidUtf8 = new Request("http://localhost/api/auth/login", { method: "POST", body: bad });
  await assert.rejects(() => readBodyWithin(invalidUtf8, 1024));
});

test("buildCookieHeader：按 name=value 拼接，空列表为空串", () => {
  assert.equal(buildCookieHeader([]), "");
  assert.equal(
    buildCookieHeader([
      { name: "dr_access", value: "a.b.c" },
      { name: "dr_refresh", value: "xyz" },
    ]),
    "dr_access=a.b.c; dr_refresh=xyz",
  );
});
