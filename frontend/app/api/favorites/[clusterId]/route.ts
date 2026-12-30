import { NextResponse } from "next/server";

import {
  forwardToBackend,
  rejectJson,
  requireSameOrigin,
} from "@/lib/engagement-proxy";

export async function DELETE(
  request: Request,
  context: { params: Promise<{ clusterId: string }> },
): Promise<NextResponse> {
  const forbidden = requireSameOrigin(request);
  if (forbidden) {
    return forbidden;
  }
  const { clusterId } = await context.params;
  if (!/^[1-9]\d{0,18}$/.test(clusterId)) {
    return rejectJson(request, 422, "invalid_request", "需求簇编号不合法");
  }
  return forwardToBackend(request, `/api/favorites/${clusterId}`, { method: "DELETE" });
}
