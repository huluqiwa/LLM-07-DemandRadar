"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import type {
  CatalogCategory,
  CatalogList,
  CatalogProduct,
  CatalogSearchItem,
} from "@/lib/admin-catalog";
import { authFetch, loginPath } from "@/lib/auth-client";

type ApiError = { message?: string; code?: string };

const STATUS: Record<string, string> = {
  never: "未采集",
  pending: "待补采",
  running: "补采中",
  success: "正常",
  partial: "部分成功",
  failed: "失败",
};

function label(product: CatalogProduct): string {
  if (!product.collect_enabled) return "已停用";
  return STATUS[product.last_collect_status] ?? product.last_collect_status;
}

function badge(product: CatalogProduct): string {
  if (!product.collect_enabled) return "bg-slate-100 text-slate-600 ring-slate-200";
  if (product.last_collect_status === "success") {
    return "bg-emerald-50 text-emerald-800 ring-emerald-200";
  }
  if (["pending", "running"].includes(product.last_collect_status)) {
    return "bg-sky-50 text-sky-800 ring-sky-200";
  }
  if (product.last_collect_status === "partial") {
    return "bg-amber-50 text-amber-800 ring-amber-200";
  }
  return "bg-rose-50 text-rose-800 ring-rose-200";
}

function time(value: string | null): string {
  return value ? value.replace("T", " ").slice(0, 19) : "—";
}

function sampleText(item: CatalogSearchItem): string {
  if (item.sample_error) return "样本未知";
  if (!item.sample) return "—";
  return `近 30 日 ${item.sample.capped ? "50+" : item.sample.reviews_30d ?? 0} 条`;
}

