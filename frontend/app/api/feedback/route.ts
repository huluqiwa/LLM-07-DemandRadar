import { NextResponse } from "next/server";

import {
  forwardToBackend,
  readJsonRequest,
  requireSameOrigin,
} from "@/lib/engagement-proxy";

export async function POST(request: Request): Promise<NextResponse> {
  const forbidden = requireSameOrigin(request);
  if (forbidden) {
    return forbidden;
  }
  const parsed = await readJsonRequest(request);
  if (!parsed.ok) {
    return parsed.response;
  }
  return forwardToBackend(request, "/api/feedback", {
    method: "POST",
    body: parsed.raw,
    idempotencyKey: request.headers.get("idempotency-key"),
  });
}
