"use client";

import { useEffect, useRef } from "react";

import { authFetch } from "@/lib/auth-client";

/** 打印视图控制条（DR-054）：记录 pdf 导出日志并提供打印/返回按钮；打印时隐藏。 */
export function PrintTrigger({ clusterId }: { clusterId: number }) {
  const logged = useRef(false);

  useEffect(() => {
    if (logged.current) {
      return;
    }
    logged.current = true;
    (async () => {
      try {
        await authFetch("/api/opportunity-exports", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ cluster_id: clusterId, format: "pdf" }),
        });
      } catch {
        // 日志失败不阻断打印视图
      }
    })();
  }, [clusterId]);

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-wrap items-center justify-between gap-2 px-4 py-3 print:hidden sm:px-6 lg:px-8">
      <a
        href={`/opportunity/${clusterId}`}
        data-testid="print-back-link"
        className="text-sm text-slate-600 underline underline-offset-2 hover:text-slate-900"
      >
        ← 返回机会简报
      </a>
      <button
        type="button"
        data-testid="print-button"
        onClick={() => window.print()}
        className="inline-flex min-h-9 items-center rounded-lg bg-slate-900 px-4 text-sm font-medium text-white"
      >
        打印 / 存为 PDF
      </button>
    </div>
  );
}
