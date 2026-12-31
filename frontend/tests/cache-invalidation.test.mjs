// 前端公共缓存失效单测（DR-043）：收到广播后清空本进程全部公共缓存。
import assert from "node:assert/strict";
import { test } from "node:test";

import { clearLocalPublicCaches } from "../lib/cache-invalidation.ts";

test("clearLocalPublicCaches：清空页面/首页/SSR 数据缓存全局状态", () => {
  const g = globalThis;
  g.__demandRadarPageHtml = { entries: new Map([["k", { html: "x" }]]), inflight: new Map() };
  g.__demandRadarHomeHtml = { entry: { html: "home" } };
  g.__demandRadarSsrData = new Map([["s", { value: 1 }]]);
  g.__demandRadarSsrInflight = new Map([["s", Promise.resolve(1)]]);
  clearLocalPublicCaches();
  assert.equal(g.__demandRadarSsrGeneration, 1);
  assert.equal(g.__demandRadarPageHtml, undefined);
  assert.equal(g.__demandRadarHomeHtml, undefined);
  assert.equal(g.__demandRadarSsrData, undefined);
  assert.equal(g.__demandRadarSsrInflight, undefined);
});
