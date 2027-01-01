/**
 * 首页页面级 HTML 缓存（弥补 GWT-3 压测暴露的单进程 React SSR 吞吐瓶颈）。
 *
 * 机制：单进程内存缓存首页渲染结果，TTL 默认 300s（`HOME_HTML_CACHE_TTL_MS` 可覆盖）；
 * 过期时同一时刻只允许一个请求回源重渲染（single-flight），其余请求等待同一次渲染结果，
 * 避免高并发下击穿。降级态只缓存 5 秒，后端恢复后尽快展示真实榜单。
 */
import { createElement } from "react";

import { getDemandProbesCached, getHomeClusters, getLatestUpdateLogCached } from "@/lib/api";

const DEFAULT_CACHE_TTL_MS = 300_000;
const DEGRADED_CACHE_TTL_MS = 5_000;

type CacheEntry = { html: string; expiresAt: number };
type HomeHtmlState = { entry?: CacheEntry; inflight?: Promise<string> };

const globalForHomeHtml = globalThis as unknown as {
  __demandRadarHomeHtml?: HomeHtmlState;
};

function state(): HomeHtmlState {
  globalForHomeHtml.__demandRadarHomeHtml ??= {};
  return globalForHomeHtml.__demandRadarHomeHtml;
}

function cacheTtlMs(): number {
  const raw = Number(process.env.HOME_HTML_CACHE_TTL_MS ?? String(DEFAULT_CACHE_TTL_MS));
  return Number.isFinite(raw) && raw >= 0 ? raw : DEFAULT_CACHE_TTL_MS;
}

async function renderHomeHtml(): Promise<string> {
  const [data, updateLog, demandResult] = await Promise.all([
    getHomeClusters(),
    getLatestUpdateLogCached(),
    getDemandProbesCached(3),
  ]);
  const demand = demandResult.kind === "ok" ? demandResult.data : null;
  // 动态导入：Next 禁止 Server Component 顶层静态导入 react-dom/server。
  const [{ renderToStaticMarkup }, { HomePageView }] = await Promise.all([
    import("react-dom/server"),
    import("@/components/HomePageView"),
  ]);
  return renderToStaticMarkup(createElement(HomePageView, { data, demand, updateLog }));
}

/** 获取首页 HTML：缓存有效直接命中；过期时单飞回源重渲染并写回。 */
export async function getHomeHtml(): Promise<string> {
  const current = state();
  const now = Date.now();
  if (current.entry && current.entry.expiresAt > now) {
    return current.entry.html;
  }
  if (current.inflight) {
    return current.inflight;
  }

  const inflight = renderHomeHtml()
    .then((html) => {
      const isDegraded = html.includes('data-testid="degraded-state"');
      const ttl = isDegraded ? Math.min(cacheTtlMs(), DEGRADED_CACHE_TTL_MS) : cacheTtlMs();
      current.entry = { html, expiresAt: Date.now() + ttl };
      return html;
    })
    .finally(() => {
      if (current.inflight === inflight) {
        current.inflight = undefined;
      }
    });
  current.inflight = inflight;
  return inflight;
}