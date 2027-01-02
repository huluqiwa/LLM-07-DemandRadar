/** 服务端访问公开 API 的轻量封装；失败一律返回 null，由页面进入降级态。 */

import type {
  ClusterDetailFetchResult,
  ClusterDetailResponse,
  ClusterEvidenceResponse,
  ClusterListResponse,
  DemandProbeFetchResult,
  DemandProbeListResponse,
  OpportunityBriefFetchResult,
  OpportunityBriefResponse,
  ProductProfileFetchResult,
  ProductProfileResponse,
  PublicExportConfig,
  SearchBaseResponse,
  SearchConclusion,
  SearchEvidenceItem,
  SearchFetchResult,
  SearchProductOption,
  SearchResponse,
  SharedOpportunityFetchResult,
  SharedOpportunityResponse,
  ThemeEvidenceResponse,
  UpdateLogItem,
} from "@/lib/types";
import { ssrCacheGetOrLoad } from "@/lib/ssr-data-cache";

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

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isDemandProbeResponse(value: unknown): value is DemandProbeListResponse {
  if (!isRecord(value) || !Array.isArray(value.items)) {
    return false;
  }
  return (
    typeof value.total === "number" &&
    typeof value.window_days === "number" &&
    (value.data_updated_at === null || typeof value.data_updated_at === "string") &&
    value.items.every((item) => {
      if (!isRecord(item) || !Array.isArray(item.sources)) {
        return false;
      }
      return (
        typeof item.id === "number" &&
        typeof item.term === "string" &&
        typeof item.source_count === "number" &&
        typeof item.best_rank === "number" &&
        typeof item.days_seen === "number" &&
        typeof item.related_evidence_count === "number" &&
        (item.first_seen === null || typeof item.first_seen === "string") &&
        (item.last_seen === null || typeof item.last_seen === "string") &&
        item.sources.every(
          (source) =>
            isRecord(source) &&
            typeof source.source === "string" &&
            typeof source.label === "string" &&
            typeof source.best_rank === "number",
        )
      );
    })
  );
}

/** 拉取需求探针 Top N；失败/超时/结构异常返回 error，由页面进入降级态。 */
export async function getDemandProbes(limit = 20): Promise<DemandProbeFetchResult> {
  try {
    const resp = await fetch(`${API_BASE}/api/demand-probes?limit=${limit}`, {
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal: AbortSignal.timeout(requestTimeoutMs()),
    });
    if (!resp.ok) {
      console.error(`[demand] api status=${resp.status}`);
      return { kind: "error" };
    }
    const body: unknown = await resp.json();
    if (!isDemandProbeResponse(body)) {
      console.error("[demand] api returned unexpected shape");
      return { kind: "error" };
    }
    return { kind: "ok", data: body };
  } catch (err) {
    console.error(`[demand] api error=${err instanceof Error ? err.name : "unknown"}`);
    return { kind: "error" };
  }
}

/** 需求探针接口结果的进程内短缓存（默认 60 秒），只缓存成功结果。 */
export async function getDemandProbesCached(limit = 20): Promise<DemandProbeFetchResult> {
  return ssrCacheGetOrLoad(
    `demand-probes:${limit}`,
    60_000,
    () => getDemandProbes(limit),
    (result) => result.kind === "ok",
  );
}

function isProfileResponse(value: unknown): value is ProductProfileResponse {
  if (!isRecord(value) || !isRecord(value.product)) {
    return false;
  }
  const product = value.product;
  const recent = value.recent_theme_changes_7d;
  const recentOk =
    recent === undefined ||
    (isRecord(recent) &&
      typeof recent.text === "string" &&
      Array.isArray(recent.items) &&
      recent.items.every(
        (item) =>
          isRecord(item) &&
          typeof item.theme_id === "number" &&
          typeof item.theme_name === "string" &&
          typeof item.recent_count === "number" &&
          typeof item.previous_count === "number",
      ));
  return (
    typeof product.id === "number" &&
    typeof product.name === "string" &&
    typeof value.status_line === "string" &&
    typeof value.coverage_days === "number" &&
    typeof value.sample_sufficient === "boolean" &&
    Array.isArray(value.sample_insufficient_reasons) &&
    Array.isArray(value.themes) &&
    Array.isArray(value.top_evidence) &&
    Array.isArray(value.substitutes) &&
    Array.isArray(value.feature_gaps) &&
    Array.isArray(value.comparison) &&
    recentOk
  );
}

