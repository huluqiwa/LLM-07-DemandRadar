// 页面级 HTML 缓存与 SSR 数据缓存的纯逻辑测试（Hotfix C，D17-P5；F5 补测）。
// 运行：npm run test:cache（Node 22.18+ 原生类型剥离，直接导入 lib/*.ts）。
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";

import {
  DEGRADED_CACHE_TTL_MS,
  getCachedPageHtml,
  pageCacheDegradedTtlMs,
  pageCacheMaxEntries,
  pageCacheTtlMs,
} from "../lib/page-html-cache.ts";
import { isClusterPageDegraded, isProfilePageDegraded } from "../lib/degraded.ts";
import {
  ssrCacheGet,
  ssrCacheGetOrLoad,
  ssrCacheMaxEntries,
  ssrCacheSet,
  ssrCacheTtlMs,
} from "../lib/ssr-data-cache.ts";

const ENV_KEYS = [
  "TEST_PAGE_TTL",
  "PAGE_HTML_CACHE_MAX_ENTRIES",
  "PAGE_HTML_CACHE_DEGRADED_TTL_MS",
  "SSR_DATA_CACHE_MAX_ENTRIES",
];

function resetState() {
  delete globalThis.__demandRadarPageHtml;
  delete globalThis.__demandRadarSsrData;
  delete globalThis.__demandRadarSsrInflight;
  for (const key of ENV_KEYS) {
    delete process.env[key];
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** 可手动控制完成时机的 Promise，用于验证并发单飞。 */
function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

beforeEach(resetState);
afterEach(resetState);

test("TTL 解析：空串/空白/非法/负数回落默认值，0 表示关闭，正数原样返回", () => {
  assert.equal(pageCacheTtlMs("TEST_PAGE_TTL", 1234), 1234);
  process.env.TEST_PAGE_TTL = "";
  assert.equal(pageCacheTtlMs("TEST_PAGE_TTL", 1234), 1234);
  process.env.TEST_PAGE_TTL = "   ";
  assert.equal(pageCacheTtlMs("TEST_PAGE_TTL", 1234), 1234);
  process.env.TEST_PAGE_TTL = "abc";
  assert.equal(pageCacheTtlMs("TEST_PAGE_TTL", 1234), 1234);
  process.env.TEST_PAGE_TTL = "-5";
  assert.equal(pageCacheTtlMs("TEST_PAGE_TTL", 1234), 1234);
  process.env.TEST_PAGE_TTL = "0";
  assert.equal(pageCacheTtlMs("TEST_PAGE_TTL", 1234), 0);
  process.env.TEST_PAGE_TTL = "1500";
  assert.equal(pageCacheTtlMs("TEST_PAGE_TTL", 1234), 1500);

  assert.equal(ssrCacheTtlMs("TEST_PAGE_TTL", 99), 1500);
  process.env.TEST_PAGE_TTL = "";
  assert.equal(ssrCacheTtlMs("TEST_PAGE_TTL", 99), 99);
});

test("HTML 缓存：命中不重复渲染；不同键互不影响；ttl=0 不缓存", async () => {
  let calls = 0;
  const render = async () => {
    calls += 1;
    return { html: `<p>${calls}</p>`, degraded: false };
  };
  assert.equal(await getCachedPageHtml({ key: "a", ttlMs: 60_000, render }), "<p>1</p>");
  assert.equal(await getCachedPageHtml({ key: "a", ttlMs: 60_000, render }), "<p>1</p>");
  assert.equal(await getCachedPageHtml({ key: "b", ttlMs: 60_000, render }), "<p>2</p>");
  assert.equal(await getCachedPageHtml({ key: "c", ttlMs: 0, render }), "<p>3</p>");
  assert.equal(await getCachedPageHtml({ key: "c", ttlMs: 0, render }), "<p>4</p>");
  assert.equal(calls, 4);
});

test("HTML 缓存：同键并发只渲染一次（单飞），其余等待同一结果", async () => {
  let calls = 0;
  const gate = deferred();
  const render = async () => {
    calls += 1;
    await gate.promise;
    return { html: "<p>same</p>", degraded: false };
  };
  const first = getCachedPageHtml({ key: "k", ttlMs: 60_000, render });
  const second = getCachedPageHtml({ key: "k", ttlMs: 60_000, render });
  await sleep(5);
  assert.equal(calls, 1);
  gate.resolve();
  assert.deepEqual(await Promise.all([first, second]), ["<p>same</p>", "<p>same</p>"]);
  assert.equal(calls, 1);
});

test("HTML 缓存：渲染抛错不写缓存并清理单飞，下一次可重试成功", async () => {
  let calls = 0;
  const failing = async () => {
    calls += 1;
    throw new Error("notFound");
  };
  await assert.rejects(() => getCachedPageHtml({ key: "x", ttlMs: 60_000, render: failing }), /notFound/);
  assert.equal(calls, 1);
  const ok = async () => {
    calls += 1;
    return { html: "<p>ok</p>", degraded: false };
  };
  assert.equal(await getCachedPageHtml({ key: "x", ttlMs: 60_000, render: ok }), "<p>ok</p>");
  assert.equal(calls, 2);
});

test("HTML 缓存：降级页按降级 TTL 只缓存 5 秒（受页面 TTL 上限约束），正常页不受影响", async () => {
  assert.equal(DEGRADED_CACHE_TTL_MS, 5000);
  process.env.PAGE_HTML_CACHE_DEGRADED_TTL_MS = "200";
  assert.equal(pageCacheDegradedTtlMs(), 200);

  let degradedCalls = 0;
  const degradedRender = async () => {
    degradedCalls += 1;
    return { html: `<p>降级${degradedCalls}</p>`, degraded: true };
  };
  assert.equal(await getCachedPageHtml({ key: "d", ttlMs: 60_000, render: degradedRender }), "<p>降级1</p>");
  assert.equal(await getCachedPageHtml({ key: "d", ttlMs: 60_000, render: degradedRender }), "<p>降级1</p>");
  await sleep(260);
  assert.equal(await getCachedPageHtml({ key: "d", ttlMs: 60_000, render: degradedRender }), "<p>降级2</p>");
  assert.equal(degradedCalls, 2);

  // 页面 TTL 比降级 TTL 更短时取页面 TTL（Math.min）
  process.env.PAGE_HTML_CACHE_DEGRADED_TTL_MS = "60000";
  let shortCalls = 0;
  const shortRender = async () => {
    shortCalls += 1;
    return { html: "<p>短</p>", degraded: true };
  };
  await getCachedPageHtml({ key: "s", ttlMs: 200, render: shortRender });
  await sleep(260);
  await getCachedPageHtml({ key: "s", ttlMs: 200, render: shortRender });
  assert.equal(shortCalls, 2);

  // 正常页仍按页面 TTL 缓存
  let normalCalls = 0;
  const normalRender = async () => {
    normalCalls += 1;
    return { html: "<p>正常</p>", degraded: false };
  };
  await getCachedPageHtml({ key: "n", ttlMs: 60_000, render: normalRender });
  await sleep(50);
  await getCachedPageHtml({ key: "n", ttlMs: 60_000, render: normalRender });
  assert.equal(normalCalls, 1);
});

test("HTML 缓存：超过上限按写入顺序淘汰最旧一条；上限可配置且非法值回落 64", async () => {
  process.env.PAGE_HTML_CACHE_MAX_ENTRIES = "2";
  assert.equal(pageCacheMaxEntries(), 2);
  const calls = new Map();
  const renderFor = (key) => async () => {
    calls.set(key, (calls.get(key) ?? 0) + 1);
    return { html: `<p>${key}</p>`, degraded: false };
  };
  await getCachedPageHtml({ key: "k1", ttlMs: 60_000, render: renderFor("k1") });
  await getCachedPageHtml({ key: "k2", ttlMs: 60_000, render: renderFor("k2") });
  await getCachedPageHtml({ key: "k3", ttlMs: 60_000, render: renderFor("k3") });
  // k1 被淘汰，k2/k3 仍命中
  await getCachedPageHtml({ key: "k2", ttlMs: 60_000, render: renderFor("k2") });
  await getCachedPageHtml({ key: "k3", ttlMs: 60_000, render: renderFor("k3") });
  assert.equal(calls.get("k2"), 1);
  assert.equal(calls.get("k3"), 1);
  await getCachedPageHtml({ key: "k1", ttlMs: 60_000, render: renderFor("k1") });
  assert.equal(calls.get("k1"), 2);

  process.env.PAGE_HTML_CACHE_MAX_ENTRIES = "0";
  assert.equal(pageCacheMaxEntries(), 64);
  process.env.PAGE_HTML_CACHE_MAX_ENTRIES = "abc";
  assert.equal(pageCacheMaxEntries(), 64);
  process.env.PAGE_HTML_CACHE_MAX_ENTRIES = "2.9";
  assert.equal(pageCacheMaxEntries(), 2);
});

test("SSR 数据缓存：读写、过期、ttl=0 不写、超限 FIFO 淘汰", async () => {
  ssrCacheSet("k", { v: 1 }, 60_000);
  assert.deepEqual(ssrCacheGet("k"), { v: 1 });
  ssrCacheSet("short", "x", 200);
  await sleep(260);
  assert.equal(ssrCacheGet("short"), undefined);
  ssrCacheSet("off", "y", 0);
  assert.equal(ssrCacheGet("off"), undefined);

  process.env.SSR_DATA_CACHE_MAX_ENTRIES = "2";
  assert.equal(ssrCacheMaxEntries(), 2);
  resetState();
  process.env.SSR_DATA_CACHE_MAX_ENTRIES = "2";
  ssrCacheSet("a", 1, 60_000);
  ssrCacheSet("b", 2, 60_000);
  ssrCacheSet("c", 3, 60_000);
  assert.equal(ssrCacheGet("a"), undefined);
  assert.equal(ssrCacheGet("b"), 2);
  assert.equal(ssrCacheGet("c"), 3);

  process.env.SSR_DATA_CACHE_MAX_ENTRIES = "0";
  assert.equal(ssrCacheMaxEntries(), 256);
});

test("SSR 数据缓存：getOrLoad 同键并发单飞、只缓存可缓存结果、失败不缓存", async () => {
  let loads = 0;
  const gate = deferred();
  const load = async () => {
    loads += 1;
    await gate.promise;
    return { kind: "ok", n: loads };
  };
  const first = ssrCacheGetOrLoad("q:1", 60_000, load, (r) => r.kind === "ok");
  const second = ssrCacheGetOrLoad("q:1", 60_000, load, (r) => r.kind === "ok");
  await sleep(5);
  assert.equal(loads, 1);
  gate.resolve();
  const [a, b] = await Promise.all([first, second]);
  assert.deepEqual(a, { kind: "ok", n: 1 });
  assert.deepEqual(b, { kind: "ok", n: 1 });
  assert.equal(loads, 1);
  // 已缓存后不再回源
  const third = await ssrCacheGetOrLoad("q:1", 60_000, load, (r) => r.kind === "ok");
  assert.deepEqual(third, { kind: "ok", n: 1 });
  assert.equal(loads, 1);

  // 不可缓存结果（如失败）不写入缓存
  let failLoads = 0;
  const failLoad = async () => {
    failLoads += 1;
    return { kind: "error" };
  };
  assert.deepEqual(
    await ssrCacheGetOrLoad("q:2", 60_000, failLoad, (r) => r.kind === "ok"),
    { kind: "error" },
  );
  await ssrCacheGetOrLoad("q:2", 60_000, failLoad, (r) => r.kind === "ok");
  assert.equal(failLoads, 2);

  // 抛错不缓存并清理单飞，重试可成功
  let throwingLoads = 0;
  const throwing = async () => {
    throwingLoads += 1;
    if (throwingLoads === 1) {
      throw new Error("boom");
    }
    return "recovered";
  };
  await assert.rejects(() => ssrCacheGetOrLoad("q:3", 60_000, throwing), /boom/);
  assert.equal(await ssrCacheGetOrLoad("q:3", 60_000, throwing), "recovered");
  assert.equal(throwingLoads, 2);

  // ttl=0 直接回源，且不读旧缓存也不写缓存
  let zeroLoads = 0;
  const zeroLoad = async () => {
    zeroLoads += 1;
    return zeroLoads;
  };
  ssrCacheSet("q:4", "old", 60_000);
  assert.equal(await ssrCacheGetOrLoad("q:4", 0, zeroLoad), 1);
  assert.equal(await ssrCacheGetOrLoad("q:4", 0, zeroLoad), 2);
  assert.equal(ssrCacheGet("q:4"), "old");
});

test("降级页判定：档案页带主题且证据失败、需求卡证据失败才算部分降级", () => {
  assert.equal(isProfilePageDegraded(null, null), false, "未下钻时 evidence 为 null 是正常情况");
  assert.equal(isProfilePageDegraded("unclassified", null), true);
  assert.equal(isProfilePageDegraded("13", { items: [] }), false);
  assert.equal(isProfilePageDegraded("13", null), true);
  assert.equal(isClusterPageDegraded(null), true);
  assert.equal(isClusterPageDegraded({ items: [] }), false);
});

test("页面 HTML 缓存与 SSR 数据缓存互不影响：页面 TTL=0 时元数据缓存仍生效", async () => {
  let pageRenders = 0;
  let metaLoads = 0;
  const renderPage = async () => {
    pageRenders += 1;
    return { html: `<p>page${pageRenders}</p>`, degraded: false };
  };
  const loadMeta = async () => {
    metaLoads += 1;
    return { kind: "ok", n: metaLoads };
  };
  await getCachedPageHtml({ key: "cluster:1", ttlMs: 0, render: renderPage });
  await getCachedPageHtml({ key: "cluster:1", ttlMs: 0, render: renderPage });
  assert.equal(pageRenders, 2, "页面缓存 TTL=0 时每次都现渲染");
  const first = await ssrCacheGetOrLoad("cluster-detail:1", 60_000, loadMeta, (r) => r.kind === "ok");
  const second = await ssrCacheGetOrLoad("cluster-detail:1", 60_000, loadMeta, (r) => r.kind === "ok");
  assert.deepEqual(first, { kind: "ok", n: 1 });
  assert.deepEqual(second, { kind: "ok", n: 1 });
  assert.equal(metaLoads, 1, "页面缓存关闭时元数据缓存仍按自己的 TTL 生效");
});
