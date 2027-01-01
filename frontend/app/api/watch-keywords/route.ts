import { NextResponse } from "next/server";

import {
  forwardToBackend,
  readJsonRequest,
  requireSameOrigin,
} from "@/lib/engagement-proxy";

export async function GET(request: Request): Promise<NextResponse> {
  return forwardToBackend(request, "/api/watch-keywords", { method: "GET" });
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
  return forwardToBackend(request, "/api/watch-keywords", {
    method: "POST",
    body: parsed.raw,
    idempotencyKey: request.headers.get("idempotency-key"),
  });
}