function isThemeEvidenceResponse(value: unknown): value is ThemeEvidenceResponse {
  if (!isRecord(value)) {
    return false;
  }
  const themeOk = typeof value.theme === "number" || value.theme === "unclassified";
  return (
    Array.isArray(value.items) &&
    typeof value.total === "number" &&
    typeof value.page === "number" &&
    typeof value.size === "number" &&
    typeof value.total_pages === "number" &&
    themeOk &&
    (value.rating === null || typeof value.rating === "number")
  );
}

/** 拉取竞品档案；404 单独返回 not_found，失败/超时/结构异常返回 error 让页面降级。 */
export async function getProductProfile(
  productId: number | string,
): Promise<ProductProfileFetchResult> {
  try {
    const resp = await fetch(`${API_BASE}/api/products/${encodeURIComponent(String(productId))}/profile`, {
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal: AbortSignal.timeout(requestTimeoutMs()),
    });
    if (resp.status === 404) {
      return { kind: "not_found" };
    }
    if (!resp.ok) {
      console.error(`[profile] api status=${resp.status}`);
      return { kind: "error" };
    }
    const body: unknown = await resp.json();
    if (!isProfileResponse(body)) {
      console.error("[profile] api returned unexpected shape");
      return { kind: "error" };
    }
    return { kind: "ok", data: body };
  } catch (err) {
    console.error(`[profile] api error=${err instanceof Error ? err.name : "unknown"}`);
    return { kind: "error" };
  }
}

/** 拉取主题堆叠条下钻证据列表；失败返回 null 由面板降级。 */
export async function getProductThemeEvidence(
  productId: number | string,
  params: { theme: string; rating?: string | null; page?: string | null },
): Promise<ThemeEvidenceResponse | null> {
  try {
    const query = new URLSearchParams();
    query.set("theme", params.theme);
    if (params.rating) {
      query.set("rating", params.rating);
    }
    if (params.page) {
      query.set("page", params.page);
    }
    const resp = await fetch(
      `${API_BASE}/api/products/${encodeURIComponent(String(productId))}/evidence?${query.toString()}`,
      {
        cache: "no-store",
        headers: { Accept: "application/json" },
        signal: AbortSignal.timeout(requestTimeoutMs()),
      },
    );
    if (!resp.ok) {
      console.error(`[profile] evidence api status=${resp.status}`);
      return null;
    }
    const body: unknown = await resp.json();
    if (!isThemeEvidenceResponse(body)) {
      console.error("[profile] evidence api returned unexpected shape");
      return null;
    }
    return body;
  } catch (err) {
    console.error(`[profile] evidence api error=${err instanceof Error ? err.name : "unknown"}`);
    return null;
  }
}
function isNullableString(value: unknown): boolean {
  return value === null || typeof value === "string";
}

function isClusterDetailResponse(value: unknown): value is ClusterDetailResponse {
  if (!isRecord(value) || !isRecord(value.cluster)) {
    return false;
  }
  const cluster = value.cluster;
  return (
    typeof cluster.id === "number" &&
    typeof cluster.title === "string" &&
    typeof cluster.version === "number" &&
    isNullableString(cluster.one_liner) &&
    (cluster.gap_score === null || typeof cluster.gap_score === "number") &&
    isNullableString(cluster.signal_level) &&
    isNullableString(cluster.trend) &&
    Array.isArray(value.angles) &&
    value.angles.every((item) => typeof item === "string") &&
    Array.isArray(value.reference_products) &&
    isNullableString(value.counter_evidence) &&
    isNullableString(value.data_cutoff)
  );
}

