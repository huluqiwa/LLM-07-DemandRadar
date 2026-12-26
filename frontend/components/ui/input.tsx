import type { InputHTMLAttributes } from "react";

import { cn } from "@/lib/utils";

/** 最小输入框原语；搜索框复用，移动端保证 ≥ 44px 触摸高度。 */
export function Input({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      className={cn(
        "min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3.5 text-base text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900/15",
        className,
      )}
      {...props}
    />
  );
}