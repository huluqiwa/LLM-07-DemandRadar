/**
 * Next 启动钩子：在每个 Node worker 启动时订阅公共缓存失效频道（DR-043）。
 * 仅在 Node 运行时执行；构建阶段不做任何连接。
 */
export async function register(): Promise<void> {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    const mod = await import("./lib/cache-invalidation");
    mod.startCacheInvalidationSubscriber();
  }
}
