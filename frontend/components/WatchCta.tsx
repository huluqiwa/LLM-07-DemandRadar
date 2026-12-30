"use client";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { authFetch, loginPath } from "@/lib/auth-client";

/** 关注入口（DR-042）：登录后写一条 general 反馈到候选池；游客引导登录；不写 watch。 */
export function WatchCta({ query = "" }: { query?: string }) {
  const router = useRouter();
  const [notice, setNotice] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const keyRef = useRef<string>("");

  async function submitInterest(): Promise<void> {
    if (pending) {
      return;
    }
    if (!keyRef.current) {
      keyRef.current = crypto.randomUUID();
    }
    setPending(true);
    setNotice(null);
    try {
      const content = `关注意向：${query || "（未填写查询词）"}`.slice(0, 500);
      const resp = await authFetch("/api/feedback", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": keyRef.current,
        },
        body: JSON.stringify({ target_type: "general", content }),
      });
      if (resp.status === 401) {
        router.replace(loginPath(window.location.pathname, window.location.search));
        return;
      }
      if (!resp.ok) {
        setNotice("记录关注失败，请稍后重试");
        return;
      }
      setNotice("已记录你的关注，运营会在候选池中看到");
    } catch {
      setNotice("网络异常，请稍后重试");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button type="button" data-testid="watch-cta" onClick={() => void submitInterest()}>
        {pending ? "提交中…" : "我要关注这类问题"}
      </Button>
      {notice ? (
        <p role="status" data-testid="watch-cta-notice" className="text-sm text-slate-600">
          {notice}
        </p>
      ) : null}
    </div>
  );
}
