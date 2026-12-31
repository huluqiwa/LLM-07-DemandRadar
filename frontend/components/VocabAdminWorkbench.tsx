"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import type {
  AdminCategoryOption,
  AdminIntentTermItem,
  AdminThemeItem,
  AdminThemesResponse,
} from "@/lib/admin-server";
import { authFetch, loginPath } from "@/lib/auth-client";

type ApiErrorBody = { message?: string; code?: string };
type Tab = "themes" | "intent";

type ThemeDryrunSample = {
  evidence_id: number;
  product_id: number;
  summary_60: string;
  before_code: string | null;
  after_code: string | null;
};

type ThemeDryrunBucket = { count: number; samples: ThemeDryrunSample[] };
type ThemeDryrunSide = {
  matched: number;
  unmatched: number;
  by_theme: Record<string, number>;
};

type ThemeDryrunResult = {
  sample_size: number;
  before: ThemeDryrunSide;
  after: ThemeDryrunSide;
  newly_matched: ThemeDryrunBucket;
  lost_matched: ThemeDryrunBucket;
  changed_theme: ThemeDryrunBucket;
};

type IntentDryrunResult = {
  sample_size: number;
  before: { by_intent: Record<string, number> };
  after: { by_intent: Record<string, number> };
  changed_count: number;
  samples: Array<{
    query: string;
    before_intent: string;
    after_intent: string;
  }>;
};

type ThemeForm = {
  id: number | null;
  code: string;
  name: string;
  parentId: string;
  keywords: string;
  regexes: string;
  priority: string;
  isActive: boolean;
};

type IntentForm = {
  id: number | null;
  term: string;
  termType: "evaluative" | "category";
  categoryId: string;
  weight: string;
  isActive: boolean;
};

type ThemeDraftPayload = {
  id: number | null;
  code: string;
  name: string;
  parent_id: number | null;
  keywords: string[];
  regex_patterns: string[];
  priority: number;
  is_active: boolean;
};

type IntentDraftPayload = {
  term: string;
  term_type: "evaluative" | "category";
  category_id: number | null;
  weight: number;
  is_active: boolean;
};

function splitKeywords(value: string): string[] {
  return value
    .split(/\n+/)
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
}

function splitRegexes(value: string): string[] {
  return value
    .split(/\n+/)
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
}

function themeToForm(theme: AdminThemeItem): ThemeForm {
  return {
    id: theme.id,
    code: theme.code,
    name: theme.name,
    parentId: theme.parent_id === null ? "" : String(theme.parent_id),
    keywords: theme.keywords.join("\n"),
    regexes: theme.regex_patterns.join("\n"),
    priority: String(theme.priority),
    isActive: theme.is_active,
  };
}

function emptyThemeForm(): ThemeForm {
  return {
    id: null,
    code: "",
    name: "",
    parentId: "",
    keywords: "",
    regexes: "",
    priority: "0",
    isActive: true,
  };
}

function themeFormToDraft(form: ThemeForm): ThemeDraftPayload {
  const priority = Number(form.priority);
  return {
    id: form.id,
    code: form.code.trim(),
    name: form.name.trim(),
    parent_id: form.parentId.trim() ? Number(form.parentId) : null,
    keywords: splitKeywords(form.keywords),
    regex_patterns: splitRegexes(form.regexes),
    priority: Number.isFinite(priority) ? Math.trunc(priority) : 0,
    is_active: form.isActive,
  };
}

function intentToForm(item: AdminIntentTermItem): IntentForm {
  return {
    id: item.id,
    term: item.term,
    termType: item.term_type,
    categoryId: item.category_id === null ? "" : String(item.category_id),
    weight: String(item.weight),
    isActive: item.is_active,
  };
}

function emptyIntentForm(): IntentForm {
  return {
    id: null,
    term: "",
    termType: "evaluative",
    categoryId: "",
    weight: "1",
    isActive: true,
  };
}

function intentFormToDraft(form: IntentForm): IntentDraftPayload {
  const weight = Number(form.weight);
  return {
    term: form.term.trim(),
    term_type: form.termType,
    category_id:
      form.termType === "category" && form.categoryId.trim()
        ? Number(form.categoryId)
        : null,
    weight: Number.isFinite(weight) ? weight : 0,
    is_active: form.isActive,
  };
}

