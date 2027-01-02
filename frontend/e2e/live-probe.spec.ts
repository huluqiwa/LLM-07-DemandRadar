/**
 * DR-050 实时联想 E2E：搜索 fallback 面板、游客登录提示、登录后展示 mock 词条。
 * 外部联想不访问：浏览器路由 mock /api/live-probe。
 */
import { expect, test } from "@playwright/test";

import { expectNoHorizontalOverflow, expectSiteCopyWithoutForbiddenWords } from "./helpers";

const PASSWORD = "E2e-Password-9";
const FALLBACK_QUERY = "asdfgh";

function uniqueEmail(): string {
  return `e2e-live-${Date.now()}-${Math.random().toString(16).slice(2, 8)}@example.com`;
}

async function register(page: import("@playwright/test").Page, email: string): Promise<void> {
  await page.goto("/register");
  await page.locator('[data-testid="register-email"]').fill(email);
  await page.locator('[data-testid="register-password"]').fill(PASSWORD);
  await page.locator('[data-testid="register-confirm"]').fill(PASSWORD);
  await page.locator('[data-testid="register-submit"]').click();
  await page.waitForURL((url) => url.pathname === "/");
}

test.describe("实时联想（DR-050）", () => {
  test("游客点击实时探提示登录，不展示外部结果", async ({ page }) => {
    await page.route("**/api/live-probe?*", async (route) => {
      await route.fulfill({
        status: 401,
        contentType: "application/json",
        body: JSON.stringify({ code: "unauthorized", message: "请先登录", trace_id: "e2e" }),
      });
    });
    await page.goto(`/search?q=${encodeURIComponent(FALLBACK_QUERY)}`);
    const panel = page.locator('[data-testid="live-probe-panel"]');
    await expect(panel).toBeVisible();
    await panel.locator('[data-testid="live-probe-button"]').click();
    await expect(panel.locator('[data-testid="live-probe-login"]')).toBeVisible();
    await expectNoHorizontalOverflow(page);
    await expectSiteCopyWithoutForbiddenWords(page);
  });

  test("登录后点击实时探展示来源分组与词条，不写库", async ({ page }) => {
    const email = uniqueEmail();
    await register(page, email);
    await page.route("**/api/live-probe?*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          query: FALLBACK_QUERY,
          sources: [
            { source: "baidu", label: "百度", terms: ["记账软件广告", "记账自动记账"] },
            { source: "360", label: "360", terms: ["记账工具"] },
          ],
          degraded: false,
          cached: false,
          blocked: false,
        }),
      });
    });
    await page.goto(`/search?q=${encodeURIComponent(FALLBACK_QUERY)}`);
    const panel = page.locator('[data-testid="live-probe-panel"]');
    await expect(panel).toBeVisible();
    await panel.locator('[data-testid="live-probe-button"]').click();
    await expect(panel.locator('[data-testid="live-probe-result"]')).toContainText("记账软件广告");
    await expect(panel.locator('[data-testid="live-probe-result"]')).toContainText("记账工具");
    await expect(panel).toContainText("未入库");
    await page.route("**/api/on-demand-jobs", async (route) => {
      if (route.request().method() !== "POST") {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({
          id: 9,
          keyword: FALLBACK_QUERY,
          status: "queued",
          item_count: 0,
          error_message: null,
          created_at: "2027-01-02T00:00:00Z",
          started_at: null,
          finished_at: null,
          expires_at: "2027-01-09T00:00:00Z",
          poll_seconds: 1,
          items: [],
        }),
      });
    });
    await page.route("**/api/on-demand-jobs/9", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: 9,
          keyword: FALLBACK_QUERY,
          status: "success",
          item_count: 1,
          error_message: null,
          created_at: "2027-01-02T00:00:00Z",
          started_at: "2027-01-02T00:00:01Z",
          finished_at: "2027-01-02T00:00:02Z",
          expires_at: "2027-01-09T00:00:00Z",
          poll_seconds: 1,
          items: [
            {
              id: 1,
              track_id: 1001,
              product_name: "测试 App",
              source_url: "https://example.test/app",
              rating: 2,
              review_date: "2027-01-01",
              summary_60: "临时评论摘要",
            },
          ],
        }),
      });
    });
    await panel.locator('[data-testid="on-demand-start"]').click();
    await expect(panel.locator('[data-testid="on-demand-job"]')).toContainText("补采完成");
    await expect(panel.locator('[data-testid="on-demand-job"]')).toContainText("临时评论摘要");
    await page.setViewportSize({ width: 375, height: 812 });
    await expectNoHorizontalOverflow(page);
    await page.request.delete("/api/auth/account", { data: { password: PASSWORD } });
  });
});
