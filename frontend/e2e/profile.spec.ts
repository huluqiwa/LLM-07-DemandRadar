/**
 * 竞品档案页 E2E（DR-032 GWT-1~5）。
 *
 * 场景：产品经理打开一款竞品的档案页，按固定顺序看到八块信息；
 * 点击差评主题堆叠条的某一段下钻到该主题证据并可按星级过滤；
 * 点击任一原声会在新窗口打开 App Store 来源页（地址来自 evidence.source_url）。
 *
 * 样本产品取「喵喵记账」（spec GWT-1 的查询词），种子数据下它有差评主题与原声。
 */
import { expect, test, type APIRequestContext } from "@playwright/test";

import type { ProductProfileResponse, ThemeEvidenceResponse } from "../lib/types";
import {
  API_BASE_URL,
  GWT_QUERIES,
  expectBlocksInOrder,
  expectNoHorizontalOverflow,
  expectSafeExternalLink,
  expectSiteCopyWithoutForbiddenWords,
  expectSummariesWithinLimit,
  fetchProfile,
  fetchSearch,
} from "./helpers";

/** 八块固定顺序（AGENTS §2.1）。 */
const BLOCK_ORDER = [
  "profile-header",
  "status-line",
  "theme-stack",
  "top-evidence",
  "substitutes",
  "feature-gaps",
  "comparison",
  "coverage-notice",
];

/** 取样本产品（种子里的「喵喵记账」）的档案。 */
async function fetchSampleProduct(request: APIRequestContext): Promise<ProductProfileResponse> {
  const search = await fetchSearch(request, GWT_QUERIES.product);
  expect(search.intent, "种子数据应包含产品「喵喵记账」").toBe("product");
  if (search.intent !== "product") {
    throw new Error("种子数据缺少样本产品");
  }
  return fetchProfile(request, search.product.id);
}

