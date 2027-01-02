/** 运营后台服务端读接口（DR-042）：用当前管理员 Cookie 拉取待处理反馈。 */

export type AdminFeedbackItem = {
  id: number;
  target_type: string;
  target_id: number | null;
  content: string;
  status: string;
  created_at: string;
};

export type AdminFeedbackListResult =
  | { kind: "ok"; items: AdminFeedbackItem[]; total: number }
  | { kind: "error" };

const API_BASE =
  process.env.API_INTERNAL_BASE ??
  process.env.NEXT_PUBLIC_API_BASE ??
  "http://127.0.0.1:8000";

function timeoutMs(): number {
  const raw = Number(process.env.API_FETCH_TIMEOUT_MS ?? "3000");
  return Number.isFinite(raw) && raw > 0 ? raw : 3000;
}

function isItem(value: unknown): value is AdminFeedbackItem {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const item = value as Record<string, unknown>;
  return (
    typeof item.id === "number" &&
    typeof item.target_type === "string" &&
    (item.target_id === null || typeof item.target_id === "number") &&
    typeof item.content === "string" &&
    typeof item.status === "string" &&
    typeof item.created_at === "string"
  );
}

/** 拉取待处理反馈列表（默认 20 条）；失败或结构异常返回 error，不抛裸错。 */
export async function fetchPendingFeedback(cookieHeader: string): Promise<AdminFeedbackListResult> {
  try {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (cookieHeader) {
      headers.Cookie = cookieHeader;
    }
    const resp = await fetch(`${API_BASE}/api/admin/feedback`, {
      cache: "no-store",
      headers,
      signal: AbortSignal.timeout(timeoutMs()),
    });
    if (!resp.ok) {
      return { kind: "error" };
    }
    const body: unknown = await resp.json();
    if (
      typeof body !== "object" ||
      body === null ||
      !Array.isArray((body as Record<string, unknown>).items) ||
      typeof (body as Record<string, unknown>).total !== "number" ||
      !(body as { items: unknown[] }).items.every(isItem)
    ) {
      return { kind: "error" };
    }
    const parsed = body as { items: AdminFeedbackItem[]; total: number };
    return { kind: "ok", items: parsed.items, total: parsed.total };
  } catch {
    return { kind: "error" };
  }
}

/** DR-043 后台簇审核类型（与 backend/app/schemas/admin_clusters.py 对齐）。 */
export type AdminClusterListItem = {
  id: number;
  title: string;
  status: string;
  version: number;
  evidence_count: number;
  product_count: number;
  coverage_start: string | null;
  coverage_end: string | null;
  gap_score: number | null;
  trend: string | null;
  signal_level: string | null;
  published_at: string | null;
  published_by: number | null;
  published_version: number | null;
  gate_blockers: string[];
};

export type AdminClusterListResponse = {
  items: AdminClusterListItem[];
  page: number;
  size: number;
  total: number;
  total_pages: number;
};

export type AdminClusterFields = {
  id: number;
  title: string;
  one_liner: string | null;
  category_id: number | null;
  category_name: string | null;
  theme_id: number | null;
  theme_name: string | null;
  scene_tags: string[];
  audience_tags: string[];
  counter_evidence: string | null;
  status: string;
  version: number;
  gap_score: number | null;
  signal_level: string | null;
  trend: string | null;
  evidence_count: number;
  product_count: number;
  coverage_start: string | null;
  coverage_end: string | null;
  published_at: string | null;
  published_by: number | null;
  gate_blockers: string[];
};

export type AdminClusterMemberItem = {
  evidence_id: number;
  product_id: number;
  product_name: string;
  summary_60: string;
  rating: number | null;
  review_date: string;
  theme_id: number | null;
};

export type AdminClusterVersionItem = {
  version: number;
  published_at: string;
  published_by: number | null;
};

export type AdminClusterLatestPublished = {
  version: number;
  published_at: string;
  published_by: number | null;
  published_by_email: string | null;
};

export type AdminClusterDetailResponse = {
  cluster: AdminClusterFields;
  latest_published: AdminClusterLatestPublished | null;
  members: AdminClusterMemberItem[];
  versions: AdminClusterVersionItem[];
};

export type AdminClustersFetchResult =
  | { kind: "ok"; data: AdminClusterListResponse }
  | { kind: "error" };

export type AdminClusterDetailFetchResult =
  | { kind: "ok"; data: AdminClusterDetailResponse }
  | { kind: "not_found" }
  | { kind: "error" };

function isAdminListResponse(value: unknown): value is AdminClusterListResponse {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const body = value as Record<string, unknown>;
  return (
    Array.isArray(body.items) &&
    typeof body.page === "number" &&
    typeof body.size === "number" &&
    typeof body.total === "number" &&
    typeof body.total_pages === "number"
  );
}

