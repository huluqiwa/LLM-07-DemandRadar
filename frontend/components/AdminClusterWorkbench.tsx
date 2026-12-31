"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import type { AdminClusterDetailResponse } from "@/lib/admin-server";
import { authFetch, loginPath } from "@/lib/auth-client";

type ApiErrorBody = { message?: string; reasons?: string[]; code?: string };

function splitTags(value: string): string[] {
  return value
    .split(/[,，\n]/)
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
}

export function AdminClusterWorkbench({
  initialDetail,
}: {
  initialDetail: AdminClusterDetailResponse;
}) {
  const router = useRouter();
  const [detail, setDetail] = useState(initialDetail);
  const [title, setTitle] = useState(initialDetail.cluster.title);
  const [oneLiner, setOneLiner] = useState(initialDetail.cluster.one_liner ?? "");
  const [sceneTags, setSceneTags] = useState(initialDetail.cluster.scene_tags.join(", "));
  const [audienceTags, setAudienceTags] = useState(
    initialDetail.cluster.audience_tags.join(", "),
  );
  const [counterEvidence, setCounterEvidence] = useState(
    initialDetail.cluster.counter_evidence ?? "",
  );
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mergeTarget, setMergeTarget] = useState("");
  const [selectedMembers, setSelectedMembers] = useState<number[]>([]);

  const cluster = detail.cluster;
  const clusterId = cluster.id;
  const editable = cluster.status !== "archived";
  const canPublish = cluster.status !== "archived" && cluster.gate_blockers.length === 0;

  function applyDetail(next: AdminClusterDetailResponse): void {
    setDetail(next);
    setTitle(next.cluster.title);
    setOneLiner(next.cluster.one_liner ?? "");
    setSceneTags(next.cluster.scene_tags.join(", "));
    setAudienceTags(next.cluster.audience_tags.join(", "));
    setCounterEvidence(next.cluster.counter_evidence ?? "");
    setSelectedMembers([]);
  }

  async function callApi(
    path: string,
    method: "GET" | "POST" | "PATCH",
    body?: Record<string, unknown>,
  ): Promise<AdminClusterDetailResponse | null> {
    const init: RequestInit = { method };
    if (method !== "GET") {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(body ?? {});
    }
    const resp = await authFetch(path, init);
    if (resp.status === 401) {
      router.replace(loginPath(window.location.pathname, window.location.search));
      return null;
    }
    let payload: unknown = {};
    try {
      payload = await resp.json();
    } catch {
      payload = {};
    }
    if (!resp.ok) {
      const err = payload as ApiErrorBody;
      const reasons = Array.isArray(err.reasons) ? err.reasons.join("；") : "";
      throw new Error(reasons ? `${err.message ?? "操作失败"}：${reasons}` : (err.message ?? "操作失败"));
    }
    return payload as AdminClusterDetailResponse;
  }

  async function refreshDetail(): Promise<void> {
    const next = await callApi(`/api/admin/clusters/${clusterId}`, "GET");
    if (next) {
      applyDetail(next);
    }
  }

  async function runAction(action: () => Promise<string>): Promise<void> {
    if (pending) {
      return;
    }
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      setMessage(await action());
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败，请稍后重试");
    } finally {
      setPending(false);
    }
  }

  function save(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    void runAction(async () => {
      const next = await callApi(`/api/admin/clusters/${clusterId}`, "PATCH", {
        title,
        one_liner: oneLiner.trim() ? oneLiner : null,
        scene_tags: splitTags(sceneTags),
        audience_tags: splitTags(audienceTags),
        counter_evidence: counterEvidence.trim() ? counterEvidence : null,
      });
      if (next) {
        applyDetail(next);
      }
      return cluster.status === "published"
        ? "已保存工作副本；前台仍显示已发布版本，需点击“重新发布”才更新"
        : "已保存";
    });
  }

  function publish(): void {
    void runAction(async () => {
      const result = await callApi(`/api/admin/clusters/${clusterId}/publish`, "POST", {});
      await refreshDetail();
      const data = result as unknown as { version?: number; republished?: boolean };
      return data?.republished
        ? `已重新发布 v${data.version ?? "?"}，前台已更新`
        : `已发布 v${data?.version ?? "?"}，前台已可见`;
    });
  }

  function unpublish(): void {
    void runAction(async () => {
      await callApi(`/api/admin/clusters/${clusterId}/unpublish`, "POST", {});
      await refreshDetail();
      return "已下架回草稿，前台不再展示；历史快照保留";
    });
  }

  function archive(): void {
    if (!window.confirm("确认归档该簇？归档后前台立即下架且不可再发布/编辑。")) {
      return;
    }
    void runAction(async () => {
      await callApi(`/api/admin/clusters/${clusterId}/archive`, "POST", {});
      await refreshDetail();
      return "已归档；历史快照与证据保留";
    });
  }

  function merge(): void {
    const target = Number(mergeTarget);
    if (!Number.isInteger(target) || target <= 0) {
      setError("请输入有效的目标簇编号");
      return;
    }
    void runAction(async () => {
      await callApi(`/api/admin/clusters/${clusterId}/merge`, "POST", {
        target_id: target,
      });
      await refreshDetail();
      return `已合并：簇 #${clusterId} 归档，目标簇 #${target}`;
    });
  }

  function split(): void {
    if (selectedMembers.length === 0) {
      setError("请先勾选要拆出的证据成员");
      return;
    }
    void runAction(async () => {
      const result = await callApi(`/api/admin/clusters/${clusterId}/split`, "POST", {
        evidence_ids: selectedMembers,
      });
      await refreshDetail();
      const data = result as unknown as { new_cluster_id?: number };
      return `已拆出新草稿簇 #${data?.new_cluster_id ?? "?"}`;
    });
  }

  function toggleMember(id: number, checked: boolean): void {
    setSelectedMembers((prev) => (checked ? [...prev, id] : prev.filter((item) => item !== id)));
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-xs text-slate-500">簇 #{cluster.id}</p>
          <h1 className="mt-1 text-xl font-semibold tracking-tight text-slate-900">
            {cluster.title}
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            <span data-testid="admin-cluster-status">状态：{cluster.status}</span>
            <span className="mx-2">·</span>
            <span data-testid="admin-cluster-version">工作版本 v{cluster.version}</span>
            {cluster.gate_blockers.length > 0 ? (
              <span className="mx-2">·</span>
            ) : null}
            <span data-testid="admin-cluster-publish-blockers" className="text-amber-800">
              {cluster.gate_blockers.join("；")}
            </span>
          </p>
        </div>
        <Link href="/admin/clusters" className="text-sm text-slate-700 underline">
          ← 返回审核列表
        </Link>
      </div>

      {message ? (
        <p
          role="status"
          data-testid="admin-cluster-message"
          className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2 text-sm text-emerald-900"
        >
          {message}
        </p>
      ) : null}
      {error ? (
        <p
          role="alert"
          data-testid="admin-cluster-error"
          className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-sm text-rose-900"
        >
          {error}
        </p>
      ) : null}

      <section className="rounded-2xl border border-slate-200 bg-white p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900">工作字段</h2>
          <span className="text-xs text-slate-500">
            {cluster.category_name ?? "未分类"} · {cluster.theme_name ?? "未分类主题"} · 真实成员{" "}
            {cluster.evidence_count} 条 / {cluster.product_count} 款
          </span>
        </div>
        {cluster.status === "published" ? (
          <p data-testid="admin-cluster-work-hint" className="mt-2 text-xs text-amber-800">
            当前已发布版本：
            {detail.latest_published
              ? `v${detail.latest_published.version}`
              : "无"}
            。修改工作字段不会立即影响前台，点击“重新发布”后生效。
          </p>
        ) : null}
        <form onSubmit={save} className="mt-4 space-y-3">
          <label className="block text-sm">
            <span className="font-medium text-slate-800">标题</span>
            <input
              data-testid="admin-cluster-title-input"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              disabled={!editable || pending}
              maxLength={80}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 outline-none focus:border-slate-500 disabled:bg-slate-100"
            />
          </label>
          <label className="block text-sm">
            <span className="font-medium text-slate-800">一句话定义（≤60 字，可留空）</span>
            <textarea
              data-testid="admin-cluster-one-liner-input"
              value={oneLiner}
              onChange={(event) => setOneLiner(event.target.value)}
              disabled={!editable || pending}
              rows={2}
              maxLength={60}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 outline-none focus:border-slate-500 disabled:bg-slate-100"
            />
          </label>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block text-sm">
              <span className="font-medium text-slate-800">场景标签（逗号分隔）</span>
              <input
                data-testid="admin-cluster-scene-tags-input"
                value={sceneTags}
                onChange={(event) => setSceneTags(event.target.value)}
                disabled={!editable || pending}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 outline-none focus:border-slate-500 disabled:bg-slate-100"
              />
            </label>
            <label className="block text-sm">
              <span className="font-medium text-slate-800">人群标签（逗号分隔）</span>
              <input
                data-testid="admin-cluster-audience-tags-input"
                value={audienceTags}
                onChange={(event) => setAudienceTags(event.target.value)}
                disabled={!editable || pending}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 outline-none focus:border-slate-500 disabled:bg-slate-100"
              />
            </label>
          </div>
          <label className="block text-sm">
            <span className="font-medium text-slate-800">反证（≤200 字，可留空）</span>
            <textarea
              data-testid="admin-cluster-counter-input"
              value={counterEvidence}
              onChange={(event) => setCounterEvidence(event.target.value)}
              disabled={!editable || pending}
              rows={2}
              maxLength={200}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 outline-none focus:border-slate-500 disabled:bg-slate-100"
            />
          </label>
          <button
            type="submit"
            data-testid="admin-cluster-save"
            disabled={!editable || pending}
            className="inline-flex min-h-10 items-center rounded-lg bg-slate-900 px-4 text-sm font-medium text-white transition hover:bg-slate-700 disabled:opacity-60"
          >
            {pending ? "处理中…" : "保存工作字段"}
          </button>
        </form>
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-6">
        <h2 className="text-base font-semibold text-slate-900">发布与状态</h2>
        {cluster.status === "published" && detail.latest_published ? (
          <p data-testid="admin-cluster-latest-published" className="mt-2 text-xs text-slate-600">
            最新发布 v{detail.latest_published.version} · {detail.latest_published.published_at} ·{" "}
            {detail.latest_published.published_by_email ?? `管理员 #${detail.latest_published.published_by ?? "?"}`}
          </p>
        ) : null}
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <button
            type="button"
            data-testid="admin-cluster-publish"
            onClick={publish}
            disabled={pending || !canPublish}
            title={cluster.gate_blockers.join("；") || "发布"}
            className="inline-flex min-h-10 items-center rounded-lg bg-emerald-700 px-4 text-sm font-medium text-white transition hover:bg-emerald-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {pending ? "处理中…" : cluster.status === "published" ? "重新发布" : "发布"}
          </button>
          {cluster.status === "published" ? (
            <>
              <button
                type="button"
                data-testid="admin-cluster-unpublish"
                onClick={unpublish}
                disabled={pending}
                className="inline-flex min-h-10 items-center rounded-lg border border-slate-300 bg-white px-4 text-sm font-medium text-slate-800 transition hover:bg-slate-100 disabled:opacity-60"
              >
                下架回草稿
              </button>
              <button
                type="button"
                data-testid="admin-cluster-archive"
                onClick={archive}
                disabled={pending}
                className="inline-flex min-h-10 items-center rounded-lg bg-rose-700 px-4 text-sm font-medium text-white transition hover:bg-rose-800 disabled:opacity-60"
              >
                归档
              </button>
            </>
          ) : null}
        </div>
        {cluster.gate_blockers.length > 0 ? (
          <p data-testid="admin-cluster-gate-reasons" className="mt-2 text-xs text-amber-800">
            发布门禁未满足：{cluster.gate_blockers.join("；")}
          </p>
        ) : null}
      </section>

      {cluster.status === "draft" ? (
        <section className="rounded-2xl border border-slate-200 bg-white p-6">
          <h2 className="text-base font-semibold text-slate-900">合并与拆分（仅草稿簇）</h2>
          <div className="mt-3 flex flex-wrap items-end gap-2">
            <label className="text-sm">
              <span className="text-slate-700">合并进目标簇编号（同品类同主题草稿）</span>
              <input
                data-testid="admin-cluster-merge-target"
                value={mergeTarget}
                onChange={(event) => setMergeTarget(event.target.value)}
                inputMode="numeric"
                className="ml-2 w-28 rounded-lg border border-slate-300 px-2 py-1 text-sm"
              />
            </label>
            <button
              type="button"
              data-testid="admin-cluster-merge-submit"
              onClick={merge}
              disabled={pending}
              className="inline-flex min-h-9 items-center rounded-lg border border-slate-300 bg-white px-3 text-sm font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-60"
            >
              合并
            </button>
          </div>
          <p className="mt-3 text-sm text-slate-700">
            拆分：勾选下方成员后点击拆分（必须是非空真子集）
          </p>
          <button
            type="button"
            data-testid="admin-cluster-split-submit"
            onClick={split}
            disabled={pending || selectedMembers.length === 0}
            className="mt-2 inline-flex min-h-9 items-center rounded-lg border border-slate-300 bg-white px-3 text-sm font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-60"
          >
            拆分选中成员（{selectedMembers.length}）
          </button>
        </section>
      ) : null}

      <section className="rounded-2xl border border-slate-200 bg-white p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900">
            成员证据摘要（{detail.members.length} 条）
          </h2>
          <span className="text-xs text-slate-500">仅展示 60 字摘要，不展示评论原文</span>
        </div>
        {detail.members.length === 0 ? (
          <p className="mt-3 text-sm text-slate-600">暂无成员证据</p>
        ) : (
          <ul data-testid="admin-cluster-members" className="mt-3 space-y-2">
            {detail.members.map((member) => (
              <li
                key={member.evidence_id}
                className="flex items-start gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3 text-sm"
              >
                {cluster.status === "draft" ? (
                  <input
                    type="checkbox"
                    data-testid="admin-cluster-member-checkbox"
                    aria-label={`选择证据 ${member.evidence_id}`}
                    checked={selectedMembers.includes(member.evidence_id)}
                    onChange={(event) => toggleMember(member.evidence_id, event.target.checked)}
                    className="mt-1"
                  />
                ) : null}
                <div className="min-w-0 flex-1">
                  <p className="text-xs text-slate-500">
                    #{member.evidence_id} · {member.product_name} ·{" "}
                    {member.rating !== null ? `${member.rating} 星` : "无评分"} ·{" "}
                    {member.review_date}
                  </p>
                  <p className="mt-1 break-words text-slate-800">{member.summary_60}</p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-6">
        <h2 className="text-base font-semibold text-slate-900">版本历史</h2>
        {detail.versions.length === 0 ? (
          <p data-testid="admin-cluster-versions-empty" className="mt-2 text-sm text-slate-600">
            尚未发布过
          </p>
        ) : (
          <ul data-testid="admin-cluster-versions" className="mt-2 space-y-1 text-sm text-slate-700">
            {detail.versions.map((version) => (
              <li key={version.version}>
                v{version.version} · {version.published_at} · 发布人 #
                {version.published_by ?? "?"}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
