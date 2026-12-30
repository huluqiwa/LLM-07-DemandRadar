import { NextResponse } from "next/server";

import {
  forwardToBackend,
  readJsonRequest,
  requireSameOrigin,
} from "@/lib/engagement-proxy";

export async function DELETE(request: Request): Promise<NextResponse> {
  const forbidden = requireSameOrigin(request);
  if (forbidden) {
    return forbidden;
  }
  const parsed = await readJsonRequest(request);
  if (!parsed.ok) {
    return parsed.response;
  }
  return forwardToBackend(request, "/api/auth/account", {
    method: "DELETE",
    body: parsed.raw,
  });
}