function ThemeDryrunSamples({ samples }: { samples: ThemeDryrunSample[] }) {
  if (samples.length === 0) {
    return <p className="mt-1 text-xs text-slate-500">无样例</p>;
  }
  return (
    <ul className="mt-2 space-y-1">
      {samples.map((sample) => (
        <li
          key={sample.evidence_id}
          className="rounded-lg bg-white p-2 text-xs text-slate-700"
        >
          <span className="text-slate-500">
            #{sample.evidence_id} · 产品 #{sample.product_id} ·{" "}
            {sample.before_code ?? "未命中"} → {sample.after_code ?? "未命中"}
          </span>
          <p className="mt-1 break-words">
            {sample.summary_60 || "（无摘要）"}
          </p>
        </li>
      ))}
    </ul>
  );
}

export function VocabAdminWorkbench({
  initialThemes,
  initialPendingTotal,
  initialIntentTerms,
  categories,
}: {
  initialThemes: AdminThemeItem[];
  initialPendingTotal: number;
  initialIntentTerms: AdminIntentTermItem[];
  categories: AdminCategoryOption[];
}) {
  const router = useRouter();
  const [tab, setTab] = useState<Tab>("themes");
  const [themes, setThemes] = useState<AdminThemeItem[]>(initialThemes);
  const [pendingTotal, setPendingTotal] = useState(initialPendingTotal);
  const [themeForm, setThemeForm] = useState<ThemeForm>(
    initialThemes.length > 0 ? themeToForm(initialThemes[0]) : emptyThemeForm(),
  );
  const [themeDryrun, setThemeDryrun] = useState<ThemeDryrunResult | null>(
    null,
  );

  const [intentTerms, setIntentTerms] =
    useState<AdminIntentTermItem[]>(initialIntentTerms);
  const [intentForm, setIntentForm] = useState<IntentForm>(
    initialIntentTerms.length > 0
      ? intentToForm(initialIntentTerms[0])
      : emptyIntentForm(),
  );
  const [intentDryrun, setIntentDryrun] = useState<IntentDryrunResult | null>(
    null,
  );

  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function callApi(
    path: string,
    method: "GET" | "POST" | "PATCH",
    body?: Record<string, unknown>,
  ): Promise<unknown> {
    const init: RequestInit = { method };
    if (method !== "GET") {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(body ?? {});
    }
    const resp = await authFetch(path, init);
    if (resp.status === 401) {
      router.replace(
        loginPath(window.location.pathname, window.location.search),
      );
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

  async function refreshThemes(): Promise<void> {
    const data = (await callApi(
      "/api/admin/themes",
      "GET",
    )) as AdminThemesResponse;
    setThemes(data.items);
    setPendingTotal(data.pending_candidate_total);
  }

  async function refreshIntentTerms(): Promise<void> {
    const data = (await callApi("/api/admin/intent-terms", "GET")) as {
      items: AdminIntentTermItem[];
    };
    setIntentTerms(data.items);
  }

  function selectTheme(theme: AdminThemeItem): void {
    setThemeForm(themeToForm(theme));
    setThemeDryrun(null);
  }

  function startNewTheme(): void {
    setThemeForm(emptyThemeForm());
    setThemeDryrun(null);
  }

  function buildThemeDraftList(): ThemeDraftPayload[] {
    const currentDraft = themeFormToDraft(themeForm);
    if (themeForm.id === null) {
      return [
        ...themes.map((theme) => themeFormToDraft(themeToForm(theme))),
        currentDraft,
      ];
    }
    return themes.map((theme) =>
      theme.id === themeForm.id
        ? currentDraft
        : themeFormToDraft(themeToForm(theme)),
    );
  }

  function dryrunTheme(): void {
    void runAction(async () => {
      if (!themeForm.code.trim() || !themeForm.name.trim()) {
        throw new Error("试跑前请填写主题编码和名称");
      }
      const result = (await callApi("/api/admin/themes/dryrun", "POST", {
        themes: buildThemeDraftList(),
      })) as ThemeDryrunResult;
      setThemeDryrun(result);
      return `试跑完成：抽样 ${result.sample_size} 条证据（未写入数据库）`;
    });
  }

  function saveTheme(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    void runAction(async () => {
      const draft = themeFormToDraft(themeForm);
      if (themeForm.id === null) {
        const result = (await callApi("/api/admin/themes", "POST", {
          code: draft.code,
          name: draft.name,
          parent_id: draft.parent_id,
          keywords: draft.keywords,
          regex_patterns: draft.regex_patterns,
          priority: draft.priority,
          is_active: draft.is_active,
        })) as { theme: AdminThemeItem };
        await refreshThemes();
        setThemeForm(themeToForm(result.theme));
        setThemeDryrun(null);
        return "已新建主题；下次归类生效，历史归类需重跑";
      }
      const result = (await callApi(
        `/api/admin/themes/${themeForm.id}`,
        "PATCH",
        {
          name: draft.name,
          parent_id: draft.parent_id,
          keywords: draft.keywords,
          regex_patterns: draft.regex_patterns,
          priority: draft.priority,
          is_active: draft.is_active,
        },
      )) as { theme: AdminThemeItem };
      await refreshThemes();
      setThemeForm(themeToForm(result.theme));
      setThemeDryrun(null);
      return "已保存主题；下次归类生效，历史归类需重跑";
    });
  }

  function exportThemes(): void {
    void runAction(async () => {
      const resp = await authFetch("/api/admin/themes/export", {
        method: "GET",
      });
      if (resp.status === 401) {
        router.replace(
          loginPath(window.location.pathname, window.location.search),
        );
        throw new Error("登录已失效，请重新登录");
      }
      if (!resp.ok) {
        throw new Error("导出失败，请稍后重试");
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "themes-export.json";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      return "已导出当前主题词表 JSON";
    });
  }

  function selectIntentTerm(item: AdminIntentTermItem): void {
    setIntentForm(intentToForm(item));
    setIntentDryrun(null);
  }

  function startNewIntentTerm(): void {
    setIntentForm(emptyIntentForm());
    setIntentDryrun(null);
  }

  function buildIntentDraftList(): IntentDraftPayload[] {
    const currentDraft = intentFormToDraft(intentForm);
    if (intentForm.id === null) {
      return [
        ...intentTerms.map((item) => intentFormToDraft(intentToForm(item))),
        currentDraft,
      ];
    }
    return intentTerms.map((item) =>
      item.id === intentForm.id
        ? currentDraft
        : intentFormToDraft(intentToForm(item)),
    );
  }

  function dryrunIntent(): void {
    void runAction(async () => {
      if (!intentForm.term.trim()) {
        throw new Error("试跑前请填写词条");
      }
      const result = (await callApi("/api/admin/intent-terms/dryrun", "POST", {
        terms: buildIntentDraftList(),
      })) as IntentDryrunResult;
      setIntentDryrun(result);
      return `试跑完成：抽样 ${result.sample_size} 条搜索词（未写入数据库）`;
    });
  }

  function saveIntent(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    void runAction(async () => {
      const draft = intentFormToDraft(intentForm);
      if (intentForm.id === null) {
        const result = (await callApi(
          "/api/admin/intent-terms",
          "POST",
          draft,
        )) as {
          item: AdminIntentTermItem;
        };
        await refreshIntentTerms();
        setIntentForm(intentToForm(result.item));
        setIntentDryrun(null);
        return "已新建意图词；参考缓存已刷新，新搜索立即生效";
      }
      const result = (await callApi(
        `/api/admin/intent-terms/${intentForm.id}`,
        "PATCH",
        {
          term: draft.term,
          category_id: draft.category_id,
          weight: draft.weight,
          is_active: draft.is_active,
        },
      )) as { item: AdminIntentTermItem };
      await refreshIntentTerms();
      setIntentForm(intentToForm(result.item));
      setIntentDryrun(null);
      return "已保存意图词；参考缓存已刷新，新搜索立即生效";
    });
  }

  function exportIntentTerms(): void {
    void runAction(async () => {
      const resp = await authFetch("/api/admin/intent-terms/export", {
        method: "GET",
      });
      if (resp.status === 401) {
        router.replace(
          loginPath(window.location.pathname, window.location.search),
        );
        throw new Error("登录已失效，请重新登录");
      }
      if (!resp.ok) {
        throw new Error("导出失败，请稍后重试");
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "intent-terms-export.json";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      return "已导出当前意图词表 JSON";
    });
  }

  const parentOptions = themes.filter(
    (theme) =>
      theme.id !== themeForm.id &&
      (theme.is_active || String(theme.id) === themeForm.parentId),
  );
  const themeDryrunCodes = themeDryrun
    ? Array.from(
        new Set([
          ...Object.keys(themeDryrun.before.by_theme),
          ...Object.keys(themeDryrun.after.by_theme),
        ]),
      ).sort(
        (a, b) =>
          (themeDryrun.after.by_theme[b] ?? 0) -
            (themeDryrun.after.by_theme[a] ?? 0) ||
          (themeDryrun.before.by_theme[b] ?? 0) -
            (themeDryrun.before.by_theme[a] ?? 0) ||
          a.localeCompare(b),
      )
    : [];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="mt-1 text-sm text-slate-600">
            主题词表与意图词表存数据库，修改前可先用最近 1000
            条数据试跑对比，保存后生效。
          </p>
        </div>
        <Link href="/admin" className="text-sm text-slate-700 underline">
          ← 返回后台首页
        </Link>
      </div>

      <div role="tablist" aria-label="词表类型" className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "themes"}
          data-testid="vocab-tab-themes"
          onClick={() => {
            setTab("themes");
            setMessage(null);
            setError(null);
          }}
          className={
            tab === "themes"
              ? "rounded-full bg-slate-900 px-3 py-1 text-xs font-medium text-white"
              : "rounded-full border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700"
          }
        >
          主题词表
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "intent"}
          data-testid="vocab-tab-intent"
          onClick={() => {
            setTab("intent");
            setMessage(null);
            setError(null);
          }}
          className={
            tab === "intent"
              ? "rounded-full bg-slate-900 px-3 py-1 text-xs font-medium text-white"
              : "rounded-full border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700"
          }
        >
          意图词表
        </button>
      </div>

      {message ? (
        <p
          role="status"
          data-testid="vocab-message"
          className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2 text-sm text-emerald-900"
        >
          {message}
        </p>
      ) : null}
      {error ? (
        <p
          role="alert"
          data-testid="vocab-error"
          className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-sm text-rose-900"
        >
          {error}
        </p>
      ) : null}

      {tab === "themes" ? (
        <div className="grid gap-5 lg:grid-cols-[minmax(0,320px)_minmax(0,1fr)]">
          <section className="rounded-2xl border border-slate-200 bg-white p-4">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-base font-semibold text-slate-900">
                主题列表
              </h2>
              <span
                data-testid="vocab-pending-total"
                className="text-xs text-slate-500"
              >
                未命中候选池 {pendingTotal} 条
              </span>
            </div>
            <button
              type="button"
              data-testid="vocab-theme-new"
              onClick={startNewTheme}
              className="mt-3 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
            >
              + 新建主题
            </button>
            <ul
              data-testid="vocab-theme-list"
              className="mt-3 max-h-[520px] space-y-2 overflow-auto"
            >
              {themes.map((theme) => (
                <li key={theme.id} data-testid="vocab-theme-row">
                  <button
                    type="button"
                    onClick={() => selectTheme(theme)}
                    className={
                      themeForm.id === theme.id
                        ? "w-full rounded-xl border border-slate-900 bg-slate-50 p-3 text-left"
                        : "w-full rounded-xl border border-slate-200 p-3 text-left hover:bg-slate-50"
                    }
                  >
                    <p className="text-sm font-medium text-slate-900">
                      {theme.name}
                      {theme.is_active ? "" : "（已停用）"}
                    </p>
                    <p className="mt-0.5 text-xs text-slate-500">
                      {theme.code} · 优先级 {theme.priority} · 命中证据{" "}
                      {theme.matched_evidence_count}
                    </p>
                  </button>
                </li>
              ))}
            </ul>
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-4">
            <h2 className="text-base font-semibold text-slate-900">
              {themeForm.id === null ? "新建主题" : `编辑主题 #${themeForm.id}`}
            </h2>
            <form onSubmit={saveTheme} className="mt-3 space-y-3">
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block text-sm text-slate-700">
                  主题编码（创建后不可改）
                  <input
                    data-testid="vocab-theme-code-input"
                    value={themeForm.code}
                    disabled={themeForm.id !== null}
                    onChange={(event) =>
                      setThemeForm((prev) => ({
                        ...prev,
                        code: event.target.value,
                      }))
                    }
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-100"
                  />
                </label>
                <label className="block text-sm text-slate-700">
                  名称
                  <input
                    data-testid="vocab-theme-name-input"
                    value={themeForm.name}
                    onChange={(event) =>
                      setThemeForm((prev) => ({
                        ...prev,
                        name: event.target.value,
                      }))
                    }
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </label>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block text-sm text-slate-700">
                  父级主题
                  <select
                    data-testid="vocab-theme-parent-select"
                    value={themeForm.parentId}
                    onChange={(event) =>
                      setThemeForm((prev) => ({
                        ...prev,
                        parentId: event.target.value,
                      }))
                    }
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  >
                    <option value="">无父级</option>
                    {parentOptions.map((theme) => (
                      <option key={theme.id} value={String(theme.id)}>
                        {theme.name}（{theme.code}）
                        {theme.is_active ? "" : "（已停用）"}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="block text-sm text-slate-700">
                  优先级（0–1000，越大越优先）
                  <input
                    data-testid="vocab-theme-priority-input"
                    type="number"
                    min={0}
                    max={1000}
                    value={themeForm.priority}
                    onChange={(event) =>
                      setThemeForm((prev) => ({
                        ...prev,
                        priority: event.target.value,
                      }))
                    }
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </label>
              </div>
              <label className="block text-sm text-slate-700">
                关键词（换行分隔，每行一个；关键词内可含逗号）
                <textarea
                  data-testid="vocab-theme-keywords-input"
                  rows={5}
                  value={themeForm.keywords}
                  onChange={(event) =>
                    setThemeForm((prev) => ({
                      ...prev,
                      keywords: event.target.value,
                    }))
                  }
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </label>
              <label className="block text-sm text-slate-700">
                正则规则（每行一条）
                <textarea
                  data-testid="vocab-theme-regex-input"
                  rows={3}
                  value={themeForm.regexes}
                  onChange={(event) =>
                    setThemeForm((prev) => ({
                      ...prev,
                      regexes: event.target.value,
                    }))
                  }
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs"
                />
              </label>
              <label className="flex items-center gap-2 text-sm text-slate-700">
                <input
                  data-testid="vocab-theme-active-input"
                  type="checkbox"
                  checked={themeForm.isActive}
                  onChange={(event) =>
                    setThemeForm((prev) => ({
                      ...prev,
                      isActive: event.target.checked,
                    }))
                  }
                />
                启用该主题规则
              </label>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="submit"
                  disabled={pending}
                  data-testid="vocab-theme-save"
                  className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
                >
                  保存
                </button>
                <button
                  type="button"
                  disabled={pending}
                  data-testid="vocab-theme-dryrun"
                  onClick={dryrunTheme}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-800 disabled:opacity-50"
                >
                  用最近 1000 条试跑
                </button>
                <button
                  type="button"
                  disabled={pending}
                  data-testid="vocab-theme-export"
                  onClick={exportThemes}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-800 disabled:opacity-50"
                >
                  导出 JSON
                </button>
              </div>
            </form>

            {themeDryrun ? (
              <div
                data-testid="vocab-theme-dryrun-result"
                aria-live="polite"
                className="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm"
              >
                <h3 className="font-semibold text-slate-900">
                  试跑结果（抽样 {themeDryrun.sample_size} 条，未保存任何改动）
                </h3>
                <p className="mt-2 text-slate-700">
                  改前命中 {themeDryrun.before.matched} / 未命中{" "}
                  {themeDryrun.before.unmatched}； 改后命中{" "}
                  {themeDryrun.after.matched} / 未命中{" "}
                  {themeDryrun.after.unmatched}
                </p>
                <p className="mt-1 text-slate-700">
                  新增命中 {themeDryrun.newly_matched.count} · 失配命中{" "}
                  {themeDryrun.lost_matched.count} · 改判{" "}
                  {themeDryrun.changed_theme.count}
                </p>
                <div
                  data-testid="vocab-theme-dryrun-by-theme"
                  className="mt-3 overflow-x-auto rounded-lg border border-slate-200 bg-white"
                >
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-slate-600">
                      <tr>
                        <th className="px-3 py-2 font-medium">主题编码</th>
                        <th className="px-3 py-2 font-medium">改前命中</th>
                        <th className="px-3 py-2 font-medium">改后命中</th>
                        <th className="px-3 py-2 font-medium">变化</th>
                      </tr>
                    </thead>
                    <tbody>
                      {themeDryrunCodes.map((code) => {
                        const beforeCount =
                          themeDryrun.before.by_theme[code] ?? 0;
                        const afterCount = themeDryrun.after.by_theme[code] ?? 0;
                        const diff = afterCount - beforeCount;
                        return (
                          <tr key={code} className="border-t border-slate-100">
                            <td className="px-3 py-1.5 font-mono text-slate-800">
                              {code}
                            </td>
                            <td className="px-3 py-1.5">{beforeCount}</td>
                            <td className="px-3 py-1.5">{afterCount}</td>
                            <td
                              className={
                                diff > 0
                                  ? "px-3 py-1.5 text-emerald-700"
                                  : diff < 0
                                    ? "px-3 py-1.5 text-rose-700"
                                    : "px-3 py-1.5 text-slate-500"
                              }
                            >
                              {diff > 0 ? `+${diff}` : String(diff)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                <div className="mt-3 grid gap-3 md:grid-cols-3">
                  <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3">
                    <p className="text-xs font-semibold text-emerald-900">
                      新增命中
                    </p>
                    <ThemeDryrunSamples
                      samples={themeDryrun.newly_matched.samples}
                    />
                  </div>
                  <div className="rounded-lg border border-rose-200 bg-rose-50 p-3">
                    <p className="text-xs font-semibold text-rose-900">
                      失配命中
                    </p>
                    <ThemeDryrunSamples
                      samples={themeDryrun.lost_matched.samples}
                    />
                  </div>
                  <div className="rounded-lg border border-amber-200 bg-amber-50 p-3">
                    <p className="text-xs font-semibold text-amber-900">改判</p>
                    <ThemeDryrunSamples
                      samples={themeDryrun.changed_theme.samples}
                    />
                  </div>
                </div>
              </div>
            ) : null}
          </section>
        </div>
      ) : (
        <div className="grid gap-5 lg:grid-cols-[minmax(0,320px)_minmax(0,1fr)]">
          <section className="rounded-2xl border border-slate-200 bg-white p-4">
            <h2 className="text-base font-semibold text-slate-900">
              意图词列表
            </h2>
            <button
              type="button"
              data-testid="vocab-intent-new"
              onClick={startNewIntentTerm}
              className="mt-3 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
            >
              + 新建意图词
            </button>
            <ul
              data-testid="vocab-intent-list"
              className="mt-3 max-h-[520px] space-y-2 overflow-auto"
            >
              {intentTerms.map((item) => (
                <li key={item.id} data-testid="vocab-intent-row">
                  <button
                    type="button"
                    onClick={() => selectIntentTerm(item)}
                    className={
                      intentForm.id === item.id
                        ? "w-full rounded-xl border border-slate-900 bg-slate-50 p-3 text-left"
                        : "w-full rounded-xl border border-slate-200 p-3 text-left hover:bg-slate-50"
                    }
                  >
                    <p className="text-sm font-medium text-slate-900">
                      {item.term}
                      {item.is_active ? "" : "（已停用）"}
                    </p>
                    <p className="mt-0.5 text-xs text-slate-500">
                      {item.term_type === "evaluative"
                        ? "评价词"
                        : `品类别名 · ${item.category_name ?? "未知品类"}`}{" "}
                      · 权重 {item.weight}
                    </p>
                  </button>
                </li>
              ))}
            </ul>
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-4">
            <h2 className="text-base font-semibold text-slate-900">
              {intentForm.id === null
                ? "新建意图词"
                : `编辑意图词 #${intentForm.id}`}
            </h2>
            <form onSubmit={saveIntent} className="mt-3 space-y-3">
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block text-sm text-slate-700">
                  词条
                  <input
                    data-testid="vocab-intent-term-input"
                    value={intentForm.term}
                    onChange={(event) =>
                      setIntentForm((prev) => ({
                        ...prev,
                        term: event.target.value,
                      }))
                    }
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </label>
                <label className="block text-sm text-slate-700">
                  类型
                  <select
                    data-testid="vocab-intent-type-select"
                    value={intentForm.termType}
                    disabled={intentForm.id !== null}
                    onChange={(event) =>
                      setIntentForm((prev) => ({
                        ...prev,
                        termType: event.target.value as
                          "evaluative" | "category",
                        categoryId:
                          event.target.value === "evaluative"
                            ? ""
                            : prev.categoryId,
                      }))
                    }
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-100"
                  >
                    <option value="evaluative">评价词（evaluative）</option>
                    <option value="category">品类别名（category）</option>
                  </select>
                </label>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block text-sm text-slate-700">
                  所属品类（品类别名必选）
                  <select
                    data-testid="vocab-intent-category-select"
                    value={intentForm.categoryId}
                    disabled={intentForm.termType !== "category"}
                    onChange={(event) =>
                      setIntentForm((prev) => ({
                        ...prev,
                        categoryId: event.target.value,
                      }))
                    }
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-100"
                  >
                    <option value="">请选择品类</option>
                    {categories.map((category) => (
                      <option key={category.id} value={String(category.id)}>
                        {category.name}（{category.code}）
                      </option>
                    ))}
                  </select>
                </label>
                <label className="block text-sm text-slate-700">
                  权重（0.01–1.00）
                  <input
                    data-testid="vocab-intent-weight-input"
                    type="number"
                    min={0.01}
                    max={1}
                    step={0.01}
                    value={intentForm.weight}
                    onChange={(event) =>
                      setIntentForm((prev) => ({
                        ...prev,
                        weight: event.target.value,
                      }))
                    }
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </label>
              </div>
              <label className="flex items-center gap-2 text-sm text-slate-700">
                <input
                  data-testid="vocab-intent-active-input"
                  type="checkbox"
                  checked={intentForm.isActive}
                  onChange={(event) =>
                    setIntentForm((prev) => ({
                      ...prev,
                      isActive: event.target.checked,
                    }))
                  }
                />
                启用该意图词
              </label>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="submit"
                  disabled={pending}
                  data-testid="vocab-intent-save"
                  className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
                >
                  保存
                </button>
                <button
                  type="button"
                  disabled={pending}
                  data-testid="vocab-intent-dryrun"
                  onClick={dryrunIntent}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-800 disabled:opacity-50"
                >
                  用最近 1000 条试跑
                </button>
                <button
                  type="button"
                  disabled={pending}
                  data-testid="vocab-intent-export"
                  onClick={exportIntentTerms}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-800 disabled:opacity-50"
                >
                  导出 JSON
                </button>
              </div>
            </form>

            {intentDryrun ? (
              <div
                data-testid="vocab-intent-dryrun-result"
                aria-live="polite"
                className="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm"
              >
                <h3 className="font-semibold text-slate-900">
                  试跑结果（抽样 {intentDryrun.sample_size}{" "}
                  条搜索词，未保存任何改动）
                </h3>
                <p className="mt-2 text-slate-700">
                  改前：
                  {Object.entries(intentDryrun.before.by_intent)
                    .map(([key, value]) => `${key} ${value}`)
                    .join(" / ")}
                </p>
                <p className="mt-1 text-slate-700">
                  改后：
                  {Object.entries(intentDryrun.after.by_intent)
                    .map(([key, value]) => `${key} ${value}`)
                    .join(" / ")}
                </p>
                <p className="mt-1 text-slate-700">
                  意图改判 {intentDryrun.changed_count} 条
                </p>
                {intentDryrun.samples.length > 0 ? (
                  <ul className="mt-2 space-y-1">
                    {intentDryrun.samples.map((sample, index) => (
                      <li
                        key={`${sample.query}-${index}`}
                        className="rounded-lg bg-white p-2 text-xs text-slate-700"
                      >
                        <span className="text-slate-500">
                          {sample.before_intent} → {sample.after_intent}
                        </span>
                        <span className="ml-2 break-words">{sample.query}</span>
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ) : null}
          </section>
        </div>
      )}
    </div>
  );
}
