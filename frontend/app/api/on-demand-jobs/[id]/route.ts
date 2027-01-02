import { NextResponse } from "next/server";

import { forwardToBackend } from "@/lib/engagement-proxy";

export async function GET(
  request: Request,
  context: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const { id } = await context.params;
  return forwardToBackend(request, `/api/on-demand-jobs/${encodeURIComponent(id)}`, {
    method: "GET",
    timeoutMs: 8_000,
  });
}
