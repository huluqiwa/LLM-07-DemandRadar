/**
 * SSR 进程内的轻量数据缓存（带 TTL，Hotfix C，D17-P5）。
 *
 * 用途：少数仍按请求执行、但不必每次回源的数据读取——
 * - 需求卡页的 generateMetadata（页面 HTML 已走页面缓存，但元数据每请求仍会算一次）；
 * - 搜索页的接口结果（搜索页保留正常 SSR + 客户端交互，只缓存接口结果，默认 30 秒）。
 * 只缓存成功结果；每进程最多缓存 SSR_DATA_CACHE_MAX_ENTRIES 条（默认 256），
 * 超出按写入顺序淘汰最早的；同一键并发回源时单飞（single-flight），只加载一次。
 */
/** 每进程默认最多缓存条数；可用环境变量 SSR_DATA_CACHE_MAX_ENTRIES 覆盖。 */
const MAX_ENTRIES = 256;

type Entry = { value: unknown; expiresAt: number };

const globalForSsrData = globalThis as unknown as {
  __demandRadarSsrData?: Map<string, Entry>;
  __demandRadarSsrInflight?: Map<string, Promise<unknown>>;
  __demandRadarSsrGeneration?: number;
};

function currentGeneration(): number {
  return globalForSsrData.__demandRadarSsrGeneration ?? 0;
}

function store(): Map<string, Entry> {
  globalForSsrData.__demandRadarSsrData ??= new Map();
  return globalForSsrData.__demandRadarSsrData;
}

function inflightStore(): Map<string, Promise<unknown>> {
  globalForSsrData.__demandRadarSsrInflight ??= new Map();
  return globalForSsrData.__demandRadarSsrInflight;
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

/** 读取环境变量里的 TTL（毫秒）；未配置、空串或非法时回落到默认值，0 表示关闭缓存。 */
export function ssrCacheTtlMs(envName: string, fallbackMs: number): number {
  return envNumber(envName, fallbackMs);
}

/** 每进程数据缓存条数上限（至少 1；未配置或非法时默认 256）。 */
export function ssrCacheMaxEntries(): number {
  const raw = envNumber("SSR_DATA_CACHE_MAX_ENTRIES", MAX_ENTRIES);
  return raw >= 1 ? Math.floor(raw) : MAX_ENTRIES;
}

/** 取缓存值；不存在或已过期返回 undefined（顺手清掉过期项）。 */
export function ssrCacheGet<T>(key: string): T | undefined {
  const current = store();
  const entry = current.get(key);
  if (!entry) {
    return undefined;
  }
  if (entry.expiresAt <= Date.now()) {
    current.delete(key);
    return undefined;
  }
  return entry.value as T;
}

/** 写入缓存；ttlMs ≤ 0 时不写。 */
export function ssrCacheSet(key: string, value: unknown, ttlMs: number): void {
  if (ttlMs <= 0) {
    return;
  }
  const current = store();
  current.delete(key);
  current.set(key, { value, expiresAt: Date.now() + ttlMs });
  const maxEntries = ssrCacheMaxEntries();
  while (current.size > maxEntries) {
    const oldest = current.keys().next().value;
    if (oldest === undefined) {
      break;
    }
    current.delete(oldest);
  }
}

/**
 * 取缓存，未命中时调用 `load` 回源（同键并发只加载一次），满足 `isCacheable` 才写缓存。
 * `load` 抛错时不写缓存并把错误原样抛给调用方。
 */
export async function ssrCacheGetOrLoad<T>(
  key: string,
  ttlMs: number,
  load: () => Promise<T>,
  isCacheable: (value: T) => boolean = () => true,
): Promise<T> {
  if (ttlMs <= 0) {
    return load();
  }
  const cached = ssrCacheGet<T>(key);
  if (cached !== undefined) {
    return cached;
  }
  const inflight = inflightStore();
  const pending = inflight.get(key);
  if (pending) {
    return pending as Promise<T>;
  }
  const startGeneration = currentGeneration();
  const task = load()
    .then((value) => {
      // 失效广播后丢弃在途加载的回写，避免旧数据重新进入缓存
      if (isCacheable(value) && currentGeneration() === startGeneration) {
        ssrCacheSet(key, value, ttlMs);
      }
      return value;
    })
    .finally(() => {
      if (inflight.get(key) === task) {
        inflight.delete(key);
      }
    });
  inflight.set(key, task);
  return task;
}
