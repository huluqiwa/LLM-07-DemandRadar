"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { authFetch } from "@/lib/auth-client";

/** 删除账号表单（DR-042）：必须输入当前密码并勾选确认；成功后清 Cookie 并回首页。 */
export function AccountDeleteForm() {
  const router = useRouter();
  const [password, setPassword] = useState("");
  const [checked, setChecked] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (!password) {
      setError("请输入当前密码");
      return;
    }
    if (!checked) {
      setError("请勾选确认：删除后数据不可恢复");
      return;
    }
    setPending(true);
    setError(null);
    try {
      const resp = await authFetch("/api/auth/account", {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      if (resp.status === 204) {
        router.replace("/");
        return;
      }
      let body: { code?: string; message?: string } = {};
      try {
        body = (await resp.json()) as typeof body;
      } catch {
        body = {};
      }
      if (resp.status === 401 && body.code === "unauthorized") {
        router.replace("/login?next=/account");
        return;
      }
      setError(body.message ?? "删除失败，请稍后重试");
    } catch {
      setError("网络异常，请稍后重试");
    } finally {
      setPending(false);
    }
  }

  return (
    <form
      data-testid="account-delete-form"
      onSubmit={(event) => void submit(event)}
      className="space-y-3"
    >
      <div>
        <label htmlFor="account-delete-password" className="text-sm font-medium text-slate-800">
          当前密码
        </label>
        <input
          id="account-delete-password"
          data-testid="account-delete-password"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          maxLength={512}
          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 outline-none focus:border-slate-500"
        />
      </div>
      <label className="flex items-start gap-2 text-sm text-slate-700">
        <input
          type="checkbox"
          data-testid="account-delete-confirm"
          checked={checked}
          onChange={(event) => setChecked(event.target.checked)}
          className="mt-0.5"
        />
        <span>我确认删除账号，收藏与反馈会被清除且不可恢复。</span>
      </label>
      {error ? (
        <p role="alert" data-testid="account-delete-error" className="text-sm text-rose-700">
          {error}
        </p>
      ) : null}
      <button
        type="submit"
        data-testid="account-delete-submit"
        disabled={pending}
        className="inline-flex min-h-10 items-center rounded-lg bg-rose-700 px-4 text-sm font-medium text-white transition hover:bg-rose-800 disabled:opacity-60"
      >
        {pending ? "删除中…" : "删除账号"}
      </button>
    </form>
  );
}