test.describe("竞品档案页（DR-032）", () => {
  test("GWT-1/GWT-2/GWT-5：八块固定顺序、覆盖区间声明、摘要不超过 60 字", async ({
    page,
    request,
  }) => {
    const profile = await fetchSampleProduct(request);
    const response = await page.goto(`/product/${profile.product.id}`);
    expect(response?.status(), "档案页应返回 200").toBe(200);

    await expectBlocksInOrder(page, BLOCK_ORDER);
    await expect(page.locator('[data-testid="coverage-text"]')).toContainText(
      /评论覆盖 \d{4}-\d{2}-\d{2} 至 \d{4}-\d{2}-\d{2}/,
    );

    // “样本区间不足”徽标与接口判定一致
    const badge = page.locator('[data-testid="sample-insufficient-badge"]');
    if (profile.sample_sufficient) {
      await expect(badge).toHaveCount(0);
    } else {
      expect(await badge.count(), "样本不足时应显示徽标").toBeGreaterThan(0);
    }

    // 横向对照表逐行标注不可比原因（停用优先，其次样本不足，否则样本充足），顺序与接口一致
    const comparisonRows = page.locator('[data-testid="comparison-row"]');
    await expect(comparisonRows).toHaveCount(profile.comparison.length);
    for (let index = 0; index < profile.comparison.length; index += 1) {
      const row = profile.comparison[index];
      const statusCell = comparisonRows.nth(index).locator("td").last();
      if (row.is_active === false) {
        await expect(statusCell).toContainText(row.inactive_label ?? "已停用");
      } else if (row.sample_sufficient) {
        await expect(statusCell).toContainText("样本充足");
      } else {
        await expect(statusCell).toContainText(row.sample_label ?? "样本区间不足");
      }
    }

    // 直接访问不显示搜索横幅（横幅只对 ?from=search 显示，见搜索用例 GWT-1）
    await expect(page.locator('[data-testid="search-theme-change-banner"]')).toHaveCount(0);

    await expectSummariesWithinLimit(page);
    await expectSiteCopyWithoutForbiddenWords(page);
    await expectNoHorizontalOverflow(page);
  });

  test("GWT-3：点击原声新窗口打开 App Store 来源页，地址来自 evidence.source_url", async ({
    page,
    request,
    context,
  }) => {
    const profile = await fetchSampleProduct(request);
    expect(profile.top_evidence.length, "样本产品近 30 日应有原声").toBeGreaterThan(0);
    await page.goto(`/product/${profile.product.id}`);

    // 站外请求一律返回假响应：用例只验证“新窗口打开的地址”，不依赖公网可达
    await context.route(
      /^https?:\/\/(?!(127\.0\.0\.1|localhost)(:|\/))/,
      (route) =>
        route.fulfill({
          status: 200,
          contentType: "text/html",
          body: "<!doctype html><title>e2e</title>",
        }),
    );

    const firstLink = page
      .locator('[data-testid="top-evidence-item"] [data-testid="evidence-source-link"]')
      .first();
    await expectSafeExternalLink(firstLink);
    const href = await firstLink.getAttribute("href");
    expect(href, "原声链接地址应来自接口").toBe(profile.top_evidence[0].source_url);

    const [newPage] = await Promise.all([context.waitForEvent("page"), firstLink.click()]);
    await newPage.waitForLoadState("domcontentloaded");
    expect(newPage.url(), "新窗口应打开来源地址").toBe(href);
    await newPage.close();
    await expect(page).toHaveURL(new RegExp(`/product/${profile.product.id}(\\?|$)`));
  });

  test("GWT-4：点击主题堆叠条分段下钻到主题证据，可按星级过滤", async ({ page, request }) => {
    const profile = await fetchSampleProduct(request);
    test.skip(profile.themes.length === 0, "样本产品近 30 日没有差评主题");
    await page.goto(`/product/${profile.product.id}`);

    const firstSegment = page.locator('[data-testid="theme-segment"]').first();
    const themeKey = await firstSegment.getAttribute("data-theme");
    expect(themeKey, "主题分段应带 data-theme").toBeTruthy();
    await firstSegment.click();
    await expect(page).toHaveURL(new RegExp(`[?&]theme=${themeKey}(&|$)`));
    await expect(page.locator('[data-testid="theme-evidence-panel"]')).toBeVisible();

    const resp = await request.get(
      `${API_BASE_URL}/api/products/${profile.product.id}/evidence?theme=${themeKey}`,
      { headers: { Accept: "application/json" } },
    );
    expect(resp.ok(), "主题证据接口应成功").toBeTruthy();
    const evidence = (await resp.json()) as ThemeEvidenceResponse;
    if (evidence.items.length === 0) {
      await expect(page.locator('[data-testid="theme-evidence-empty"]')).toBeVisible();
      return;
    }
    await expect(page.locator('[data-testid="theme-evidence-list"]')).toBeVisible();

    // 按星级过滤：选样本里存在的一个星级，过滤后所有证据都是该星级
    const rating = evidence.items[0].rating;
    test.skip(rating === null, "样本证据没有星级，无法验证过滤");
    await page
      .locator('[data-testid="rating-filter"]')
      .getByRole("link", { name: `${rating}星` })
      .click();
    await expect(page).toHaveURL(new RegExp(`[?&]theme=${themeKey}&rating=${rating}(&|$)`));
    const items = page.locator('[data-testid="theme-evidence-item"]');
    const itemCount = await items.count();
    expect(itemCount, "按星级过滤后应有证据").toBeGreaterThan(0);
    for (let index = 0; index < itemCount; index += 1) {
      await expect(items.nth(index)).toContainText(`${rating} 星`);
    }
    await expectSummariesWithinLimit(page);
  });

  test("非法编号与不存在的产品返回 404", async ({ page }) => {
    for (const id of ["999999999", "abc", "0"]) {
      const response = await page.goto(`/product/${id}`);
      expect(response?.status(), `/product/${id} 应返回 404`).toBe(404);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText("未找到这个产品");
      await expect(page.locator('[data-testid="profile-header"]')).toHaveCount(0);
    }
  });
});
