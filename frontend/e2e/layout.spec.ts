/**
 * 版式用例：在桌面（1280×800）与移动端（375×812，mobile-375 项目）各跑一遍。
 *
 * 场景：产品经理用手机打开任意前台页面，首屏不破版（无横向溢出）；
 * 搜索结果页首屏必须出现结论；所有页面的站点文案不出现“今天/今日/无法理解”。
 */
import { expect, test } from "@playwright/test";

import {
  GWT_QUERIES,
  expectInFirstScreen,
  expectNoHorizontalOverflow,
  expectSiteCopyWithoutForbiddenWords,
  fetchFirstPublishedClusterId,
  fetchSearch,
} from "./helpers";

test.describe("版式：无横向溢出与站点文案红线", () => {
  for (const [name, path] of [
    ["首页", "/"],
    ["需求探针", "/demand"],
    ["搜索·验证假设", `/search?q=${encodeURIComponent(GWT_QUERIES.verify)}`],
    ["搜索·宽泛探索", `/search?q=${encodeURIComponent(GWT_QUERIES.explore)}`],
    ["搜索·低分兜底", `/search?q=${encodeURIComponent(GWT_QUERIES.fallback)}`],
  ] as const) {
    test(`${name}`, async ({ page }) => {
      const response = await page.goto(path);
      expect(response?.status()).toBe(200);
      await expectNoHorizontalOverflow(page);
      await expectSiteCopyWithoutForbiddenWords(page);
    });
  }

  test("搜索结果页首屏出现结论", async ({ page }) => {
    await page.goto(`/search?q=${encodeURIComponent(GWT_QUERIES.verify)}`);
    await expectInFirstScreen(
      page.locator('[data-testid="search-conclusion-text"]'),
      "一句话结论",
    );
  });

  test("竞品档案页与需求卡页", async ({ page, request }) => {
    const search = await fetchSearch(request, GWT_QUERIES.product);
    expect(search.intent, "种子数据应包含样本产品").toBe("product");
    if (search.intent !== "product") {
      return;
    }
    const clusterId = await fetchFirstPublishedClusterId(request);
    for (const path of [`/product/${search.product.id}`, `/cluster/${clusterId}`]) {
      await page.goto(path);
      await expect(page.locator('[data-testid="data-cutoff"]').first()).toBeVisible();
      await expectNoHorizontalOverflow(page);
      await expectSiteCopyWithoutForbiddenWords(page);
    }
  });
});
