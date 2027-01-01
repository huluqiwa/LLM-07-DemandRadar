/**
 * E2E 公共辅助：从公开 API 发现数据、对账页面数字、合规红线断言。
 *
 * 原则：用例不把 dev 库里的 ID 写死，一律运行时从公开 API 取；
 * 页面展示的数字与文案必须与 API 返回一致（数字只来自 SQL，见 AGENTS §3.6）。
 */
import { expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";

import type {
  ClusterDetailResponse,
  ClusterListResponse,
  ProductProfileResponse,
  SearchResponse,
} from "../lib/types";

/** 公开 API 地址，仅用于发现数据与对账；可用 E2E_API_URL 覆盖。 */
export const API_BASE_URL = process.env.E2E_API_URL ?? "http://127.0.0.1:8000";

/** 前台站点地址，与 playwright.config.ts 的 baseURL 同源；可用 E2E_BASE_URL 覆盖。 */
export const SITE_BASE_URL = process.env.E2E_BASE_URL ?? "http://127.0.0.1:3000";

/** 站点文案禁止出现的词（D10 双时间口径、DR-034 GWT-4）。 */
export const FORBIDDEN_SITE_WORDS = ["今天", "今日", "无法理解"] as const;

/** 评论摘要展示上限（AGENTS §3.6 合规红线）。 */
export const MAX_SUMMARY_CHARS = 60;

/** 用户生成内容的节点：做站点文案断言时剔除，用户原声里出现“今天”不算违规。 */
const USER_CONTENT_SELECTOR = [
  '[data-testid="evidence-summary"]',
  '[data-testid="cluster-title"]',
  '[data-testid="cluster-one-liner"]',
  '[data-testid="demand-probe-term"]',
].join(", ");

/** spec DR-034 GWT-1~4 的查询词；依赖种子目录里的记账理财品类与「喵喵记账」。 */
export const GWT_QUERIES = {
  product: "喵喵记账",
  verify: "记账 广告",
  explore: "记账",
  fallback: "asdfgh",
} as const;

/** 日期口径统一为“数据截止 YYYY-MM-DD”或 ISO 日期。 */
export const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

async function getJson<T>(request: APIRequestContext, path: string): Promise<T> {
  const resp = await request.get(`${API_BASE_URL}${path}`, {
    headers: { Accept: "application/json" },
  });
  expect(resp.ok(), `GET ${path} 应成功，实际 ${resp.status()}`).toBeTruthy();
  return (await resp.json()) as T;
}

/** 调公开搜索接口（与页面同一数据源）。 */
export function fetchSearch(request: APIRequestContext, query: string): Promise<SearchResponse> {
  return getJson<SearchResponse>(request, `/api/search?q=${encodeURIComponent(query)}`);
}

/** 取一个已发布簇的 ID（榜单第一条）。 */
export async function fetchFirstPublishedClusterId(request: APIRequestContext): Promise<number> {
  const list = await getJson<ClusterListResponse>(request, "/api/clusters?page=1&size=20");
  expect(list.items.length, "库中应至少有一个已发布簇").toBeGreaterThan(0);
  return list.items[0].id;
}

/** 取需求卡详情（与页面同一数据源）。 */
export function fetchClusterDetail(
  request: APIRequestContext,
  clusterId: number,
): Promise<ClusterDetailResponse> {
  return getJson<ClusterDetailResponse>(request, `/api/clusters/${clusterId}`);
}

/** 取竞品档案（与页面同一数据源）。 */
export function fetchProfile(
  request: APIRequestContext,
  productId: number,
): Promise<ProductProfileResponse> {
  return getJson<ProductProfileResponse>(request, `/api/products/${productId}/profile`);
}

/** 按 Unicode 字符计数（与 EvidenceSummary 的截断口径一致）。 */
export function charCount(text: string): number {
  return Array.from(text.trim()).length;
}

/** 站点文案不得出现“今天/今日/无法理解”（剔除用户原声与簇标题后判断）。 */
export async function expectSiteCopyWithoutForbiddenWords(page: Page): Promise<void> {
  const siteText = await page.locator("body").evaluate((body, selector) => {
    const clone = body.cloneNode(true) as HTMLElement;
    clone.querySelectorAll(selector).forEach((node) => node.remove());
    return clone.textContent ?? "";
  }, USER_CONTENT_SELECTOR);
  for (const word of FORBIDDEN_SITE_WORDS) {
    expect(siteText, `站点文案不得出现「${word}」`).not.toContain(word);
  }
}

/** 页面上所有评论摘要 ≤60 字，且组件声明的字符数与真实文本一致。 */
export async function expectSummariesWithinLimit(page: Page): Promise<void> {
  const summaries = page.locator('[data-testid="evidence-summary"]');
  const count = await summaries.count();
  expect(count, "页面应有至少一条证据摘要").toBeGreaterThan(0);
  for (let index = 0; index < count; index += 1) {
    const summary = summaries.nth(index);
    const text = (await summary.textContent()) ?? "";
    const length = charCount(text);
    expect(length, `第 ${index + 1} 条摘要不得超过 ${MAX_SUMMARY_CHARS} 字`).toBeLessThanOrEqual(
      MAX_SUMMARY_CHARS,
    );
    expect(
      await summary.getAttribute("data-char-count"),
      "data-char-count 应等于真实字符数",
    ).toBe(String(length));
  }
}

/** 外链必须是 http(s)、新窗口打开且带 noopener noreferrer。 */
export async function expectSafeExternalLink(link: Locator): Promise<void> {
  const href = await link.getAttribute("href");
  expect(href, "证据外链地址").toMatch(/^https?:\/\//);
  await expect(link, "证据外链应新窗口打开").toHaveAttribute("target", "_blank");
  const rel = ((await link.getAttribute("rel")) ?? "").split(/\s+/);
  expect(rel, "证据外链应带 noopener noreferrer").toEqual(
    expect.arrayContaining(["noopener", "noreferrer"]),
  );
}

/** 元素应完整出现在首屏（视口内）。 */
export async function expectInFirstScreen(locator: Locator, what: string): Promise<void> {
  await expect(locator, `${what} 应完整出现在首屏`).toBeInViewport({ ratio: 1 });
}

/** 页面无横向溢出（document 宽度不超过视口）。 */
export async function expectNoHorizontalOverflow(page: Page): Promise<void> {
  const { scrollWidth, innerWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(scrollWidth, `页面不应出现横向溢出（scrollWidth ${scrollWidth} > ${innerWidth}）`).toBeLessThanOrEqual(
    innerWidth,
  );
}

/** 按 DOM 顺序返回若干 testid 的索引，用于断言区块顺序。 */
export async function testidOrder(page: Page, testids: string[]): Promise<number[]> {
  return page.evaluate((ids) => {
    const positions = ids.map((id) => {
      const node = document.querySelector(`[data-testid="${id}"]`);
      if (!node) {
        return -1;
      }
      return Array.from(document.querySelectorAll("*")).indexOf(node);
    });
    return positions;
  }, testids);
}

/** 断言区块按给定顺序出现（每个都存在，且 DOM 顺序与给定顺序一致）。 */
export async function expectBlocksInOrder(page: Page, testids: string[]): Promise<void> {
  const order = await testidOrder(page, testids);
  for (let index = 0; index < testids.length; index += 1) {
    expect(order[index], `区块 ${testids[index]} 应存在`).toBeGreaterThanOrEqual(0);
  }
  const sorted = [...order].sort((a, b) => a - b);
  expect(order, `区块顺序应为 ${testids.join(" → ")}`).toEqual(sorted);
}