function isAdminDetailResponse(value: unknown): value is AdminClusterDetailResponse {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const body = value as Record<string, unknown>;
  return (
    typeof body.cluster === "object" &&
    body.cluster !== null &&
    Array.isArray(body.members) &&
    Array.isArray(body.versions)
  );
}

/** 拉取后台簇审核列表（服务端页面首屏用）。 */
export async function fetchAdminClusters(
  cookieHeader: string,
  params: { status: string; q: string; page: number },
): Promise<AdminClustersFetchResult> {
  const query = new URLSearchParams({
    status: params.status,
    page: String(params.page),
  });
  if (params.q.trim()) {
    query.set("q", params.q.trim());
  }
  try {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (cookieHeader) {
      headers.Cookie = cookieHeader;
    }
    const resp = await fetch(`${API_BASE}/api/admin/clusters?${query.toString()}`, {
      cache: "no-store",
      headers,
      signal: AbortSignal.timeout(timeoutMs()),
    });
    if (!resp.ok) {
      return { kind: "error" };
    }
    const body: unknown = await resp.json();
    if (!isAdminListResponse(body)) {
      return { kind: "error" };
    }
    return { kind: "ok", data: body };
  } catch {
    return { kind: "error" };
  }
}

/** 拉取后台簇审核详情（服务端页面首屏用）。 */
export async function fetchAdminClusterDetail(
  cookieHeader: string,
  clusterId: number,
): Promise<AdminClusterDetailFetchResult> {
  try {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (cookieHeader) {
      headers.Cookie = cookieHeader;
    }
    const resp = await fetch(`${API_BASE}/api/admin/clusters/${clusterId}`, {
      cache: "no-store",
      headers,
      signal: AbortSignal.timeout(timeoutMs()),
    });
    if (resp.status === 404) {
      return { kind: "not_found" };
    }
    if (!resp.ok) {
      return { kind: "error" };
    }
    const body: unknown = await resp.json();
    if (!isAdminDetailResponse(body)) {
      return { kind: "error" };
    }
    return { kind: "ok", data: body };
  } catch {
    return { kind: "error" };
  }
}

/** DR-044 后台主题词表行（与 backend/app/schemas/vocab_admin.py 对齐）。 */
export type AdminThemeItem = {
  id: number;
  code: string;
  name: string;
  parent_id: number | null;
  keywords: string[];
  regex_patterns: string[];
  priority: number;
  is_active: boolean;
  matched_evidence_count: number;
  updated_at: string;
};

export type AdminThemesResponse = {
  items: AdminThemeItem[];
  pending_candidate_total: number;
};

export type AdminIntentTermItem = {
  id: number;
  term: string;
  term_type: "evaluative" | "category";
  category_id: number | null;
  category_name: string | null;
  weight: number;
  is_active: boolean;
  updated_at: string;
};

export type AdminCategoryOption = {
  id: number;
  code: string;
  name: string;
};

export type AdminIntentTermsResponse = {
  items: AdminIntentTermItem[];
  categories: AdminCategoryOption[];
};

export type AdminThemesFetchResult =
  | { kind: "ok"; data: AdminThemesResponse }
  | { kind: "unauthorized" }
  | { kind: "error" };

export type AdminIntentTermsFetchResult =
  | { kind: "ok"; data: AdminIntentTermsResponse }
  | { kind: "unauthorized" }
  | { kind: "error" };

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

function isAdminThemesResponse(value: unknown): value is AdminThemesResponse {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const body = value as Record<string, unknown>;
  return (
    Array.isArray(body.items) &&
    typeof body.pending_candidate_total === "number" &&
    body.items.every((item) => {
      if (typeof item !== "object" || item === null) {
        return false;
      }
      const row = item as Record<string, unknown>;
      return (
        typeof row.id === "number" &&
        typeof row.code === "string" &&
        typeof row.name === "string" &&
        (row.parent_id === null || typeof row.parent_id === "number") &&
        isStringArray(row.keywords) &&
        isStringArray(row.regex_patterns) &&
        typeof row.priority === "number" &&
        typeof row.is_active === "boolean" &&
        typeof row.matched_evidence_count === "number" &&
        typeof row.updated_at === "string"
      );
    })
  );
}

function isAdminIntentTermsResponse(
  value: unknown,
): value is AdminIntentTermsResponse {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const body = value as Record<string, unknown>;
  return (
    Array.isArray(body.items) &&
    Array.isArray(body.categories) &&
    body.categories.every((item) => {
      if (typeof item !== "object" || item === null) {
        return false;
      }
      const row = item as Record<string, unknown>;
      return (
        typeof row.id === "number" &&
        typeof row.code === "string" &&
        typeof row.name === "string"
      );
    }) &&
    body.items.every((item) => {
      if (typeof item !== "object" || item === null) {
        return false;
      }
      const row = item as Record<string, unknown>;
      return (
        typeof row.id === "number" &&
        typeof row.term === "string" &&
        (row.term_type === "evaluative" || row.term_type === "category") &&
        (row.category_id === null || typeof row.category_id === "number") &&
        (row.category_name === null || typeof row.category_name === "string") &&
        typeof row.weight === "number" &&
        typeof row.is_active === "boolean" &&
        typeof row.updated_at === "string"
      );
    })
  );
}