function isClusterEvidenceResponse(value: unknown): value is ClusterEvidenceResponse {
  if (!isRecord(value) || !Array.isArray(value.groups) || !isRecord(value.rating_counts)) {
    return false;
  }
  const groupsOk = value.groups.every(
    (group) =>
      isRecord(group) &&
      typeof group.product_id === "number" &&
      typeof group.product_name === "string" &&
      typeof group.total_count === "number" &&
      Array.isArray(group.items) &&
      group.items.every(
        (item) =>
          isRecord(item) &&
          typeof item.id === "number" &&
          typeof item.summary_60 === "string" &&
          (item.rating === null || typeof item.rating === "number") &&
          typeof item.review_date === "string" &&
          typeof item.source_url === "string",
      ),
  );
  return (
    groupsOk &&
    typeof value.cluster_id === "number" &&
    typeof value.page === "number" &&
    typeof value.size === "number" &&
    typeof value.total === "number" &&
    typeof value.total_pages === "number" &&
    isNullableString(value.data_cutoff)
  );
}

/** 拉取需求卡详情；404 单独返回 not_found，失败/超时/结构异常返回 error 让页面降级。 */
export async function getClusterDetail(
  clusterId: number | string,
): Promise<ClusterDetailFetchResult> {
  try {
    const resp = await fetch(
      `${API_BASE}/api/clusters/${encodeURIComponent(String(clusterId))}`,
      {
        cache: "no-store",
        headers: { Accept: "application/json" },
        signal: AbortSignal.timeout(requestTimeoutMs()),
      },
    );
    if (resp.status === 404) {
      return { kind: "not_found" };
    }
    if (!resp.ok) {
      console.error(`[cluster] api status=${resp.status}`);
      return { kind: "error" };
    }
    const body: unknown = await resp.json();
    if (!isClusterDetailResponse(body)) {
      console.error("[cluster] api returned unexpected shape");
      return { kind: "error" };
    }
    return { kind: "ok", data: body };
  } catch (err) {
    console.error(`[cluster] api error=${err instanceof Error ? err.name : "unknown"}`);
    return { kind: "error" };
  }
}

export function isOpportunityBriefResponse(value: unknown): value is OpportunityBriefResponse {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const body = value as Record<string, unknown>;
  const verdict = body.verdict as Record<string, unknown> | null;
  const summary = body.summary as Record<string, unknown> | null;
  return (
    typeof body.cluster_id === "number" &&
    typeof body.version === "number" &&
    typeof body.generated_at === "string" &&
    typeof verdict === "object" &&
    verdict !== null &&
    typeof verdict.code === "string" &&
    typeof verdict.label === "string" &&
    typeof verdict.confidence === "string" &&
    typeof summary === "object" &&
    summary !== null &&
    typeof summary.title === "string" &&
    Array.isArray(body.evidence)
  );
}

/** 拉取机会简报；404 单独返回 not_found，失败/超时/结构异常返回 error 让页面降级。 */
export async function getOpportunityBrief(
  clusterId: number | string,
): Promise<OpportunityBriefFetchResult> {
  try {
    const resp = await fetch(
      `${API_BASE}/api/opportunities/${encodeURIComponent(String(clusterId))}`,
      {
        cache: "no-store",
        headers: { Accept: "application/json" },
        signal: AbortSignal.timeout(requestTimeoutMs()),
      },
    );
    if (resp.status === 404) {
      return { kind: "not_found" };
    }
    if (!resp.ok) {
      console.error(`[opportunity] api status=${resp.status}`);
      return { kind: "error" };
    }
    const body: unknown = await resp.json();
    if (!isOpportunityBriefResponse(body)) {
      console.error("[opportunity] api returned unexpected shape");
      return { kind: "error" };
    }
    return { kind: "ok", data: body };
  } catch (err) {
    console.error(
      `[opportunity] api error=${err instanceof Error ? err.name : "unknown"}`,
    );
    return { kind: "error" };
  }
}

/** 读取公开的导出/分享配置（前端有效期选项与开关）；失败返回 null，由调用方展示不可用。 */
export async function getExportConfig(): Promise<PublicExportConfig | null> {
  try {
    const resp = await fetch(`${API_BASE}/api/export/config`, {
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal: AbortSignal.timeout(requestTimeoutMs()),
    });
    if (!resp.ok) {
      return null;
    }
    const body = (await resp.json()) as Partial<PublicExportConfig>;
    if (
      typeof body.enabled !== "boolean" ||
      typeof body.share_ttl_days !== "number" ||
      typeof body.share_min_ttl_days !== "number" ||
      typeof body.share_max_ttl_days !== "number" ||
      !Array.isArray(body.share_option_days)
    ) {
      return null;
    }
    return body as PublicExportConfig;
  } catch {
    return null;
  }
}

