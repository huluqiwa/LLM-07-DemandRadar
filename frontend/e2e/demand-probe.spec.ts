/**
 * DR-048 需求探针 E2E（GWT-3/4）。
 *
 * 场景：产品经理从首页进入需求探针，看到“搜索意图，不是搜索量”的说明与跨源需求句，
 * 点“在现有证据里搜”跳到现有搜索；页面不出现评论正文、不出现空页。
 * 数据由本机后端真实聚合（每日采集），用例运行时从公开 API 对账，不写死关键词。
 */
import { expect, test } from "@playwright/test";

import { API_BASE_URL } from "./helpers";
import type { DemandProbeListResponse } from "../lib/types";

test.describe("需求探针（DR-048）", () => {
  test("GWT-3/4：首页入口 → 探针榜 → 来源/排名/天数 → 搜现有证据", async ({
    page,
    request,
  }) => {
    const resp = await request.get(`${API_BASE_URL}/api/demand-probes?limit=20`);
    expect(resp.ok(), "需求探针 API 应成功").toBeTruthy();
    const data = (await resp.json()) as DemandProbeListResponse;
    test.skip(data.items.length === 0, "本机尚无需求探针数据，跳过内容断言（空态单独覆盖）");

    await page.goto("/");
    const entry = page.locator('[data-testid="home-demand-link"]').first();
    await expect(entry).toBeVisible();
    await entry.click();
    await expect(page).toHaveURL(/\/demand$/);

    await expect(page.getByRole("heading", { name: "需求探针 Top 20" })).toBeVisible();
    await expect(page.locator('[data-testid="demand-probe-disclaimer"]').first()).toContainText(
      "不是搜索量",
    );
    await expect(page.locator('[data-testid="demand-updated-at"]').first()).toContainText(
      /\d{4}-\d{2}-\d{2}/,
    );

    const firstApi = data.items[0];
    const firstCard = page.locator('[data-testid="demand-probe-item"]').first();
    await expect(firstCard).toBeVisible();
    await expect(firstCard.locator('[data-testid="demand-probe-term"]')).toHaveText(
      firstApi.term,
    );
    await expect(firstCard).toContainText(`窗口内出现 ${firstApi.days_seen} 天`);
    for (const source of firstApi.sources) {
      await expect(firstCard).toContainText(`${source.label} #${source.best_rank}`);
    }
    await expect(firstCard).toContainText(firstApi.first_seen ?? "—");
    await expect(firstCard).toContainText(firstApi.last_seen ?? "—");
    if (firstApi.related_evidence_count > 0) {
      await expect(firstCard).toContainText(`已有竞品抱怨 ${firstApi.related_evidence_count} 条`);
    } else {
      await expect(firstCard).toContainText("暂无竞品证据");
    }

    // 站点文案不得把联想当搜索量/市场规模
    const bodyText = await page.locator("body").innerText();
    expect(bodyText).toContain("搜索意图");
    expect(bodyText).not.toContain("搜索量排名");

    await firstCard.locator('[data-testid="demand-probe-search-link"]').click();
    await expect(page).toHaveURL(/\/search\?q=/);
    await expect(page.locator('[data-testid="search-degraded"]')).toHaveCount(0);
    await expect(
      page
        .locator(
          '[data-testid="search-conclusion-text"], [data-testid="search-conclusion-fallback"], [data-testid="search-track-judgment-text"], [data-testid="search-explore-empty"]',
        )
        .first(),
    ).toBeVisible();
  });

  test("GWT-5：直接访问 /demand 不空白，说明数据来源与更新日", async ({ page }) => {
    const response = await page.goto("/demand");
    expect(response?.status(), "/demand 应返回 200").toBe(200);
    await expect(page.locator('[data-testid="demand-probe-disclaimer"]').first()).toBeVisible();
    await expect(page.locator('[data-testid="demand-updated-at"]').first()).toBeVisible();
    await expect(page.locator("footer")).toContainText("公开搜索联想");
  });
});
