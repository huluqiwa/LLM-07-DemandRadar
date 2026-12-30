"use client";

import { useRouter } from "next/navigation";
import { useRef, useState, type FormEvent } from "react";

import { authFetch, loginPath } from "@/lib/auth-client";

type FeedbackTargetType = "general" | "cluster" | "product";

/** 页面底部反馈入口（DR-042）：提交到候选池；未登录提交时引导登录。 */
export function FeedbackEntry({
  targetType = "general",
  targetId = null,
}: {
  targetType?: FeedbackTargetType;
  targetId?: number | null;
}) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [content, setContent] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const keyRef = useRef<string>("");

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const text = content.trim();
    if (!text) {
      setError("请先填写反馈内容");
      return;
    }
    if (text.length > 500) {
      setError("反馈内容不能超过 500 字");
      return;
    }
    if (!keyRef.current) {
      keyRef.current = crypto.randomUUID();
    }
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      const payload: Record<string, unknown> = { target_type: targetType, content: text };
      if (targetType !== "general" && targetId !== null) {
        payload.target_id = targetId;
      }
      const resp = await authFetch("/api/feedback", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": keyRef.current,
        },
        body: JSON.stringify(payload),
      });
      if (resp.status === 401) {
        router.replace(loginPath(window.location.pathname, window.location.search));
        return;
      }
      let body: { feedback_id?: number; message?: string; code?: string } = {};
      try {
        body = (await resp.json()) as typeof body;
      } catch {
        body = {};
      }
      if (!resp.ok) {
        if (resp.status === 409) {
          keyRef.current = "";
        }
        setError(body.message ?? "提交失败，请稍后重试");
        return;
      }
      setMessage(`已收到（编号 #${body.feedback_id ?? "—"}）`);
      setContent("");
      keyRef.current = "";
      setOpen(false);
    } catch {
      setError("网络异常，请稍后重试");
    } finally {
      setPending(false);
    }
  }

  return (
    <div data-testid="feedback-entry" className="inline-flex flex-wrap items-center gap-2">
      {message ? (
        <span role="status" data-testid="feedback-success" className="text-xs text-emerald-700">
          {message}
        </span>
      ) : null}
      {!open ? (
        <button
          type="button"
          data-testid="feedback-open"
          onClick={() => {
            setOpen(true);
            setError(null);
            setMessage(null);
          }}
          className="text-xs text-slate-500 underline decoration-slate-300 underline-offset-2 hover:text-slate-900"
        >
          意见反馈
        </button>
      ) : (
        <div
          className="fixed bottom-4 right-4 z-50 w-[min(22rem,calc(100vw-2rem))] rounded-2xl border border-slate-200 bg-white p-4 text-left shadow-xl"
          role="dialog"
          aria-label="意见反馈"
        >
          <div className="flex items-center justify-between gap-2">
            <p className="text-sm font-semibold text-slate-900">意见反馈</p>
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="text-xs text-slate-500 underline"
            >
              关闭
            </button>
          </div>
          <form onSubmit={(event) => void submit(event)} className="mt-2 space-y-2">
            <textarea
              data-testid="feedback-content"
              value={content}
              onChange={(event) => setContent(event.target.value)}
              rows={4}
              maxLength={500}
              placeholder="说说你希望改进的地方（最多 500 字）"
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 outline-none focus:border-slate-500"
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs text-slate-500">{content.trim().length}/500</span>
              <button
                type="submit"
                data-testid="feedback-submit"
                disabled={pending}
                className="inline-flex min-h-9 items-center rounded-lg bg-slate-900 px-3 text-xs font-medium text-white transition hover:bg-slate-700 disabled:opacity-60"
              >
                {pending ? "提交中…" : "提交反馈"}
              </button>
            </div>
            {error ? (
              <p role="alert" data-testid="feedback-error" className="text-xs text-rose-700">
                {error}
              </p>
            ) : null}
          </form>
        </div>
      )}
    </div>
  );
}
