import { NextResponse } from "next/server";

import { forwardToBackend, requireSameOrigin } from "@/lib/engagement-proxy";

export async function DELETE(
  request: Request,
  context: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const forbidden = requireSameOrigin(request);
  if (forbidden) {
    return forbidden;
  }
  const { id } = await context.params;
  return forwardToBackend(request, `/api/watch-keywords/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}
