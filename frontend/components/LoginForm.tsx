"use client";

import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";

type SubmitState = { kind: "idle" | "pending" } | { kind: "error"; message: string };

function errorTextFor(status: number, fallback: string): string {
  if (status === 429) {
    return fallback || "尝试次数过多，请稍后再试";
  }
  if (status === 403) {
    return fallback || "用户已停用";
  }
  if (status === 401) {
    return fallback || "邮箱或密码不正确";
  }
  return fallback || "登录暂未成功，请稍后重试";
}

/** 登录表单：同源 POST /api/auth/login，成功后按安全 next 跳转。 */
export function LoginForm({ nextPath }: { nextPath: string }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [state, setState] = useState<SubmitState>({ kind: "idle" });
  const registerHref =
    nextPath === "/" ? "/register" : `/register?next=${encodeURIComponent(nextPath)}`;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (state.kind === "pending") {
      return;
    }
    setState({ kind: "pending" });
    try {
      const resp = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ email, password }),
        credentials: "same-origin",
      });
      if (resp.ok) {
        window.location.assign(nextPath);
        return;
      }
      let message = "";
      try {
        const body = (await resp.json()) as { message?: unknown };
        if (typeof body.message === "string") {
          message = body.message;
        }
      } catch {
        message = "";
      }
      if (resp.status === 429) {
        const retryAfter = Number(resp.headers.get("retry-after") ?? "");
        if (Number.isFinite(retryAfter) && retryAfter > 0) {
          const minutes = Math.max(1, Math.ceil(retryAfter / 60));
          setState({ kind: "error", message: `尝试次数过多，请 ${minutes} 分钟后重试` });
          return;
        }
      }
      setState({ kind: "error", message: errorTextFor(resp.status, message) });
    } catch {
      setState({ kind: "error", message: "登录暂未成功，请稍后重试" });
    }
  }

  return (
    <form
      data-testid="login-form"
      onSubmit={handleSubmit}
      className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8"
    >
      <div>
        <label htmlFor="login-email" className="block text-sm font-medium text-slate-700">
          邮箱
        </label>
        <input
          id="login-email"
          data-testid="login-email"
          name="email"
          type="email"
          autoComplete="email"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-slate-500"
        />
      </div>
      <div>
        <label htmlFor="login-password" className="block text-sm font-medium text-slate-700">
          密码
        </label>
        <input
          id="login-password"
          data-testid="login-password"
          name="password"
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-slate-500"
        />
      </div>
      {state.kind === "error" ? (
        <p
          data-testid="login-error"
          role="alert"
          className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700"
        >
          {state.message}
        </p>
      ) : null}
      <Button
        type="submit"
        data-testid="login-submit"
        disabled={state.kind === "pending"}
        className="w-full"
      >
        {state.kind === "pending" ? "登录中…" : "登录"}
      </Button>
      <p className="text-center text-sm text-slate-600">
        还没有用户？{" "}
        <a href={registerHref} className="font-medium text-slate-900 underline">
          注册
        </a>
      </p>
    </form>
  );
}
