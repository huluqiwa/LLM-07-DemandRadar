import { NextResponse } from "next/server";

import {
  forwardToBackend,
  readJsonRequest,
  requireSameOrigin,
} from "@/lib/engagement-proxy";

export async function GET(request: Request): Promise<NextResponse> {
  return forwardToBackend(request, "/api/on-demand-jobs", { method: "GET" });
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
  return forwardToBackend(request, "/api/on-demand-jobs", {
    method: "POST",
    body: parsed.raw,
    timeoutMs: 10_000,
  });
}
