"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/components/ui/button";

/** 退出按钮：同源 POST /api/auth/logout 后回登录页。 */
export function LogoutButton() {
  const router = useRouter();
  const [pending, setPending] = useState(false);

  async function handleLogout() {
    if (pending) {
      return;
    }
    setPending(true);
    try {
      await fetch("/api/auth/logout", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: "{}",
        credentials: "same-origin",
      });
    } finally {
      router.replace("/login");
    }
  }

  return (
    <Button
      type="button"
      data-testid="logout-button"
      onClick={handleLogout}
      disabled={pending}
      className="border border-slate-300 bg-white text-slate-900 hover:bg-slate-100"
    >
      {pending ? "退出中…" : "退出登录"}
    </Button>
  );
}
