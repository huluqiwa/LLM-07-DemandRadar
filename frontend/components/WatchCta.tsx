"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";

/** 关注入口占位：登录与监控上线前只给出诚实提示，不写库、不伪造成功。 */
export function WatchCta() {
  const [clicked, setClicked] = useState(false);

  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button type="button" data-testid="watch-cta" onClick={() => setClicked(true)}>
        我要关注这类问题
      </Button>
      {clicked ? (
        <p
          role="status"
          data-testid="watch-cta-notice"
          className="text-sm text-slate-600"
        >
          关注功能将在登录上线后开放
        </p>
      ) : null}
    </div>
  );
}