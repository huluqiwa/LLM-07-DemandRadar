import { NextResponse } from "next/server";

import {
  forwardToBackend,
  rejectJson,
  requireSameOrigin,
} from "@/lib/engagement-proxy";

export async function DELETE(
  request: Request,
  context: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const forbidden = requireSameOrigin(request);
  if (forbidden) {
    return forbidden;
  }
  const { id } = await context.params;
  if (!/^[1-9]\d{0,18}$/.test(id)) {
    return rejectJson(request, 422, "invalid_request", "分享编号不合法");
  }
  return forwardToBackend(request, `/api/shares/${id}`, {
    method: "DELETE",
    timeoutMs: 10_000,
  });
}
