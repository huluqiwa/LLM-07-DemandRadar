/**
 * 后台结构化标签页 E2E（DR-053）：游客访问跳登录；页面入口存在。
 */
import { expect, test } from "@playwright/test";

test.describe("后台结构化标签（DR-053）", () => {
  test("游客访问 /admin/tags 跳转登录", async ({ page }) => {
    await page.goto("/admin/tags");
    await expect(page).toHaveURL(/\/login\?next=%2Fadmin%2Ftags/);
    await expect(page.getByRole("heading", { name: "登录需求雷达" })).toBeVisible();
  });
});
