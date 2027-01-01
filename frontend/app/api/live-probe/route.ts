import { NextResponse } from "next/server";

import { forwardToBackend } from "@/lib/engagement-proxy";

function proxyTimeoutMs(): number {
  const raw = Number(process.env.LIVE_PROBE_PROXY_TIMEOUT_MS ?? "8000");
  return Number.isFinite(raw) && raw > 0 ? raw : 8000;
}

export async function GET(request: Request): Promise<NextResponse> {
  const url = new URL(request.url);
  const q = url.searchParams.get("q") ?? "";
  return forwardToBackend(request, `/api/live-probe?q=${encodeURIComponent(q)}`, {
    method: "GET",
    timeoutMs: proxyTimeoutMs(),
  });
}