type AdminJsonResult =
  | { kind: "ok"; data: unknown }
  | { kind: "unauthorized" }
  | { kind: "error" };

async function fetchAdminJson(
  cookieHeader: string,
  path: string,
): Promise<AdminJsonResult> {
  try {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (cookieHeader) {
      headers.Cookie = cookieHeader;
    }
    const resp = await fetch(`${API_BASE}${path}`, {
      cache: "no-store",
      headers,
      signal: AbortSignal.timeout(timeoutMs()),
    });
    if (resp.status === 401 || resp.status === 403) {
      return { kind: "unauthorized" };
    }
    if (!resp.ok) {
      return { kind: "error" };
    }
    return { kind: "ok", data: await resp.json() };
  } catch {
    return { kind: "error" };
  }
}

/** 拉取后台主题词表（服务端页面首屏用）。 */
export async function fetchAdminThemes(
  cookieHeader: string,
): Promise<AdminThemesFetchResult> {
  const result = await fetchAdminJson(cookieHeader, "/api/admin/themes");
  if (result.kind !== "ok") {
    return result;
  }
  if (!isAdminThemesResponse(result.data)) {
    return { kind: "error" };
  }
  return { kind: "ok", data: result.data };
}

/** 拉取后台意图词表（服务端页面首屏用）。 */
export async function fetchAdminIntentTerms(
  cookieHeader: string,
): Promise<AdminIntentTermsFetchResult> {
  const result = await fetchAdminJson(cookieHeader, "/api/admin/intent-terms");
  if (result.kind !== "ok") {
    return result;
  }
  if (!isAdminIntentTermsResponse(result.data)) {
    return { kind: "error" };
  }
  return { kind: "ok", data: result.data };
}


/** DR-045 后台任务监控/更新日志类型（与 backend/app/schemas/tasks_admin.py 对齐）。 */
export type AdminTaskLastRun = {
  id: number;
  task_name: string;
  env: string;
  target_date: string | null;
  status: string;
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
  added_count: number;
  failed_pages: number[];
  error_message: string | null;
};

export type AdminTaskMonitorItem = {
  key: string;
  source: string;
  task_name: string;
  label: string;
  kind: string;
  rerun_enabled: boolean;
  last_run: AdminTaskLastRun | null;
  fail_streak: number;
  alert: boolean;
  last_success_at: string | null;
  coverage_start: string | null;
  coverage_end: string | null;
};

export type AdminTaskRecentRun = AdminTaskLastRun & { source: string | null };

export type AdminTasksResponse = {
  items: AdminTaskMonitorItem[];
  recent_runs: AdminTaskRecentRun[];
  generated_at: string;
};

export type AdminUpdateLogItem = {
  id: number;
  log_date: string;
  data_cutoff: string | null;
  source_added: Record<string, number>;
  new_clusters: number;
  published_clusters: number;
  generated_at: string;
};

export type AdminLogsResponse = {
  items: AdminUpdateLogItem[];
  total: number;
};

export type AdminTasksFetchResult =
  | { kind: "ok"; data: AdminTasksResponse }
  | { kind: "unauthorized" }
  | { kind: "error" };

export type AdminLogsFetchResult =
  | { kind: "ok"; data: AdminLogsResponse }
  | { kind: "unauthorized" }
  | { kind: "error" };

function isTaskLastRun(value: unknown): value is AdminTaskLastRun {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const row = value as Record<string, unknown>;
  return (
    typeof row.id === "number" &&
    typeof row.task_name === "string" &&
    typeof row.env === "string" &&
    (row.target_date === null || typeof row.target_date === "string") &&
    typeof row.status === "string" &&
    typeof row.started_at === "string" &&
    (row.finished_at === null || typeof row.finished_at === "string") &&
    (row.duration_ms === null || typeof row.duration_ms === "number") &&
    typeof row.added_count === "number" &&
    Array.isArray(row.failed_pages) &&
    (row.error_message === null || typeof row.error_message === "string")
  );
}

