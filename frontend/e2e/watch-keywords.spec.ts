/**
 * DR-049 监控词 E2E：注册 → /account/watches 添加/删除 → 空态。
 * 外部联想不访问；只验证站内 CRUD 与页面状态。
 */
import { expect, test } from "@playwright/test";

import { expectNoHorizontalOverflow, expectSiteCopyWithoutForbiddenWords } from "./helpers";

const PASSWORD = "E2e-Password-9";

function uniqueEmail(): string {
  return `e2e-watch-${Date.now()}-${Math.random().toString(16).slice(2, 8)}@example.com`;
}

test.describe("监控词（DR-049）", () => {
  test("游客访问 /account/watches 跳登录", async ({ page }) => {
    await page.goto("/account/watches");
    await page.waitForURL(/\/login\?next=/);
    await expect(page.locator('[data-testid="login-page"]')).toBeVisible();
  });

  test("加载失败进入独立不可用态，不显示空态", async ({ page }) => {
    const email = uniqueEmail();
    await page.goto("/register");
    await page.locator('[data-testid="register-email"]').fill(email);
    await page.locator('[data-testid="register-password"]').fill(PASSWORD);
    await page.locator('[data-testid="register-confirm"]').fill(PASSWORD);
    await page.locator('[data-testid="register-submit"]').click();
    await page.waitForURL((url) => url.pathname === "/");
    await page.route("**/api/watch-keywords", async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({ status: 500, contentType: "application/json", body: "{}" });
      } else {
        await route.continue();
      }
    });
    await page.goto("/account/watches");
    await expect(page.locator('[data-testid="watch-keyword-unavailable"]')).toBeVisible();
    await expect(page.locator('[data-testid="watch-keyword-empty"]')).toHaveCount(0);
    await page.unroute("**/api/watch-keywords");
    await page.request.delete("/api/auth/account", { data: { password: PASSWORD } });
  });

  test("登录后添加/删除监控词，空态与列表可用", async ({ page }) => {
    const email = uniqueEmail();
    await page.goto("/register");
    await page.locator('[data-testid="register-email"]').fill(email);
    await page.locator('[data-testid="register-password"]').fill(PASSWORD);
    await page.locator('[data-testid="register-confirm"]').fill(PASSWORD);
    await page.locator('[data-testid="register-submit"]').click();
    await page.waitForURL((url) => url.pathname === "/");

    await page.goto("/account/watches");
    await expect(page.locator('[data-testid="watch-page"]')).toBeVisible();
    await expect(page.locator('[data-testid="watch-keyword-empty"]')).toBeVisible();
    await expectNoHorizontalOverflow(page);
    await expectSiteCopyWithoutForbiddenWords(page);

    await page.locator('[data-testid="watch-keyword-input"]').fill("记账 广告");
    await page.locator('[data-testid="watch-keyword-submit"]').click();
    await expect(page.locator('[data-testid="watch-keyword-item"]').first()).toContainText(
      "记账 广告",
    );
    await expect(page.locator('[data-testid="watch-keyword-item"]').first()).toContainText(
      "监控中",
    );

    await page.setViewportSize({ width: 375, height: 812 });
    await expectNoHorizontalOverflow(page);
    await page.locator('[data-testid="watch-keyword-delete"]').first().click();
    await expect(page.locator('[data-testid="watch-keyword-empty"]')).toBeVisible();
    await page.request.delete("/api/auth/account", { data: { password: PASSWORD } });
  });
});
