import type { Metadata } from "next";
import Link from "next/link";

import { RegisterForm } from "@/components/RegisterForm";
import { safeNextPath } from "@/lib/auth-proxy";

export const metadata: Metadata = {
  title: "注册 · 需求雷达 Demand Radar",
  robots: { index: false, follow: false },
};

export const dynamic = "force-dynamic";

export default async function RegisterPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const raw = await searchParams;
  const nextPath = safeNextPath(typeof raw.next === "string" ? raw.next : null);
  return (
    <main
      data-testid="register-page"
      className="mx-auto flex min-h-screen w-full max-w-md flex-col justify-center px-4 py-10"
    >
      <div className="mb-6 text-center">
        <Link href="/" className="text-sm font-medium text-slate-600 underline">
          ← 返回榜单首页
        </Link>
        <h1 className="mt-4 text-2xl font-semibold tracking-tight text-slate-900">注册普通用户</h1>
        <p className="mt-1 text-sm text-slate-600">注册成功后自动登录；运营管理员由运维初始化</p>
      </div>
      <RegisterForm nextPath={nextPath} />
    </main>
  );
}