function isAdminTasksResponse(value: unknown): value is AdminTasksResponse {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const body = value as Record<string, unknown>;
  return (
    Array.isArray(body.items) &&
    body.items.every((item) => {
      if (typeof item !== "object" || item === null) {
        return false;
      }
      const row = item as Record<string, unknown>;
      return (
        typeof row.key === "string" &&
        typeof row.source === "string" &&
        typeof row.task_name === "string" &&
        typeof row.label === "string" &&
        typeof row.kind === "string" &&
        typeof row.rerun_enabled === "boolean" &&
        (row.last_run === null || isTaskLastRun(row.last_run)) &&
        typeof row.fail_streak === "number" &&
        typeof row.alert === "boolean" &&
        (row.last_success_at === null || typeof row.last_success_at === "string") &&
        (row.coverage_start === null || typeof row.coverage_start === "string") &&
        (row.coverage_end === null || typeof row.coverage_end === "string")
      );
    }) &&
    Array.isArray(body.recent_runs) &&
    body.recent_runs.every(
      (run) =>
        isTaskLastRun(run) &&
        ((run as unknown as Record<string, unknown>).source === null ||
          typeof (run as unknown as Record<string, unknown>).source === "string"),
    ) &&
    typeof body.generated_at === "string"
  );
}

function isUpdateLogItem(value: unknown): value is AdminUpdateLogItem {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const row = value as Record<string, unknown>;
  const sourceAdded = row.source_added;
  return (
    typeof row.id === "number" &&
    typeof row.log_date === "string" &&
    (row.data_cutoff === null || typeof row.data_cutoff === "string") &&
    typeof sourceAdded === "object" &&
    sourceAdded !== null &&
    Object.values(sourceAdded as Record<string, unknown>).every(
      (count) => typeof count === "number",
    ) &&
    typeof row.new_clusters === "number" &&
    typeof row.published_clusters === "number" &&
    typeof row.generated_at === "string"
  );
}

function isAdminLogsResponse(value: unknown): value is AdminLogsResponse {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const body = value as Record<string, unknown>;
  return (
    Array.isArray(body.items) &&
    body.items.every(isUpdateLogItem) &&
    typeof body.total === "number"
  );
}

/** 拉取后台任务监控总览（服务端首屏用）。 */
export async function fetchAdminTasks(
  cookieHeader: string,
): Promise<AdminTasksFetchResult> {
  const result = await fetchAdminJson(cookieHeader, "/api/admin/tasks");
  if (result.kind !== "ok") {
    return result;
  }
  if (!isAdminTasksResponse(result.data)) {
    return { kind: "error" };
  }
  return { kind: "ok", data: result.data };
}

/** 拉取后台更新日志列表（服务端首屏用）。 */
export async function fetchAdminLogs(
  cookieHeader: string,
): Promise<AdminLogsFetchResult> {
  const result = await fetchAdminJson(cookieHeader, "/api/admin/logs");
  if (result.kind !== "ok") {
    return result;
  }
  if (!isAdminLogsResponse(result.data)) {
    return { kind: "error" };
  }
  return { kind: "ok", data: result.data };
}

/** DR-053 后台结构化标签类型。 */
export type AdminEvidenceTagItem = {
  id: number;
  evidence_id: number;
  tag_type: string;
  tag_label: string;
  value: string;
  quote_60: string;
  confidence: string;
  method: string;
  status: string;
  product_name: string;
  summary_60: string;
  rating: number | null;
  review_date: string;
  created_at: string;
};

export type AdminEvidenceTagListResult =
  | { kind: "ok"; items: AdminEvidenceTagItem[]; total: number }
  | { kind: "error" };

function isAdminEvidenceTag(value: unknown): value is AdminEvidenceTagItem {
  if (typeof value !== "object" || value === null) return false;
  const item = value as Record<string, unknown>;
  return (
    typeof item.id === "number" &&
    typeof item.evidence_id === "number" &&
    typeof item.tag_type === "string" &&
    typeof item.tag_label === "string" &&
    typeof item.value === "string" &&
    typeof item.quote_60 === "string" &&
    typeof item.confidence === "string" &&
    typeof item.method === "string" &&
    typeof item.status === "string" &&
    typeof item.product_name === "string" &&
    typeof item.summary_60 === "string" &&
    (item.rating === null || typeof item.rating === "number") &&
    typeof item.review_date === "string" &&
    typeof item.created_at === "string"
  );
}

/** 拉取后台结构化标签列表（默认 pending）。 */
export async function fetchAdminEvidenceTags(
  cookieHeader: string,
  status = "pending",
): Promise<AdminEvidenceTagListResult> {
  const result = await fetchAdminJson(
    cookieHeader,
    "/api/admin/evidence-tags?status=" + encodeURIComponent(status) + "&limit=100",
  );
  if (result.kind !== "ok") return { kind: "error" };
  const body = result.data as Record<string, unknown>;
  if (
    typeof body !== "object" ||
    body === null ||
    !Array.isArray(body.items) ||
    !body.items.every(isAdminEvidenceTag) ||
    typeof body.total !== "number"
  ) {
    return { kind: "error" };
  }
  return { kind: "ok", items: body.items, total: body.total };
}