export function AdminCatalogWorkbench({
  initialList,
  initialCategories,
}: {
  initialList: CatalogList | null;
  initialCategories: CatalogCategory[];
}) {
  const router = useRouter();
  const [list, setList] = useState<CatalogList | null>(initialList);
  const [page, setPage] = useState(initialList?.page ?? 1);
  const [categories] = useState<CatalogCategory[]>(initialCategories);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<CatalogSearchItem[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [selected, setSelected] = useState<CatalogSearchItem | null>(null);
  const [categoryCode, setCategoryCode] = useState(
    initialCategories.find((item) => item.is_active)?.code ?? "",
  );
  const [aliases, setAliases] = useState("");
  const [note, setNote] = useState("");
  const [confirmMessage, setConfirmMessage] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);

  const activeCategories = categories.filter((item) => item.is_active);

  async function call(
    path: string,
    method: "GET" | "POST" | "PATCH",
    body?: Record<string, unknown>,
  ): Promise<{ status: number; payload: unknown }> {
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
    return { status: resp.status, payload };
  }

  async function refresh(nextPage = page): Promise<void> {
    const { status, payload } = await call(
      `/api/admin/catalog?page=${nextPage}&size=100`,
      "GET",
    );
    if (status === 200) {
      setList(payload as CatalogList);
      setPage(nextPage);
    }
  }

  async function submitSearch(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const text = query.trim();
    if (!text || searching) {
      setSearchError("请输入要搜索的产品名或关键词");
      return;
    }
    setSearching(true);
    setSearchError(null);
    setResults([]);
    try {
      const { status, payload } = await call(
        `/api/admin/catalog/search?q=${encodeURIComponent(text)}`,
        "GET",
      );
      if (status !== 200) {
        throw new Error((payload as ApiError).message ?? "搜索失败");
      }
      const body = payload as { items?: CatalogSearchItem[]; error?: string };
      if (body.error) throw new Error("App Store 搜索暂时不可用，请稍后重试");
      setResults(body.items ?? []);
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : "搜索失败");
    } finally {
      setSearching(false);
    }
  }

  function choose(item: CatalogSearchItem): void {
    if (item.already_added_product_id !== null) {
      setMessage(`该产品已在目录中（#${item.already_added_product_id}）`);
      return;
    }
    setSelected(item);
    setConfirmMessage(null);
    setAliases("");
    setNote("");
    setCategoryCode(activeCategories[0]?.code ?? "");
    setError(null);
    setMessage(null);
  }

  async function add(confirmSparse: boolean): Promise<void> {
    if (!selected || pending) return;
    if (!categoryCode) {
      setError("请选择品类");
      return;
    }
    setPending(true);
    setError(null);
    try {
      const aliasList = aliases
        .split(/[,，\n]/)
        .map((value) => value.trim())
        .filter(Boolean);
      const { status, payload } = await call("/api/admin/catalog", "POST", {
        track_id: selected.track_id,
        category_code: categoryCode,
        aliases: aliasList,
        note: note.trim() || null,
        confirm_sparse: confirmSparse,
      });
      if (status === 409) {
        setConfirmMessage((payload as ApiError).message ?? "该产品样本稀疏，确认后仍可加入");
        return;
      }
      if (status !== 200 && status !== 201) {
        throw new Error((payload as ApiError).message ?? "加入失败");
      }
      const body = payload as { created?: boolean; product?: CatalogProduct };
      setMessage(
        body.created
          ? `已加入：${body.product?.name ?? selected.name}，后台补采已启动`
          : "该产品已存在，已定位到目录记录",
      );
      setSelected(null);
      setResults([]);
      await refresh(1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加入失败");
    } finally {
      setPending(false);
    }
  }

  async function patch(product: CatalogProduct, body: Record<string, unknown>): Promise<void> {
    if (busyId !== null) return;
    setBusyId(product.id);
    setError(null);
    try {
      const { status, payload } = await call(`/api/admin/catalog/${product.id}`, "PATCH", body);
      if (status !== 200) throw new Error((payload as ApiError).message ?? "操作失败");
      const updated = (payload as { product?: CatalogProduct }).product;
      if (updated) {
        setList((current) =>
          current
            ? { ...current, items: current.items.map((row) => (row.id === updated.id ? updated : row)) }
            : current,
        );
      }
      setMessage("已保存");
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusyId(null);
    }
  }

  async function retry(product: CatalogProduct): Promise<void> {
    if (busyId !== null) return;
    setBusyId(product.id);
    setError(null);
    try {
      const { status, payload } = await call(`/api/admin/catalog/${product.id}/backfill`, "POST");
      if (status !== 202) throw new Error((payload as ApiError).message ?? "补采启动失败");
      setMessage(`已启动补采：#${product.id}`);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "补采启动失败");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="mt-6 space-y-8">
      <section className="rounded-2xl border border-slate-200 bg-white p-5">
        <h2 className="text-base font-semibold text-slate-900">搜索 App Store</h2>
        <form onSubmit={submitSearch} className="mt-3 flex flex-wrap gap-2">
          <input
            data-testid="catalog-search-input"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="输入产品名或关键词，如：网盘"
            maxLength={50}
            className="min-w-[240px] flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm"
          />
          <button
            data-testid="catalog-search-submit"
            type="submit"
            disabled={searching}
            className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
          >
            {searching ? "搜索中…" : "搜索"}
          </button>
        </form>
        {searchError ? (
          <p data-testid="catalog-search-error" className="mt-3 text-sm text-rose-700">
            {searchError}
          </p>
        ) : null}
        {results.length > 0 ? (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full min-w-[760px] text-left text-sm">
              <thead className="border-b border-slate-200 text-xs text-slate-500">
                <tr>
                  <th className="py-2 pr-3">产品</th>
                  <th className="py-2 pr-3">评分</th>
                  <th className="py-2 pr-3">评分数</th>
                  <th className="py-2 pr-3">近 30 日样本</th>
                  <th className="py-2 pr-3">覆盖区间</th>
                  <th className="py-2">操作</th>
                </tr>
              </thead>
              <tbody>
                {results.map((item) => (
                  <tr key={item.track_id} data-testid="catalog-search-result" className="border-b border-slate-100">
                    <td className="py-2 pr-3">
                      <div className="font-medium text-slate-900">{item.name}</div>
                      <div className="text-xs text-slate-500">
                        trackId {item.track_id} · {item.seller ?? "—"}
                      </div>
                    </td>
                    <td className="py-2 pr-3">{item.avg_rating ?? "—"}</td>
                    <td className="py-2 pr-3">{item.rating_count ?? "—"}</td>
                    <td className="py-2 pr-3">{sampleText(item)}</td>
                    <td className="py-2 pr-3 text-xs text-slate-600">
                      {item.sample?.coverage_start ?? "—"} ~ {item.sample?.coverage_end ?? "—"}
                    </td>
                    <td className="py-2">
                      {item.already_added_product_id !== null ? (
                        <Link
                          href={`/product/${item.already_added_product_id}`}
                          className="text-xs font-medium underline"
                        >
                          已存在 #{item.already_added_product_id}
                        </Link>
                      ) : (
                        <button
                          data-testid="catalog-add-button"
                          type="button"
                          onClick={() => choose(item)}
                          className="rounded-lg border border-slate-300 px-3 py-1 text-xs"
                        >
                          加入
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>

      {message ? (
        <p data-testid="catalog-message" className="rounded-lg bg-emerald-50 px-4 py-3 text-sm text-emerald-800">
          {message}
        </p>
      ) : null}
      {error ? (
        <p data-testid="catalog-error" className="rounded-lg bg-rose-50 px-4 py-3 text-sm text-rose-800">
          {error}
        </p>
      ) : null}

      <section className="rounded-2xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900">采集目录</h2>
          <span className="text-xs text-slate-500">共 {list?.total ?? 0} 款</span>
        </div>
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[980px] text-left text-sm">
            <thead className="border-b border-slate-200 text-xs text-slate-500">
              <tr>
                <th className="py-2 pr-3">产品</th>
                <th className="py-2 pr-3">品类</th>
                <th className="py-2 pr-3">采集状态</th>
                <th className="py-2 pr-3">最近成功</th>
                <th className="py-2 pr-3">覆盖区间</th>
                <th className="py-2 pr-3">操作</th>
              </tr>
            </thead>
            <tbody>
              {(list?.items ?? []).map((product) => (
                <tr key={product.id} data-testid="catalog-product-row" className="border-b border-slate-100">
                  <td className="py-2 pr-3">
                    <Link href={`/product/${product.id}`} className="font-medium underline">
                      {product.name}
                    </Link>
                    <div className="text-xs text-slate-500">
                      #{product.id} · trackId {product.track_id}
                    </div>
                  </td>
                  <td className="py-2 pr-3">
                    <select
                      data-testid="catalog-category-select"
                      value={product.category_code ?? ""}
                      disabled={busyId !== null}
                      onChange={(event) =>
                        void patch(product, { category_code: event.target.value })
                      }
                      className="rounded-lg border border-slate-300 px-2 py-1 text-xs"
                    >
                      <option value="" disabled>
                        未分类
                      </option>
                      {activeCategories.map((item) => (
                        <option key={item.code} value={item.code}>
                          {item.name}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="py-2 pr-3">
                    <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ring-1 ${badge(product)}`}>
                      {label(product)}
                    </span>
                    {product.last_collect_error ? (
                      <div className="mt-1 max-w-[220px] text-xs text-rose-700">
                        {product.last_collect_error}
                      </div>
                    ) : null}
                  </td>
                  <td className="py-2 pr-3 text-xs text-slate-600">{time(product.last_collected_at)}</td>
                  <td className="py-2 pr-3 text-xs text-slate-600">
                    {product.coverage_start ?? "—"} ~ {product.coverage_end ?? "—"}
                  </td>
                  <td className="py-2">
                    <div className="flex flex-wrap gap-2">
                      <button
                        data-testid="catalog-toggle"
                        type="button"
                        disabled={busyId !== null}
                        onClick={() =>
                          void patch(product, { collect_enabled: !product.collect_enabled })
                        }
                        className="rounded-lg border border-slate-300 px-2 py-1 text-xs"
                      >
                        {product.collect_enabled ? "停用" : "启用"}
                      </button>
                      {product.collect_enabled ? (
                        <button
                          data-testid="catalog-retry"
                          type="button"
                          disabled={busyId !== null}
                          onClick={() => void retry(product)}
                          className="rounded-lg border border-slate-300 px-2 py-1 text-xs"
                        >
                          重试补采
                        </button>
                      ) : null}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {list && list.total_pages > 1 ? (
            <div className="mt-3 flex items-center justify-end gap-2 text-xs">
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => void refresh(page - 1)}
                className="rounded-lg border border-slate-300 px-2 py-1 disabled:opacity-40"
              >
                上一页
              </button>
              <span className="text-slate-500">
                {page} / {list.total_pages}
              </span>
              <button
                type="button"
                disabled={page >= list.total_pages}
                onClick={() => void refresh(page + 1)}
                className="rounded-lg border border-slate-300 px-2 py-1 disabled:opacity-40"
              >
                下一页
              </button>
            </div>
          ) : null}
          {list && list.items.length === 0 ? (
            <p className="py-6 text-center text-sm text-slate-500">目录为空</p>
          ) : null}
        </div>
      </section>

      {selected ? (
        <div data-testid="catalog-add-modal" className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <section className="w-full max-w-md rounded-2xl bg-white p-5 shadow-xl">
            <h2 className="text-base font-semibold text-slate-900">加入采集目录</h2>
            <p className="mt-1 text-sm text-slate-600">
              {selected.name}（trackId {selected.track_id}）
            </p>
            {confirmMessage ? (
              <div
                data-testid="catalog-sparse-warning"
                className="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900"
              >
                {confirmMessage}
              </div>
            ) : null}
            <label className="mt-4 block text-xs font-medium text-slate-600">
              品类
              <select
                data-testid="catalog-add-category"
                value={categoryCode}
                onChange={(event) => setCategoryCode(event.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              >
                <option value="" disabled>
                  请选择品类
                </option>
                {activeCategories.map((item) => (
                  <option key={item.code} value={item.code}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="mt-3 block text-xs font-medium text-slate-600">
              别名（可选，逗号分隔）
              <input
                value={aliases}
                onChange={(event) => setAliases(event.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </label>
            <label className="mt-3 block text-xs font-medium text-slate-600">
              备注（可选）
              <textarea
                value={note}
                onChange={(event) => setNote(event.target.value)}
                maxLength={200}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </label>
            <div className="mt-5 flex flex-wrap justify-end gap-2">
              <button
                type="button"
                onClick={() => setSelected(null)}
                className="rounded-lg border border-slate-300 px-4 py-2 text-sm"
              >
                取消
              </button>
              <button
                data-testid="catalog-add-confirm"
                type="button"
                disabled={pending}
                onClick={() => void add(confirmMessage !== null)}
                className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
              >
                {confirmMessage ? "确认仍要加入" : "加入"}
              </button>
            </div>
          </section>
        </div>
      ) : null}
    </div>
  );
}
