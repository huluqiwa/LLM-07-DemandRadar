/**
 * 榜单首页 E2E（DR-031 GWT-1）。
 *
 * 场景：产品经理打开站点首页，首屏看到至少一张需求卡与“数据截止 YYYY-MM-DD”，
 * 页面不出现“今天/今日”；点击卡片可以进入对应的需求卡页。
 */
import { expect, test } from "@playwright/test";

import {
  expectInFirstScreen,
  expectNoHorizontalOverflow,
  expectSiteCopyWithoutForbiddenWords,
} from "./helpers";

test.describe("榜单首页（DR-031）", () => {
  test("GWT-1：首屏出现需求卡与数据截止日，点击卡片进入需求卡页", async ({ page }) => {
    const response = await page.goto("/");
    expect(response?.status(), "首页应返回 200").toBe(200);

    const cards = page.locator('[data-testid="cluster-card"]');
    await expect(cards.first()).toBeVisible();
    expect(await cards.count(), "首页应至少有一张需求卡").toBeGreaterThanOrEqual(1);
    await expectInFirstScreen(cards.first(), "第一张需求卡");

    await expect(page.locator('[data-testid="data-cutoff"]').first()).toContainText(
      /数据截止 \d{4}-\d{2}-\d{2}/,
    );

    await expectSiteCopyWithoutForbiddenWords(page);
    await expectNoHorizontalOverflow(page);

    // 榜单 → 需求卡：卡片链接指向 /cluster/{id}，点击后落到需求卡页并渲染顶部四块
    const firstLink = page.locator('[data-testid="cluster-card-link"]').first();
    const href = await firstLink.getAttribute("href");
    expect(href, "需求卡链接应为站内 /cluster/{id}").toMatch(/^\/cluster\/[1-9]\d*$/);
    await firstLink.click();
    await expect(page).toHaveURL(new RegExp(`${href}$`));
    await expect(page.locator('[data-testid="cluster-top-blocks"]')).toBeVisible();
  });
});
