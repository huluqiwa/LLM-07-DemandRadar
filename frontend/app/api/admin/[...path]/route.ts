/** 后台管理接口同源代理（DR-043/044/045/047）：白名单 clusters*、themes*、intent-terms*、tasks*、logs*、catalog*，校验同源/JSON/体积并透传 Cookie/trace。 */

import { NextResponse } from "next/server";

import { adminBodyLimit } from "@/lib/auth-proxy";
import {
  forwardToBackend,
  readJsonRequest,
  rejectJson,
  requireSameOrigin,
} from "@/lib/engagement-proxy";

const SEGMENT_PATTERN = /^[A-Za-z0-9_-]+$/;
const ALLOWED_SECTIONS = new Set(["clusters", "themes", "intent-terms", "tasks", "logs", "catalog", "evidence-tags"]);

async function buildBackendPath(
  request: Request,
  context: { params: Promise<{ path: string[] }> },
): Promise<{ ok: true; path: string } | { ok: false; response: NextResponse }> {
  const { path } = await context.params;
  if (!Array.isArray(path) || path.length === 0 || !ALLOWED_SECTIONS.has(path[0])) {
    return { ok: false, response: rejectJson(request, 404, "not_found", "接口不存在") };
  }
  if (!path.every((segment) => SEGMENT_PATTERN.test(segment))) {
    return { ok: false, response: rejectJson(request, 422, "invalid_request", "路径不合法") };
  }
  const search = new URL(request.url).search;
  return { ok: true, path: `/api/admin/${path.join("/")}${search}` };
}

export async function GET(
  request: Request,
  context: { params: Promise<{ path: string[] }> },
): Promise<NextResponse> {
  const target = await buildBackendPath(request, context);
  if (!target.ok) {
    return target.response;
  }
  return forwardToBackend(request, target.path, { method: "GET" });
}

async function writeProxy(
  request: Request,
  context: { params: Promise<{ path: string[] }> },
  method: "POST" | "PATCH",
): Promise<NextResponse> {
  const target = await buildBackendPath(request, context);
  if (!target.ok) {
    return target.response;
  }
  const forbidden = requireSameOrigin(request);
  if (forbidden) {
    return forbidden;
  }
  const parsed = await readJsonRequest(request, adminBodyLimit());
  if (!parsed.ok) {
    return parsed.response;
  }
  const timeoutMs = target.path.includes("/dryrun") ? 15_000 : undefined;
  return forwardToBackend(request, target.path, { method, body: parsed.raw, timeoutMs });
}

export function POST(
  request: Request,
  context: { params: Promise<{ path: string[] }> },
): Promise<NextResponse> {
  return writeProxy(request, context, "POST");
}

export function PATCH(
  request: Request,
  context: { params: Promise<{ path: string[] }> },
): Promise<NextResponse> {
  return writeProxy(request, context, "PATCH");
}
