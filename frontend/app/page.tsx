/**
 * 首页占位页（DR-001 只做骨架验证）。
 * 真正的榜单首页在 DR-031 实现；这里只做一件事：证明前端能拿到后端状态。
 */

// 服务端渲染走容器内网地址（api:8000），浏览器侧才用宿主地址；两者分开配置，避免容器里
// 访问 127.0.0.1 打到自己身上
const API_BASE =
  process.env.API_INTERNAL_BASE ?? process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000";

export const dynamic = "force-dynamic";

type ApiState = { ok: boolean; detail: string };

async function probeApi(): Promise<ApiState> {
  try {
    const resp = await fetch(`${API_BASE}/livez`, { cache: "no-store" });
    if (!resp.ok) {
      return { ok: false, detail: `后端返回 ${resp.status}` };
    }
    const body = (await resp.json()) as { status?: string };
    return { ok: body.status === "ok", detail: `后端存活：${body.status ?? "unknown"}` };
  } catch (err) {
    return { ok: false, detail: `连不上后端：${err instanceof Error ? err.message : "未知错误"}` };
  }
}

export default async function Home() {
  const api = await probeApi();
  return (
    <main style={{ fontFamily: "system-ui, sans-serif", padding: "3rem", lineHeight: 1.7 }}>
      <h1 style={{ margin: 0 }}>需求雷达 Demand Radar</h1>
      <p style={{ color: "#555" }}>证据可溯源，结论可直接用。当前为工程骨架（DR-001）。</p>
      <p>
        后端状态：
        <strong style={{ color: api.ok ? "#0a7" : "#c33" }}>{api.detail}</strong>
      </p>
      <p style={{ color: "#888", fontSize: 14 }}>
        页面与接口均在建设期；数据采集与需求簇尚未接入。
      </p>
    </main>
  );
}