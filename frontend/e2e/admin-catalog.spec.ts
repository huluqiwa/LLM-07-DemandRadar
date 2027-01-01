/**
 * 后台采集目录 E2E（DR-047 关键链路）。
 *
 * 依赖 E2E_ADMIN_EMAIL / E2E_ADMIN_PASSWORD；未提供时跳过。
 * 外部 iTunes 搜索/加入全部用 Playwright 路由 mock，避免访问真实外网或污染 dev 产品表；
 * 真实服务/采集口径由 backend tests 覆盖。
 */
import { expect, test, type Page } from "@playwright/test";

const PASSWORD = "E2e-Password-9";

async function adminUiLogin(page: Page, email: string, password: string): Promise<void> {
  await page.goto("/login?next=/admin/catalog");
  await page.locator('[data-testid="login-email"]').fill(email);
  await page.locator('[data-testid="login-password"]').fill(password);
  await page.locator('[data-testid="login-submit"]').click();
  await page.waitForURL((url) => url.pathname === "/admin/catalog");
}

type Candidate = {
  track_id: number;
  name: string;
  seller: string | null;
  bundle_id: string | null;
  avg_rating: number | null;
  rating_count: number | null;
  artwork_url: string | null;
  already_added_product_id: number | null;
  collect_enabled: boolean | null;
  sample: {
    reviews_30d: number | null;
    capped: boolean;
    coverage_start: string | null;
    coverage_end: string | null;
    source: string;
  } | null;
  sample_error: string | null;
};

const CANDIDATE: Candidate = {
  track_id: 909090,
  name: "网盘测试候选",
  seller: "测试卖家",
  bundle_id: "com.example.catalog",
  avg_rating: 4.4,
  rating_count: 1200,
  artwork_url: null,
  already_added_product_id: null,
  collect_enabled: null,
  sample: {
    reviews_30d: 6,
    capped: false,
    coverage_start: "2026-12-01",
    coverage_end: "2026-12-20",
    source: "rss_page1",
  },
  sample_error: null,
};

test.describe("后台采集目录（DR-047）", () => {
  const adminEmail = process.env.E2E_ADMIN_EMAIL;
  const adminPassword = process.env.E2E_ADMIN_PASSWORD;

  test("搜索候选、稀疏确认后收录、重复候选定位", async ({ page }) => {
    test.skip(!adminEmail || !adminPassword, "未提供 E2E 管理员凭据，跳过采集目录用例");
    await adminUiLogin(page, adminEmail ?? "", adminPassword ?? "");
    await expect(page.locator('[data-testid="admin-catalog-page"]')).toBeVisible();
    await expect(page.locator('[data-testid="admin-catalog-link"]')).toHaveCount(0);
    await page.goto("/admin");
    await expect(page.locator('[data-testid="admin-catalog-link"]')).toBeVisible();
    await page.goto("/admin/catalog");

    await page.route("**/api/admin/catalog/search?*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [CANDIDATE], error: null }),
      });
    });
    let addCalls = 0;
    await page.route("**/api/admin/catalog", async (route) => {
      if (route.request().method() !== "POST") {
        await route.continue();
        return;
      }
      addCalls += 1;
      const body = route.request().postDataJSON() as { confirm_sparse?: boolean };
      if (!body.confirm_sparse) {
        await route.fulfill({
          status: 409,
          contentType: "application/json",
          body: JSON.stringify({
            code: "sparse_sample",
            message: "该产品近 30 日评论仅 6 条，收录后档案页将显示样本区间不足",
          }),
        });
        return;
      }
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          created: true,
          backfill_task_id: 999,
          product: {
            id: 9999,
            track_id: 909090,
            name: "网盘测试候选",
            category_code: "tools",
            category_name: "工具",
            collect_enabled: true,
            is_active: true,
            avg_rating: 4.4,
            rating_count: 1200,
            coverage_start: null,
            coverage_end: null,
            last_collected_at: null,
            last_collect_status: "pending",
            last_collect_error: null,
          },
        }),
      });
    });

    await page.locator('[data-testid="catalog-search-input"]').fill("网盘");
    await page.locator('[data-testid="catalog-search-submit"]').click();
    await expect(page.locator('[data-testid="catalog-search-result"]')).toContainText(
      "网盘测试候选",
    );
    await expect(page.locator('[data-testid="catalog-search-result"]')).toContainText(
      "近 30 日 6 条",
    );

    await page.locator('[data-testid="catalog-add-button"]').click();
    await page.locator('[data-testid="catalog-add-category"]').selectOption({ index: 1 });
    await page.locator('[data-testid="catalog-add-confirm"]').click();
    await expect(page.locator('[data-testid="catalog-sparse-warning"]')).toContainText(
      "近 30 日评论仅 6 条",
    );
    await page.locator('[data-testid="catalog-add-confirm"]').click();
    await expect(page.locator('[data-testid="catalog-message"]')).toContainText("已加入");
    expect(addCalls).toBe(2);

    // 已存在候选不显示“收录”按钮，直接给定位链接。
    await page.unroute("**/api/admin/catalog/search?*");
    await page.route("**/api/admin/catalog/search?*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [{ ...CANDIDATE, already_added_product_id: 9999, collect_enabled: true }],
          error: null,
        }),
      });
    });
    await page.locator('[data-testid="catalog-search-submit"]').click();
    await expect(page.locator('[data-testid="catalog-search-result"]')).toContainText(
      "已存在 #9999",
    );
    await expect(page.locator('[data-testid="catalog-add-button"]')).toHaveCount(0);
  });

  test("普通用户访问 /admin/catalog 显示无权限", async ({ page, request }) => {
    const email = `e2e-catalog-${Date.now()}-${Math.random().toString(16).slice(2, 8)}@example.com`;
    const resp = await request.post("/api/auth/register", {
      headers: { "Content-Type": "application/json" },
      data: { email, password: PASSWORD },
    });
    expect(resp.status()).toBe(201);
    await page.goto("/login?next=/admin/catalog");
    await page.locator('[data-testid="login-email"]').fill(email);
    await page.locator('[data-testid="login-password"]').fill(PASSWORD);
    await page.locator('[data-testid="login-submit"]').click();
    await page.waitForURL((url) => url.pathname === "/admin/catalog");
    await expect(page.locator('[data-testid="admin-catalog-forbidden"]')).toBeVisible();
    await request.delete("/api/auth/account", {
      headers: { "Content-Type": "application/json" },
      data: { password: PASSWORD },
    });
  });
});
