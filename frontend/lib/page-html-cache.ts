/**
 * 详情页（竞品档案 / 需求卡）的页面级 HTML 缓存（Hotfix C，D17-P5）。
 *
 * 200 并发压测暴露前端 SSR 是纯 CPU 瓶颈：4 个 worker 做 React 渲染的吞吐约 79 req/s，
 * 档案页与需求卡页在高并发下排队超时。做法与首页 lib/home-html-cache.ts 一致：
 * 单进程内存缓存渲染出的 HTML 字符串，TTL 由环境变量配置（0 表示关闭缓存、每次现渲染）；
 * 过期时同一键只允许一个请求回源重渲染（single-flight），其余请求等待同一次渲染结果。
 * 每进程最多缓存 PAGE_HTML_CACHE_MAX_ENTRIES 个页面（默认 64），超出按写入顺序淘汰最早的；
 * 降级页只缓存 PAGE_HTML_CACHE_DEGRADED_TTL_MS（默认 5 秒），后端恢复后很快回到真实页面。
 */
/** 降级页默认缓存时长（毫秒）；可用环境变量 PAGE_HTML_CACHE_DEGRADED_TTL_MS 覆盖。 */
export const DEGRADED_CACHE_TTL_MS = 5_000;
/** 每进程默认最多缓存页面数；可用环境变量 PAGE_HTML_CACHE_MAX_ENTRIES 覆盖。 */
const MAX_ENTRIES = 64;

export type PageRenderResult = { html: string; degraded: boolean };

type CacheEntry = { html: string; expiresAt: number };
type PageCacheState = {
  entries: Map<string, CacheEntry>;
  inflight: Map<string, Promise<string>>;
};

const globalForPageHtml = globalThis as unknown as {
  __demandRadarPageHtml?: PageCacheState;
};

function state(): PageCacheState {
  globalForPageHtml.__demandRadarPageHtml ??= { entries: new Map(), inflight: new Map() };
  return globalForPageHtml.__demandRadarPageHtml;
}

/** 读取非负数字环境变量；未配置、空串或非法值回落到默认值。 */
function envNumber(envName: string, fallback: number): number {
  const rawValue = process.env[envName];
  if (rawValue === undefined || rawValue.trim() === "") {
    return fallback;
  }
  const raw = Number(rawValue);
  return Number.isFinite(raw) && raw >= 0 ? raw : fallback;
}

/** 读取环境变量里的缓存 TTL（毫秒）；未配置、空串或非法时回落到默认值，0 表示关闭缓存。 */
export function pageCacheTtlMs(envName: string, fallbackMs: number): number {
  return envNumber(envName, fallbackMs);
}

/** 每进程页面缓存条数上限（至少 1；未配置或非法时默认 64）。 */
export function pageCacheMaxEntries(): number {
  const raw = envNumber("PAGE_HTML_CACHE_MAX_ENTRIES", MAX_ENTRIES);
  return raw >= 1 ? Math.floor(raw) : MAX_ENTRIES;
}

/** 降级页缓存时长（毫秒；未配置或非法时默认 5 秒）。 */
export function pageCacheDegradedTtlMs(): number {
  return envNumber("PAGE_HTML_CACHE_DEGRADED_TTL_MS", DEGRADED_CACHE_TTL_MS);
}

function remember(current: PageCacheState, key: string, html: string, ttlMs: number): void {
  if (ttlMs <= 0) {
    return;
  }
  current.entries.delete(key);
  current.entries.set(key, { html, expiresAt: Date.now() + ttlMs });
  const maxEntries = pageCacheMaxEntries();
  while (current.entries.size > maxEntries) {
    const oldest = current.entries.keys().next().value;
    if (oldest === undefined) {
      break;
    }
    current.entries.delete(oldest);
  }
}

/**
 * 取某页面的 HTML：缓存有效直接命中；过期或未命中时回源渲染（同键单飞），写入缓存后返回。
 * `render` 抛错（如 notFound）时不写缓存并把错误原样抛给调用方。
 */
export async function getCachedPageHtml(options: {
  key: string;
  ttlMs: number;
  render: () => Promise<PageRenderResult>;
}): Promise<string> {
  const { key, ttlMs, render } = options;
  if (ttlMs <= 0) {
    const fresh = await render();
    return fresh.html;
  }
  const current = state();
  const hit = current.entries.get(key);
  if (hit && hit.expiresAt > Date.now()) {
    return hit.html;
  }
  const pending = current.inflight.get(key);
  if (pending) {
    return pending;
  }
  const task = render()
    .then(({ html, degraded }) => {
      remember(
        current,
        key,
        html,
        degraded ? Math.min(ttlMs, pageCacheDegradedTtlMs()) : ttlMs,
      );
      return html;
    })
    .finally(() => {
      if (current.inflight.get(key) === task) {
        current.inflight.delete(key);
      }
    });
  current.inflight.set(key, task);
  return task;
}
