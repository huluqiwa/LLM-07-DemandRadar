import { NextResponse } from "next/server";

import {
  forwardToBackend,
  readJsonRequest,
  rejectJson,
  requireSameOrigin,
} from "@/lib/engagement-proxy";

const FORMATS = new Set(["markdown", "json", "pdf"]);

export async function POST(request: Request): Promise<NextResponse> {
  const forbidden = requireSameOrigin(request);
  if (forbidden) {
    return forbidden;
  }
  const parsed = await readJsonRequest(request);
  if (!parsed.ok) {
    return parsed.response;
  }
  let body: Record<string, unknown>;
  try {
    const decoded: unknown = JSON.parse(parsed.raw);
    if (typeof decoded !== "object" || decoded === null || Array.isArray(decoded)) {
      return rejectJson(request, 422, "invalid_request", "请求参数不合法");
    }
    body = decoded as Record<string, unknown>;
  } catch {
    return rejectJson(request, 422, "invalid_request", "请求参数不合法");
  }
  const clusterId = body.cluster_id;
  const format = body.format;
  if (
    typeof clusterId !== "number" ||
    !Number.isInteger(clusterId) ||
    clusterId < 1 ||
    typeof format !== "string" ||
    !FORMATS.has(format)
  ) {
    return rejectJson(request, 422, "invalid_request", "导出参数不合法");
  }
  return forwardToBackend(request, `/api/opportunities/${clusterId}/exports`, {
    method: "POST",
    body: JSON.stringify({ format }),
    timeoutMs: 10_000,
  });
}