/** 按只读分享 token 拉取机会简报；404 单独返回 not_found，失败/结构异常返回 error。 */
export async function getSharedOpportunity(
  token: string,
): Promise<SharedOpportunityFetchResult> {
  try {
    const resp = await fetch(
      `${API_BASE}/api/shared/opportunities/${encodeURIComponent(token)}`,
      {
        cache: "no-store",
        headers: { Accept: "application/json" },
        signal: AbortSignal.timeout(requestTimeoutMs()),
      },
    );
    if (resp.status === 404) {
      return { kind: "not_found" };
    }
    if (!resp.ok) {
      console.error(`[share] api status=${resp.status}`);
      return { kind: "error" };
    }
    const body: unknown = await resp.json();
    if (typeof body !== "object" || body === null) {
      console.error("[share] api returned unexpected shape");
      return { kind: "error" };
    }
    const record = body as Record<string, unknown>;
    if (
      record.shared !== true ||
      typeof record.expires_at !== "string" ||
      !isOpportunityBriefResponse(record.brief)
    ) {
      console.error("[share] api returned unexpected shape");
      return { kind: "error" };
    }
    return { kind: "ok", data: record as unknown as SharedOpportunityResponse };
  } catch (err) {
    console.error(`[share] api error=${err instanceof Error ? err.name : "unknown"}`);
    return { kind: "error" };
  }
}

/** 拉取需求卡证据链分页；失败返回 null 由证据区块降级。 */
export async function getClusterEvidence(
  clusterId: number | string,
  params: { rating?: number | null; page?: number | null } = {},
): Promise<ClusterEvidenceResponse | null> {
  try {
    const query = new URLSearchParams();
    if (params.rating !== null && params.rating !== undefined) {
      query.set("rating", String(params.rating));
    }
    if (params.page && params.page > 1) {
      query.set("page", String(params.page));
    }
    const qs = query.toString();
    const resp = await fetch(
      `${API_BASE}/api/clusters/${encodeURIComponent(String(clusterId))}/evidence${qs ? `?${qs}` : ""}`,
      {
        cache: "no-store",
        headers: { Accept: "application/json" },
        signal: AbortSignal.timeout(requestTimeoutMs()),
      },
    );
    if (!resp.ok) {
      console.error(`[cluster] evidence api status=${resp.status}`);
      return null;
    }
    const body: unknown = await resp.json();
    if (!isClusterEvidenceResponse(body)) {
      console.error("[cluster] evidence api returned unexpected shape");
      return null;
    }
    return body;
  } catch (err) {
    console.error(`[cluster] evidence api error=${err instanceof Error ? err.name : "unknown"}`);
    return null;
  }
}

function isSearchBase(body: Record<string, unknown>): body is SearchBaseResponse & Record<string, unknown> {
  return (
    typeof body.query === "string" &&
    (body.intent === "product" ||
      body.intent === "verify_hypothesis" ||
      body.intent === "explore") &&
    typeof body.intent_confidence === "number" &&
    (body.intent_source === "scored" || body.intent_source === "fallback") &&
    isNullableString(body.data_cutoff)
  );
}

function isClusterList(value: unknown): boolean {
  return (
    Array.isArray(value) &&
    value.every(
      (item) =>
        isRecord(item) &&
        typeof item.id === "number" &&
        typeof item.title === "string" &&
        (item.gap_score === null || typeof item.gap_score === "number") &&
        typeof item.evidence_count === "number" &&
        typeof item.product_count === "number",
    )
  );
}

function isSearchConclusion(value: unknown): value is SearchConclusion {
  return isRecord(value) && typeof value.text === "string" && typeof value.fallback === "boolean";
}

function isSearchEvidenceArray(value: unknown): value is SearchEvidenceItem[] {
  return (
    Array.isArray(value) &&
    value.every(
      (item) =>
        isRecord(item) &&
        typeof item.id === "number" &&
        typeof item.product_id === "number" &&
        typeof item.product_name === "string" &&
        (item.rating === null || typeof item.rating === "number") &&
        typeof item.review_date === "string" &&
        typeof item.summary_60 === "string" &&
        typeof item.source_url === "string",
    )
  );
}

