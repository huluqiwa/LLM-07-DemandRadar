/**
 * 前端各 worker 的公共缓存失效订阅（DR-043 / DR-044 / TD-050）。
 * 后端发布/下架/归档（scope=public）或意图词保存（scope=reference）后向 Redis 频道广播消息；
 * 每个 worker 收到后清空进程内页面 HTML、首页 HTML、SSR 数据缓存（含搜索接口结果短缓存）。
 * Redis 不可用时静默降级为 TTL 过期。
 */

import { createClient } from "redis";

const DEFAULT_CHANNEL = "demandradar:cache:invalidate";

let subscriberStarted = false;

/** 清空本进程的全部公共页面/数据缓存（导出供单测验证）。 */
export function clearLocalPublicCaches(): void {
  const g = globalThis as Record<string, unknown>;
  g.__demandRadarPageHtml = undefined;
  g.__demandRadarHomeHtml = undefined;
  g.__demandRadarSsrData = undefined;
  g.__demandRadarSsrInflight = undefined;
  // 递增代际：失效前已在途的 SSR 加载完成后不再回写旧值
  g.__demandRadarSsrGeneration = (Number(g.__demandRadarSsrGeneration) || 0) + 1;
}

/** 处理一条失效消息：public 与 reference 都清空本进程公共缓存（含搜索短缓存），其余忽略。 */
export function handleInvalidationMessage(message: string): void {
  try {
    const parsed = JSON.parse(message) as { scope?: unknown };
    if (parsed.scope === "public" || parsed.scope === "reference") {
      clearLocalPublicCaches();
    }
  } catch {
    // 非法消息忽略，不影响后续失效通知
  }
}

/** 启动一次 Redis 订阅（幂等；无 REDIS_URL 或非 Node 运行时跳过）。 */
export function startCacheInvalidationSubscriber(): void {
  if (subscriberStarted || typeof window !== "undefined") {
    return;
  }
  const url = process.env.REDIS_URL?.trim();
  if (!url) {
    return;
  }
  subscriberStarted = true;
  const channel = process.env.CACHE_INVALIDATE_CHANNEL?.trim() || DEFAULT_CHANNEL;
  try {
    const client = createClient({ url });
    client.on("error", (err: unknown) => {
      console.error(
        `[cache-invalidation] redis error=${err instanceof Error ? err.name : "unknown"}`,
      );
    });
    void client
      .connect()
      .then(async () => {
        await client.subscribe(channel, (message: string) => {
          handleInvalidationMessage(message);
        });
      })
      .catch((err: unknown) => {
        subscriberStarted = false;
        console.error(
          `[cache-invalidation] subscribe failed err=${err instanceof Error ? err.name : "unknown"}`,
        );
      });
  } catch (err) {
    subscriberStarted = false;
    console.error(
      `[cache-invalidation] init failed err=${err instanceof Error ? err.name : "unknown"}`,
    );
  }
}
