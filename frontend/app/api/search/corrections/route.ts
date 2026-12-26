import { NextResponse } from "next/server";

const API_BASE =
  process.env.API_INTERNAL_BASE ??
  process.env.NEXT_PUBLIC_API_BASE ??
  "http://127.0.0.1:8000";

function requestTimeoutMs(): number {
  const raw = Number(process.env.API_FETCH_TIMEOUT_MS ?? "3000");
  return Number.isFinite(raw) && raw > 0 ? raw : 3000;
}

/** 搜索纠错代理：浏览器只访问同源 /api/search/corrections，转发到内部 API 并透传客户端 IP。 */
export async function POST(request: Request) {
  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return NextResponse.json(
      { code: "invalid_request", message: "请求参数不合法" },
      { status: 422 },
    );
  }

  const forwarded = request.headers.get("x-forwarded-for")?.trim();
  const realIp = request.headers.get("x-real-ip")?.trim();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  if (forwarded) {
    headers["x-forwarded-for"] = forwarded;
  } else if (realIp) {
    headers["x-forwarded-for"] = realIp;
  } else {
    headers["x-forwarded-for"] = "unknown";
  }

  try {
    const upstream = await fetch(`${API_BASE}/api/search/corrections`, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      cache: "no-store",
      signal: AbortSignal.timeout(requestTimeoutMs()),
    });
    const contentType = upstream.headers.get("content-type") ?? "application/json";
    const text = await upstream.text();
    return new NextResponse(text, {
      status: upstream.status,
      headers: { "Content-Type": contentType, "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json(
      { code: "search_correction_unavailable", message: "提交暂未成功，请稍后重试" },
      { status: 502 },
    );
  }
}