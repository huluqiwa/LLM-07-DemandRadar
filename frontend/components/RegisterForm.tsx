"use client";

import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";

type SubmitState = { kind: "idle" | "pending" } | { kind: "error"; message: string };

function errorTextFor(status: number, fallback: string): string {
  if (status === 409) {
    return fallback || "该邮箱已注册";
  }
  if (status === 422) {
    return fallback || "输入不符合要求";
  }
  return fallback || "注册暂未成功，请稍后重试";
}

/** 注册表单：同源 POST /api/auth/register，成功后自动登录并按安全 next 跳转。 */
export function RegisterForm({ nextPath }: { nextPath: string }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [state, setState] = useState<SubmitState>({ kind: "idle" });
  const loginHref = nextPath === "/" ? "/login" : `/login?next=${encodeURIComponent(nextPath)}`;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (state.kind === "pending") {
      return;
    }
    if (password !== confirm) {
      setState({ kind: "error", message: "两次输入的密码需一致" });
      return;
    }
    setState({ kind: "pending" });
    try {
      const resp = await fetch("/api/auth/register", {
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
      setState({ kind: "error", message: errorTextFor(resp.status, message) });
    } catch {
      setState({ kind: "error", message: "注册暂未成功，请稍后重试" });
    }
  }

  return (
    <form
      data-testid="register-form"
      onSubmit={handleSubmit}
      className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8"
    >
      <div>
        <label htmlFor="register-email" className="block text-sm font-medium text-slate-700">
          邮箱
        </label>
        <input
          id="register-email"
          data-testid="register-email"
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
        <label htmlFor="register-password" className="block text-sm font-medium text-slate-700">
          密码（8–72 字节）
        </label>
        <input
          id="register-password"
          data-testid="register-password"
          name="password"
          type="password"
          autoComplete="new-password"
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-slate-500"
        />
      </div>
      <div>
        <label htmlFor="register-confirm" className="block text-sm font-medium text-slate-700">
          确认密码
        </label>
        <input
          id="register-confirm"
          data-testid="register-confirm"
          name="confirm"
          type="password"
          autoComplete="new-password"
          required
          value={confirm}
          onChange={(event) => setConfirm(event.target.value)}
          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-slate-500"
        />
      </div>
      {state.kind === "error" ? (
        <p
          data-testid="register-error"
          role="alert"
          className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700"
        >
          {state.message}
        </p>
      ) : null}
      <Button
        type="submit"
        data-testid="register-submit"
        disabled={state.kind === "pending"}
        className="w-full"
      >
        {state.kind === "pending" ? "注册中…" : "注册"}
      </Button>
      <p className="text-center text-sm text-slate-600">
        已有用户？{" "}
        <a href={loginHref} className="font-medium text-slate-900 underline">
          登录
        </a>
      </p>
    </form>
  );
}
