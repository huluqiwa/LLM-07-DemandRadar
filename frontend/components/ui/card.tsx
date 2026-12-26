import type { HTMLAttributes } from "react";

import { cn } from "@/lib/utils";

/** 最小卡片原语（shadcn/ui 风格，供榜单与后续页面复用）。 */
export function Card({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "rounded-2xl bg-white p-5 shadow-sm ring-1 ring-slate-200",
        className,
      )}
      {...props}
    />
  );
}