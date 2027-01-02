import { NextResponse } from "next/server";

import { forwardToBackend } from "@/lib/engagement-proxy";

export async function GET(request: Request): Promise<NextResponse> {
  return forwardToBackend(request, "/api/export/config", {
    method: "GET",
    timeoutMs: 5_000,
  });
}
