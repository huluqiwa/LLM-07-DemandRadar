import { NextResponse } from "next/server";

import {
  forwardToBackend,
  readJsonRequest,
  rejectJson,
  requireSameOrigin,
} from "@/lib/engagement-proxy";

function validClusterId(raw: string | null): number | null {
  if (raw === null || !/^[1-9]\d{0,18}$/.test(raw)) {
    return null;
  }
  const value = Number(raw);
  return Number.isSafeInteger(value) ? value : null;
}

export async function GET(request: Request): Promise<NextResponse> {
  const url = new URL(request.url);
  const clusterId = validClusterId(url.searchParams.get("cluster_id"));
  if (clusterId === null) {
    return rejectJson(request, 422, "invalid_request", "需求簇编号不合法");
  }
  return forwardToBackend(request, `/api/opportunities/${clusterId}/shares`, {
    method: "GET",
    timeoutMs: 10_000,
  });
}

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
  const expiresDays = body.expires_days;
  if (
    typeof clusterId !== "number" ||
    !Number.isInteger(clusterId) ||
    clusterId < 1 ||
    (expiresDays !== undefined &&
      expiresDays !== null &&
      (typeof expiresDays !== "number" ||
        !Number.isInteger(expiresDays) ||
        expiresDays < 1 ||
        expiresDays > 365))
  ) {
    return rejectJson(request, 422, "invalid_request", "分享参数不合法");
  }
  const payload: Record<string, unknown> = {};
  if (expiresDays !== undefined && expiresDays !== null) {
    payload.expires_days = expiresDays;
  }
  return forwardToBackend(request, `/api/opportunities/${clusterId}/shares`, {
    method: "POST",
    body: JSON.stringify(payload),
    timeoutMs: 10_000,
  });
}
