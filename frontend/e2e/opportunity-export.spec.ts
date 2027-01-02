/**
 * DR-054 证据包导出/分享 E2E：登录导出/复制/打印/生成分享链接，未登录只读打开与撤销。
 */
import fs from "node:fs/promises";

import { expect, test } from "@playwright/test";

import {
  expectNoHorizontalOverflow,
  expectSiteCopyWithoutForbiddenWords,
  fetchFirstPublishedClusterId,
} from "./helpers";

const PASSWORD = "E2e-Password-9";

function uniqueEmail(): string {
  return `e2e-export-${Date.now()}-${Math.random().toString(16).slice(2, 8)}@example.com`;
}

test.describe("证据包导出与分享（DR-054）", () => {
  test("游客点击导出跳登录，打印页也需登录", async ({ page, request }) => {
    const clusterId = await fetchFirstPublishedClusterId(request);
    await page.goto(`/opportunity/${clusterId}`);
    await expect(page.getByTestId("opportunity-actions")).toBeVisible();
    await page.getByTestId("opportunity-export-markdown").click();
    await page.waitForURL(/\/login\?next=/);

    await page.goto(`/opportunity/${clusterId}/print`);
    await page.waitForURL(/\/login\?next=%2Fopportunity%2F\d+%2Fprint/);
  });

  test("导出配置关闭时隐藏操作条，有效期选项来自后端配置", async ({ page, request }) => {
    const clusterId = await fetchFirstPublishedClusterId(request);
    await page.route("**/api/export-config", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          enabled: false,
          share_ttl_days: 14,
          share_min_ttl_days: 1,
          share_max_ttl_days: 90,
          share_option_days: [14, 30],
        }),
      });
    });
    await page.goto(`/opportunity/${clusterId}`);
    await expect(page.getByTestId("opportunity-actions-disabled")).toBeVisible();
    await expect(page.getByTestId("opportunity-export-markdown")).toHaveCount(0);
    await expect(page.getByTestId("opportunity-create-share")).toHaveCount(0);

    await page.unroute("**/api/export-config");
    await page.route("**/api/export-config", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          enabled: true,
          share_ttl_days: 14,
          share_min_ttl_days: 1,
          share_max_ttl_days: 90,
          share_option_days: [14, 30],
        }),
      });
    });
    await page.reload();
    await expect(page.getByTestId("opportunity-actions")).toBeVisible();
    await expect(page.getByTestId("opportunity-share-expires")).toHaveValue("14");
    const optionTexts = await page
      .getByTestId("opportunity-share-expires")
      .locator("option")
      .allTextContents();
    expect(optionTexts).toEqual(["14 天", "30 天"]);

    await page.unroute("**/api/export-config");
    await page.route("**/api/export-config", async (route) => {
      await route.fulfill({ status: 500, body: "{}" });
    });
    await page.reload();
    await expect(page.getByTestId("opportunity-actions-unavailable")).toBeVisible();
    await expect(page.getByTestId("opportunity-export-markdown")).toHaveCount(0);
  });

  test("登录后导出 Markdown/JSON、复制、打印、分享与撤销", async ({ page, context, request }) => {
    const clusterId = await fetchFirstPublishedClusterId(request);
    const email = uniqueEmail();
    await page.goto("/register");
    await page.locator('[data-testid="register-email"]').fill(email);
    await page.locator('[data-testid="register-password"]').fill(PASSWORD);
    await page.locator('[data-testid="register-confirm"]').fill(PASSWORD);
    await page.locator('[data-testid="register-submit"]').click();
    await page.waitForURL((url) => url.pathname === "/");

    await page.addInitScript(() => {
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: {
          writeText: async (text: string) => {
            (window as unknown as { __copiedText?: string }).__copiedText = text;
          },
        },
      });
    });

    await page.goto(`/opportunity/${clusterId}`);
    await expect(page.getByTestId("opportunity-actions")).toBeVisible();
    await expect(page.getByTestId("opportunity-share-expires")).toHaveValue("30");
    await page.setViewportSize({ width: 375, height: 812 });
    await expectNoHorizontalOverflow(page);
    await page.setViewportSize({ width: 1280, height: 800 });
    const titleText = await page.getByTestId("opportunity-title").textContent();
    const verdictText = await page.getByTestId("opportunity-verdict-label").textContent();

    const [markdownDownload] = await Promise.all([
      page.waitForEvent("download"),
      page.getByTestId("opportunity-export-markdown").click(),
    ]);
    expect(markdownDownload.suggestedFilename()).toMatch(/\.md$/);
    const markdownPath = await markdownDownload.path();
    const markdown = await fs.readFile(markdownPath, "utf-8");
    expect(markdown).toContain("## 证据清单");
    expect(markdown).toContain("[E");
    expect(markdown).toContain("仅导出 ≤60 字摘要与公开来源链接");
    await expect(page.getByTestId("opportunity-action-message")).toContainText("已导出 Markdown");

    const [jsonDownload] = await Promise.all([
      page.waitForEvent("download"),
      page.getByTestId("opportunity-export-json").click(),
    ]);
    expect(jsonDownload.suggestedFilename()).toMatch(/\.json$/);
    const jsonPath = await jsonDownload.path();
    const parsed = JSON.parse(await fs.readFile(jsonPath, "utf-8")) as {
      cluster_id: number;
      export_meta: { cluster_id: number };
    };
    expect(parsed.cluster_id).toBe(clusterId);
    expect(parsed.export_meta.cluster_id).toBe(clusterId);

    await page.getByTestId("opportunity-copy-markdown").click();
    await expect(page.getByTestId("opportunity-action-message")).toContainText("已复制 Markdown");
    const copied = await page.evaluate(
      () => (window as unknown as { __copiedText?: string }).__copiedText ?? "",
    );
    expect(copied).toContain("## 证据清单");

    const [printPage] = await Promise.all([
      context.waitForEvent("page"),
      page.getByTestId("opportunity-print-link").click(),
    ]);
    await printPage.waitForLoadState("domcontentloaded");
    await expect(printPage).toHaveURL(new RegExp(`/opportunity/${clusterId}/print$`));
    await expect(printPage.getByTestId("print-button")).toBeVisible();
    await expect(printPage.getByTestId("opportunity-verdict")).toBeVisible();
    await expect(printPage.getByTestId("opportunity-actions")).toHaveCount(0);
    await printPage.emulateMedia({ media: "print" });
    await expect(printPage.getByTestId("print-button")).toBeHidden();
    await printPage.close();

    await page.getByTestId("opportunity-create-share").click();
    await expect(page.getByTestId("opportunity-share-url")).toBeVisible();
    const shareUrl = await page.getByTestId("opportunity-share-url").inputValue();
    expect(shareUrl).toContain("/share/opportunity/");

    const anonContext = await context.browser()!.newContext();
    const anonPage = await anonContext.newPage();
    await anonPage.goto(shareUrl);
    await expect(anonPage.getByTestId("share-notice")).toContainText("只读分享");
    await expect(anonPage.getByTestId("opportunity-title")).toHaveText(titleText ?? "");
    await expect(anonPage.getByTestId("opportunity-verdict-label")).toHaveText(
      verdictText ?? "",
    );
    await expect(anonPage.locator('meta[name="robots"]')).toHaveAttribute(
      "content",
      /noindex/i,
    );
    await expect(anonPage.getByTestId("opportunity-actions")).toHaveCount(0);
    await expect(anonPage.getByTestId("opportunity-export-markdown")).toHaveCount(0);
    await expectNoHorizontalOverflow(anonPage);
    await expectSiteCopyWithoutForbiddenWords(anonPage);
    await anonPage.setViewportSize({ width: 375, height: 812 });
    await expectNoHorizontalOverflow(anonPage);

    await page.locator('[data-testid^="opportunity-share-revoke-"]').first().click();
    await expect(page.getByTestId("opportunity-action-message")).toContainText("已撤销");
    const gone = await anonPage.reload();
    expect(gone?.status()).toBe(404);
    await anonContext.close();

    await page.request.delete("/api/auth/account", { data: { password: PASSWORD } });
  });
});
