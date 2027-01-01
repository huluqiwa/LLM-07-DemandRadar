/** DR-047 后台采集目录：SSR 初始列表与类型（写操作走客户端 authFetch）。 */

export type CatalogSample = {
  reviews_30d: number | null;
  capped: boolean;
  coverage_start: string | null;
  coverage_end: string | null;
  source: string;
};

export type CatalogSearchItem = {
  track_id: number;
  name: string;
  seller: string | null;
  bundle_id: string | null;
  avg_rating: number | null;
  rating_count: number | null;
  artwork_url: string | null;
  already_added_product_id: number | null;
  collect_enabled: boolean | null;
  sample: CatalogSample | null;
  sample_error: string | null;
};

export type CatalogProduct = {
  id: number;
  track_id: number;
  name: string;
  category_code: string | null;
  category_name: string | null;
  collect_enabled: boolean;
  is_active: boolean;
  avg_rating: number | null;
  rating_count: number | null;
  coverage_start: string | null;
  coverage_end: string | null;
  last_collected_at: string | null;
  last_collect_status: string;
  last_collect_error: string | null;
};

export type CatalogList = {
  items: CatalogProduct[];
  page: number;
  size: number;
  total: number;
  total_pages: number;
};

export type CatalogCategory = { code: string; name: string; is_active: boolean };

export type CatalogInitial =
  | { kind: "ok"; list: CatalogList; categories: CatalogCategory[] }
  | { kind: "error" };

const API_BASE =
  process.env.API_INTERNAL_BASE ??
  process.env.NEXT_PUBLIC_API_BASE ??
  "http://127.0.0.1:8000";

function timeoutMs(): number {
  const raw = Number(process.env.API_FETCH_TIMEOUT_MS ?? "3000");
  return Number.isFinite(raw) && raw > 0 ? raw : 3000;
}

async function adminGet(path: string, cookieHeader: string): Promise<unknown> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (cookieHeader) {
    headers.Cookie = cookieHeader;
  }
  const resp = await fetch(`${API_BASE}${path}`, {
    cache: "no-store",
    headers,
    signal: AbortSignal.timeout(timeoutMs()),
  });
  if (!resp.ok) {
    throw new Error(`admin api ${resp.status}`);
  }
  return resp.json();
}

function isList(value: unknown): value is CatalogList {
  if (typeof value !== "object" || value === null) return false;
  const body = value as Record<string, unknown>;
  return (
    Array.isArray(body.items) &&
    typeof body.page === "number" &&
    typeof body.size === "number" &&
    typeof body.total === "number" &&
    typeof body.total_pages === "number"
  );
}

/** SSR 读取目录首页与品类；失败返回 error，不抛裸错。 */
export async function fetchAdminCatalog(cookieHeader: string): Promise<CatalogInitial> {
  try {
    const [rawList, rawCategories] = await Promise.all([
      adminGet("/api/admin/catalog?page=1&size=100", cookieHeader),
      adminGet("/api/admin/catalog/categories", cookieHeader),
    ]);
    if (!isList(rawList) || !Array.isArray(rawCategories)) {
      return { kind: "error" };
    }
    return {
      kind: "ok",
      list: rawList,
      categories: rawCategories as CatalogCategory[],
    };
  } catch {
    return { kind: "error" };
  }
}
