/** 服务端访问公开 API 的轻量封装；失败一律返回 null，由页面进入降级态。 */

import type { ClusterListResponse } from "@/lib/types";

const API_BASE =
  process.env.API_INTERNAL_BASE ??
  process.env.NEXT_PUBLIC_API_BASE ??
  "http://127.0.0.1:8000";

function requestTimeoutMs(): number {
  const raw = Number(process.env.API_FETCH_TIMEOUT_MS ?? "3000");
  return Number.isFinite(raw) && raw > 0 ? raw : 3000;
}

function isClusterListResponse(value: unknown): value is ClusterListResponse {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const body = value as Record<string, unknown>;
  return (
    Array.isArray(body.items) &&
    typeof body.page === "number" &&
    typeof body.size === "number" &&
    typeof body.total === "number" &&
    typeof body.total_pages === "number" &&
    (body.data_cutoff === null || typeof body.data_cutoff === "string")
  );
}

/** 拉取首页 Top 20 已发布需求簇；请求失败/超时/响应结构异常时返回 null。 */
export async function getHomeClusters(): Promise<ClusterListResponse | null> {
  try {
    // 不传 size：由后端 config/api.yaml 的 home_page_size 决定（默认 20）。
    const resp = await fetch(`${API_BASE}/api/clusters?sort=gap&page=1`, {
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal: AbortSignal.timeout(requestTimeoutMs()),
    });
    if (!resp.ok) {
      console.error(`[home] clusters api status=${resp.status}`);
      return null;
    }
    const body: unknown = await resp.json();
    if (!isClusterListResponse(body)) {
      console.error("[home] clusters api returned unexpected shape");
      return null;
    }
    return body;
  } catch (err) {
    // 不把后端地址、堆栈等细节暴露给页面
    console.error(`[home] clusters api error=${err instanceof Error ? err.name : "unknown"}`);
    return null;
  }
}