"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { LogoutButton } from "@/components/LogoutButton";
import { authFetch } from "@/lib/auth-client";

type CurrentUser = { id: number; email: string; role: "user" | "admin" };

/** 公共页头的登录入口（DR-042）：游客显示登录/注册，已登录显示账号链接与退出。 */
export function AuthNav() {
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const resp = await authFetch("/api/auth/me", { method: "GET" });
        if (!resp.ok) {
          if (!cancelled) {
            setUser(null);
          }
          return;
        }
        const body = (await resp.json()) as { user?: CurrentUser };
        if (!cancelled && body.user) {
          setUser(body.user);
        }
      } catch {
        if (!cancelled) {
          setUser(null);
        }
      } finally {
        if (!cancelled) {
          setLoaded(true);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <span data-testid="auth-nav" className="inline-flex flex-wrap items-center gap-2 text-xs">
      {!loaded ? (
        <span className="text-slate-400">…</span>
      ) : user ? (
        <>
          <Link
            href="/account"
            data-testid="auth-account-link"
            className="max-w-[12rem] truncate text-slate-600 underline decoration-slate-300 underline-offset-2 hover:text-slate-900"
            title={user.email}
          >
            {user.email}
          </Link>
          <LogoutButton />
        </>
      ) : (
        <>
          <Link
            href="/login"
            data-testid="auth-login-link"
            className="text-slate-700 underline decoration-slate-300 underline-offset-2 hover:text-slate-900"
          >
            登录
          </Link>
          <span className="text-slate-300">/</span>
          <Link
            href="/register"
            data-testid="auth-register-link"
            className="text-slate-700 underline decoration-slate-300 underline-offset-2 hover:text-slate-900"
          >
            注册
          </Link>
        </>
      )}
    </span>
  );
}
