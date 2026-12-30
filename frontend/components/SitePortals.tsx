"use client";

import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { AuthNav } from "@/components/AuthNav";
import { FavoriteButton } from "@/components/FavoriteButton";
import { FeedbackEntry } from "@/components/FeedbackEntry";

function PortalSlot({ selector, children }: { selector: string; children: ReactNode }) {
  const [target, setTarget] = useState<HTMLElement | null>(null);

  useEffect(() => {
    // 延后一帧再查占位节点，避免在 effect 内同步 setState 触发级联渲染
    const frame = requestAnimationFrame(() => {
      setTarget(document.querySelector<HTMLElement>(selector));
    });
    return () => cancelAnimationFrame(frame);
  }, [selector]);

  return target ? createPortal(children, target) : null;
}

/**
 * 把登录入口、收藏按钮与反馈入口挂进缓存 HTML 里的占位容器（DR-042）。
 * 缓存 HTML 不含任何用户态，水合后再由 Portal 注入交互，避免破坏页面缓存。
 */
export function SitePortals({
  favoriteClusterId = null,
  feedbackTargetType = "general",
  feedbackTargetId = null,
}: {
  favoriteClusterId?: number | null;
  feedbackTargetType?: "general" | "cluster" | "product";
  feedbackTargetId?: number | null;
}) {
  return (
    <>
      <PortalSlot selector="[data-auth-nav-slot]">
        <AuthNav />
      </PortalSlot>
      {favoriteClusterId !== null ? (
        <PortalSlot selector="[data-favorite-slot]">
          <FavoriteButton clusterId={favoriteClusterId} />
        </PortalSlot>
      ) : null}
      <PortalSlot selector="[data-feedback-slot]">
        <FeedbackEntry
          targetType={feedbackTargetType}
          targetId={feedbackTargetId}
        />
      </PortalSlot>
    </>
  );
}
