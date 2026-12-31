"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import type {
  AdminLogsResponse,
  AdminTaskMonitorItem,
  AdminTaskRecentRun,
  AdminTasksResponse,
  AdminUpdateLogItem,
} from "@/lib/admin-server";
import { authFetch, loginPath } from "@/lib/auth-client";
import { formatSourceAdded } from "@/lib/update-log";

type ApiErrorBody = { message?: string; code?: string };

const STATUS_LABELS: Record<string, string> = {
  success: "成功",
  partial: "部分成功",
  degraded: "降级",
  failed: "失败",
  running: "运行中",
};

function statusClass(status: string): string {
  if (status === "success") return "bg-emerald-50 text-emerald-800 ring-emerald-200";
  if (status === "partial") return "bg-amber-50 text-amber-800 ring-amber-200";
  if (status === "running") return "bg-sky-50 text-sky-800 ring-sky-200";
  return "bg-rose-50 text-rose-800 ring-rose-200";
}

function formatDuration(ms: number | null): string {
  if (ms === null) return "—";
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function formatTime(value: string | null): string {
  if (!value) return "—";
  return value.replace("T", " ").slice(0, 19);
}

function businessToday(): string {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const get = (type: string) => parts.find((part) => part.type === type)?.value ?? "";
  return `${get("year")}-${get("month")}-${get("day")}`;
}

export function AdminTasksWorkbench({
  initialTasks,
  initialLogs,
}: {
  initialTasks: AdminTasksResponse;
  initialLogs: AdminLogsResponse;
}) {
  const router = useRouter();
  const [tasks, setTasks] = useState<AdminTasksResponse>(initialTasks);
  const [logs, setLogs] = useState<AdminLogsResponse>(initialLogs);
  const [rerunSource, setRerunSource] = useState(
    initialTasks.items.find((item) => item.rerun_enabled)?.source ?? "",
  );
  const [rerunDate, setRerunDate] = useState("");
  const [logDate, setLogDate] = useState("");
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const rerunnable = tasks.items.filter((item) => item.rerun_enabled);
  const todayMax = businessToday();

  async function callApi(
    path: string,
    method: "GET" | "POST",
    body?: Record<string, unknown>,
  ): Promise<unknown> {
    const init: RequestInit = { method };
    if (method !== "GET") {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(body ?? {});
    }
    const resp = await authFetch(path, init);
    if (resp.status === 401) {
      router.replace(loginPath(window.location.pathname, window.location.search));
      throw new Error("登录已失效，请重新登录");
    }
    let payload: unknown = {};
    try {
      payload = await resp.json();
    } catch {
      payload = {};
    }
    if (!resp.ok) {
      const err = payload as ApiErrorBody;
      throw new Error(err.message ?? "操作失败");
    }
    return payload;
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

  async function refreshTasks(): Promise<void> {
    const data = (await callApi("/api/admin/tasks", "GET")) as AdminTasksResponse;
    setTasks(data);
  }

  async function refreshLogs(): Promise<void> {
    const data = (await callApi("/api/admin/logs", "GET")) as AdminLogsResponse;
    setLogs(data);
  }

  function submitRerun(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    void runAction(async () => {
      if (!rerunSource) {
        throw new Error("没有可补跑的任务");
      }
      if (!rerunDate) {
        throw new Error("请选择补跑日期");
      }
      const result = (await callApi(
        `/api/admin/tasks/${encodeURIComponent(rerunSource)}/rerun`,
        "POST",
        { date: rerunDate },
      )) as { task_run_id: number };
      await refreshTasks();
      return `补跑任务已启动 #${result.task_run_id}，可刷新看板查看进度`;
    });
  }

  function generateLog(): void {
    void runAction(async () => {
      const body: Record<string, unknown> = {};
      if (logDate.trim()) {
        body.date = logDate.trim();
      }
      const result = (await callApi("/api/admin/logs/generate", "POST", body)) as {
        item: AdminUpdateLogItem;
      };
      await refreshLogs();
      return `已生成 ${result.item.log_date} 更新日志，前台页脚已同步`;
    });
  }

  function refreshAll(): void {
    void runAction(async () => {
      await Promise.all([refreshTasks(), refreshLogs()]);
      return "已刷新";
    });
  }

  return (
    <div className="space-y-6">
      {message ? (
        <p
          role="status"
          data-testid="admin-tasks-message"
          className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2 text-sm text-emerald-900"
        >
          {message}
        </p>
      ) : null}
      {error ? (
        <p
          role="alert"
          data-testid="admin-tasks-action-error"
          className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-sm text-rose-900"
        >
          {error}
        </p>
      ) : null}

      <section className="rounded-2xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-slate-900">任务监控</h2>
            <p className="mt-1 text-xs text-slate-500">
              最近运行来自 task_run；连续失败 3 次（failed/degraded）触发看板告警与 warning 日志。
            </p>
          </div>
          <button
            type="button"
            disabled={pending}
            onClick={refreshAll}
            data-testid="admin-tasks-refresh"
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-800 disabled:opacity-50"
          >
            刷新
          </button>
        </div>

        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[900px] text-left text-sm">
            <thead className="border-b border-slate-200 text-xs text-slate-500">
              <tr>
                <th className="py-2 pr-3 font-medium">任务</th>
                <th className="py-2 pr-3 font-medium">最近执行</th>
                <th className="py-2 pr-3 font-medium">耗时</th>
                <th className="py-2 pr-3 font-medium">新增</th>
                <th className="py-2 pr-3 font-medium">状态</th>
                <th className="py-2 pr-3 font-medium">失败原因</th>
                <th className="py-2 font-medium">连续失败</th>
              </tr>
            </thead>
            <tbody>
              {tasks.items.map((item) => (
                <TaskRow key={item.key} item={item} />
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-5">
        <h2 className="text-base font-semibold text-slate-900">手动补跑</h2>
        <p className="mt-1 text-xs text-slate-500">
          补跑数据标记 env=backfill，只归一化本批数据，不计入更新日志「本次新增」；日期不能晚于今天。
        </p>
        {rerunnable.length === 0 ? (
          <p className="mt-3 text-sm text-slate-600">当前没有可补跑的任务。</p>
        ) : (
          <form onSubmit={submitRerun} className="mt-3 flex flex-wrap items-end gap-3">
            <label className="block text-sm text-slate-700">
              任务
              <select
                data-testid="admin-rerun-source"
                value={rerunSource}
                onChange={(event) => setRerunSource(event.target.value)}
                className="mt-1 block rounded-lg border border-slate-300 px-3 py-2 text-sm"
              >
                {rerunnable.map((item) => (
                  <option key={item.key} value={item.source}>
                    {item.label}（{item.source}）
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-sm text-slate-700">
              补跑日期
              <input
                type="date"
                data-testid="admin-rerun-date"
                max={todayMax}
                value={rerunDate}
                onChange={(event) => setRerunDate(event.target.value)}
                className="mt-1 block rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </label>
            <button
              type="submit"
              disabled={pending}
              data-testid="admin-rerun-submit"
              className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
            >
              手动补跑
            </button>
          </form>
        )}
      </section>

      <section
        data-testid="admin-logs-section"
        className="rounded-2xl border border-slate-200 bg-white p-5"
      >
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900">更新日志</h2>
            <p className="mt-1 text-xs text-slate-500">
              后台与前台页脚读同一条 daily_update_log 记录；每日 03:00 自动生成由 DR-046 接入。
            </p>
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <label className="block text-xs text-slate-600">
              日志日期（可空=今天）
              <input
                type="date"
                data-testid="admin-log-date"
                value={logDate}
                onChange={(event) => setLogDate(event.target.value)}
                className="mt-1 block rounded-lg border border-slate-300 px-2 py-1.5 text-sm"
              />
            </label>
            <button
              type="button"
              disabled={pending}
              onClick={generateLog}
              data-testid="admin-log-generate"
              className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
            >
              立即生成更新日志
            </button>
          </div>
        </div>
        {logs.items.length === 0 ? (
          <p data-testid="admin-logs-empty" className="mt-4 text-sm text-slate-600">
            暂无更新日志，可点击「立即生成更新日志」。
          </p>
        ) : (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full min-w-[760px] text-left text-sm">
              <thead className="border-b border-slate-200 text-xs text-slate-500">
                <tr>
                  <th className="py-2 pr-3 font-medium">日志日期</th>
                  <th className="py-2 pr-3 font-medium">数据截止</th>
                  <th className="py-2 pr-3 font-medium">各源新增</th>
                  <th className="py-2 pr-3 font-medium">新建簇</th>
                  <th className="py-2 pr-3 font-medium">发布簇</th>
                  <th className="py-2 font-medium">生成时间</th>
                </tr>
              </thead>
              <tbody>
                {logs.items.map((item) => (
                  <tr
                    key={item.id}
                    data-testid="admin-log-row"
                    className="border-b border-slate-100 last:border-0"
                  >
                    <td className="py-2 pr-3 font-medium text-slate-900">{item.log_date}</td>
                    <td className="py-2 pr-3">{item.data_cutoff ?? "—"}</td>
                    <td data-testid="admin-log-source-added" className="py-2 pr-3">
                      {formatSourceAdded(item.source_added)}
                    </td>
                    <td data-testid="admin-log-new-clusters" className="py-2 pr-3">
                      {item.new_clusters}
                    </td>
                    <td data-testid="admin-log-published-clusters" className="py-2 pr-3">
                      {item.published_clusters}
                    </td>
                    <td className="py-2 text-xs text-slate-500">{formatTime(item.generated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-5">
        <h2 className="text-base font-semibold text-slate-900">最近任务运行</h2>
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[900px] text-left text-xs">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-3 font-medium">任务</th>
                <th className="py-2 pr-3 font-medium">来源</th>
                <th className="py-2 pr-3 font-medium">env</th>
                <th className="py-2 pr-3 font-medium">状态</th>
                <th className="py-2 pr-3 font-medium">开始</th>
                <th className="py-2 pr-3 font-medium">耗时</th>
                <th className="py-2 pr-3 font-medium">新增</th>
                <th className="py-2 font-medium">失败原因</th>
              </tr>
            </thead>
            <tbody>
              {tasks.recent_runs.map((run: AdminTaskRecentRun) => (
                <tr
                  key={run.id}
                  data-testid="admin-recent-run-row"
                  className="border-b border-slate-100 last:border-0"
                >
                  <td className="py-2 pr-3 font-medium text-slate-800">{run.task_name}</td>
                  <td className="py-2 pr-3 text-slate-600">{run.source ?? "—"}</td>
                  <td className="py-2 pr-3 text-slate-600">
                    {run.env}
                    {run.target_date ? `（${run.target_date}）` : ""}
                  </td>
                  <td className="py-2 pr-3">
                    <span
                      className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ${statusClass(run.status)}`}
                    >
                      {STATUS_LABELS[run.status] ?? run.status}
                    </span>
                  </td>
                  <td className="py-2 pr-3 text-slate-600">{formatTime(run.started_at)}</td>
                  <td className="py-2 pr-3 text-slate-600">{formatDuration(run.duration_ms)}</td>
                  <td className="py-2 pr-3 text-slate-600">{run.added_count}</td>
                  <td className="max-w-[260px] truncate py-2 text-slate-500" title={run.error_message ?? ""}>
                    {run.error_message ?? "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <div>
        <Link href="/admin" className="text-sm text-slate-700 underline">
          ← 返回后台首页
        </Link>
      </div>
    </div>
  );
}

function TaskRow({ item }: { item: AdminTaskMonitorItem }) {
  const run = item.last_run;
  return (
    <tr data-testid="admin-task-row" className="border-b border-slate-100 last:border-0">
      <td className="py-2.5 pr-3">
        <p className="font-medium text-slate-900">{item.label}</p>
        <p className="text-xs text-slate-500">
          {item.source} · {item.task_name}
        </p>
        {item.coverage_start && item.coverage_end ? (
          <p className="text-xs text-slate-500">
            覆盖 {item.coverage_start} 至 {item.coverage_end}
          </p>
        ) : null}
      </td>
      <td className="py-2.5 pr-3 text-slate-700">{formatTime(run?.started_at ?? null)}</td>
      <td className="py-2.5 pr-3 text-slate-700">{formatDuration(run?.duration_ms ?? null)}</td>
      <td className="py-2.5 pr-3 text-slate-700">{run ? run.added_count : "—"}</td>
      <td className="py-2.5 pr-3">
        {run ? (
          <span
            className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ring-1 ${statusClass(run.status)}`}
          >
            {STATUS_LABELS[run.status] ?? run.status}
          </span>
        ) : (
          <span className="text-xs text-slate-500">未执行</span>
        )}
        {run?.env === "backfill" ? (
          <span className="ml-1 text-[11px] text-slate-500">backfill</span>
        ) : null}
      </td>
      <td
        className="max-w-[260px] truncate py-2.5 pr-3 text-xs text-slate-600"
        title={run?.error_message ?? ""}
      >
        {run?.error_message ?? "—"}
      </td>
      <td className="py-2.5">
        {!item.rerun_enabled ? (
          <span className="mb-1 block text-[11px] text-slate-400">仅查看</span>
        ) : null}
        {item.alert ? (
          <span
            data-testid="admin-task-alert"
            className="inline-flex rounded-full bg-rose-100 px-2 py-0.5 text-xs font-semibold text-rose-800"
          >
            连续失败 {item.fail_streak} 次
          </span>
        ) : (
          <span className="text-xs text-slate-500">{item.fail_streak}</span>
        )}
      </td>
    </tr>
  );
}
