import type { Metadata } from "next";
import Link from "next/link";

import { LoginForm } from "@/components/LoginForm";
import { safeNextPath } from "@/lib/auth-proxy";

export const metadata: Metadata = {
  title: "登录 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export const dynamic = "force-dynamic";

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const raw = await searchParams;
  const nextPath = safeNextPath(typeof raw.next === "string" ? raw.next : null);
  return (
    <main
      data-testid="login-page"
      className="mx-auto flex min-h-screen w-full max-w-md flex-col justify-center px-4 py-10"
    >
      <div className="mb-6 text-center">
        <Link href="/" className="text-sm font-medium text-slate-600 underline">
          ← 返回榜单首页
        </Link>
        <h1 className="mt-4 text-2xl font-semibold tracking-tight text-slate-900">登录需求雷达</h1>
        <p className="mt-1 text-sm text-slate-600">登录后可使用收藏与反馈（收藏功能随 DR-042 上线）</p>
      </div>
      <LoginForm nextPath={nextPath} />
    </main>
  );
}