function isSearchProductOptions(value: unknown): value is SearchProductOption[] {
  return (
    Array.isArray(value) &&
    value.every(
      (item) => isRecord(item) && typeof item.id === "number" && typeof item.name === "string",
    )
  );
}

function isSearchResponse(value: unknown): value is SearchResponse {
  if (!isRecord(value) || !isSearchBase(value)) {
    return false;
  }
  if (value.intent === "product") {
    return (
      isRecord(value.product) &&
      typeof value.product.id === "number" &&
      typeof value.product.name === "string" &&
      typeof value.redirect_url === "string" &&
      value.redirect_url.startsWith("/")
    );
  }
  if (value.intent === "verify_hypothesis") {
    return (
      isSearchConclusion(value.conclusion) &&
      (value.landscape === null ||
        (isRecord(value.landscape) && typeof value.landscape.text === "string")) &&
      isSearchEvidenceArray(value.evidence) &&
      isClusterList(value.clusters) &&
      isClusterList(value.closest_clusters) &&
      typeof value.correction_enabled === "boolean" &&
      isSearchProductOptions(value.product_options) &&
      typeof value.watch_cta_enabled === "boolean"
    );
  }
  return (
    (value.category === null ||
      (isRecord(value.category) &&
        typeof value.category.id === "number" &&
        typeof value.category.code === "string" &&
        typeof value.category.name === "string")) &&
    isSearchConclusion(value.track_judgment) &&
    isClusterList(value.clusters) &&
    isClusterList(value.closest_clusters)
  );
}

/** 调用公开搜索接口；失败/超时/结构异常统一返回 error，由页面进入降级态。 */
export async function getSearch(query: string): Promise<SearchFetchResult> {
  try {
    const resp = await fetch(`${API_BASE}/api/search?q=${encodeURIComponent(query)}`, {
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal: AbortSignal.timeout(requestTimeoutMs()),
    });
    if (!resp.ok) {
      console.error(`[search] api status=${resp.status}`);
      return { kind: "error" };
    }
    const body: unknown = await resp.json();
    if (!isSearchResponse(body)) {
      console.error("[search] api returned unexpected shape");
      return { kind: "error" };
    }
    return { kind: "ok", data: body };
  } catch (err) {
    console.error(`[search] api error=${err instanceof Error ? err.name : "unknown"}`);
    return { kind: "error" };
  }
}


function isUpdateLogItem(value: unknown): value is UpdateLogItem {
  if (!isRecord(value)) {
    return false;
  }
  const sourceAdded = value.source_added;
  return (
    typeof value.id === "number" &&
    typeof value.log_date === "string" &&
    (value.data_cutoff === null || typeof value.data_cutoff === "string") &&
    isRecord(sourceAdded) &&
    Object.values(sourceAdded).every((count) => typeof count === "number") &&
    typeof value.new_clusters === "number" &&
    typeof value.published_clusters === "number" &&
    typeof value.generated_at === "string"
  );
}

/** 拉取最新更新日志；失败/超时/结构异常返回 null（页脚不编造数字）。 */
export async function getLatestUpdateLog(): Promise<UpdateLogItem | null> {
  try {
    const resp = await fetch(`${API_BASE}/api/update-log/latest`, {
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal: AbortSignal.timeout(requestTimeoutMs()),
    });
    if (!resp.ok) {
      console.error(`[update-log] api status=${resp.status}`);
      return null;
    }
    const body: unknown = await resp.json();
    if (!isRecord(body) || !("item" in body)) {
      console.error("[update-log] api returned unexpected shape");
      return null;
    }
    if (body.item === null) {
      return null;
    }
    if (!isUpdateLogItem(body.item)) {
      console.error("[update-log] item shape invalid");
      return null;
    }
    return body.item;
  } catch (err) {
    console.error(`[update-log] api error=${err instanceof Error ? err.name : "unknown"}`);
    return null;
  }
}

/** 页脚用：短 TTL 进程内缓存（随公共缓存失效清空）。 */
export async function getLatestUpdateLogCached(): Promise<UpdateLogItem | null> {
  return ssrCacheGetOrLoad("update-log:latest", 30_000, getLatestUpdateLog, () => true);
}
