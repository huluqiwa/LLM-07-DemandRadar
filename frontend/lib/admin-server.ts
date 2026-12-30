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
