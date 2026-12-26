/**
 * 需求卡页 E2E（DR-033 GWT-1~4）。
 *
 * 场景：产品经理从榜单点进一张需求卡，首屏看到定义、缺口分、趋势、信号强度四块；
 * 往下是按产品分组的证据链，可按星级过滤并翻页；反证为空时区块仍在；
 * 草稿簇或非法编号一律 404，不泄露任何内容。
 */
import { expect, test, type APIRequestContext } from "@playwright/test";

import type { ClusterEvidenceResponse } from "../lib/types";
import {
  API_BASE_URL,
  expectInFirstScreen,
  expectNoHorizontalOverflow,
  expectSafeExternalLink,
  expectSiteCopyWithoutForbiddenWords,
  expectSummariesWithinLimit,
  fetchClusterDetail,
  fetchFirstPublishedClusterId,
} from "./helpers";

/** dev 库里约定的草稿簇样本。草稿不能被公开接口枚举，只能约定一个；若它已发布则跳过该断言。 */
const KNOWN_DRAFT_CLUSTER_ID = 2;

/** 取需求卡证据链（与页面同一数据源），可选星级筛选。 */
async function fetchClusterEvidence(
  request: APIRequestContext,
  clusterId: number,
  rating?: number,
): Promise<ClusterEvidenceResponse> {
  const query = rating === undefined ? "" : `?rating=${rating}`;
  const resp = await request.get(
    `${API_BASE_URL}/api/clusters/${clusterId}/evidence${query}`,
    { headers: { Accept: "application/json" } },
  );
  expect(resp.ok(), "证据链接口应成功").toBeTruthy();
  return (await resp.json()) as ClusterEvidenceResponse;
}

test.describe("需求卡页（DR-033）", () => {
  test("GWT-1~3：顶部四块首屏可见、证据链按产品分组可按星级过滤、反证区块不隐藏", async ({
    page,
    request,
  }) => {
    const clusterId = await fetchFirstPublishedClusterId(request);
    const detail = await fetchClusterDetail(request, clusterId);
    const response = await page.goto(`/cluster/${clusterId}`);
    expect(response?.status(), "已发布簇应返回 200").toBe(200);

    // GWT-1：顶部四块首屏可见，取值与接口一致
    for (const block of ["definition-block", "gap-block", "trend-block", "signal-block"]) {
      await expectInFirstScreen(page.locator(`[data-testid="${block}"]`), `顶部四块之 ${block}`);
    }
    await expect(page.locator('[data-testid="cluster-title"]')).toHaveText(detail.cluster.title);
    await expect(page.locator('[data-testid="gap-value"]')).toHaveText(
      detail.cluster.gap_score === null ? "—" : detail.cluster.gap_score.toFixed(2),
    );
    expect(["A", "B", "C"], "已发布簇应有信号强度档位").toContain(detail.cluster.signal_level);
    await expect(page.locator('[data-testid="signal-value"]')).toHaveText(
      detail.cluster.signal_level ?? "—",
    );
    if (detail.cluster.one_liner) {
      await expect(page.locator('[data-testid="cluster-one-liner"]')).toHaveText(
        detail.cluster.one_liner,
      );
    } else {
      await expect(page.locator('[data-testid="one-liner-missing"]')).toHaveText(
        "一句话定义待补充",
      );
    }

    // GWT-3：反证为空时区块仍在，显示“暂无反证记录”
    if (detail.counter_evidence) {
      await expect(page.locator('[data-testid="counter-evidence-text"]')).toHaveText(
        detail.counter_evidence,
      );
    } else {
      await expect(page.locator('[data-testid="counter-evidence"]')).toBeVisible();
      await expect(page.locator('[data-testid="counter-evidence-empty"]')).toHaveText(
        "暂无反证记录",
      );
    }

    // GWT-2：证据链按产品分组，每条至少有星级与日期，外链可点回来源
    const evidence = await fetchClusterEvidence(request, clusterId);
    expect(evidence.groups.length, "已发布簇应有证据").toBeGreaterThan(0);
    const groups = page.locator('[data-testid="evidence-group"]');
    await expect(groups).toHaveCount(evidence.groups.length);
    for (let groupIndex = 0; groupIndex < evidence.groups.length; groupIndex += 1) {
      const expectedGroup = evidence.groups[groupIndex];
      const group = groups.nth(groupIndex);
      await expect(group).toContainText(expectedGroup.product_name);
      await expect(group).toContainText(`共 ${expectedGroup.total_count} 条`);
      const items = group.locator('[data-testid="evidence-item"]');
      await expect(items).toHaveCount(expectedGroup.items.length);
      for (let itemIndex = 0; itemIndex < expectedGroup.items.length; itemIndex += 1) {
        const expectedItem = expectedGroup.items[itemIndex];
        const item = items.nth(itemIndex);
        await expect(item.locator('[data-testid="evidence-date"]')).toHaveText(
          expectedItem.review_date,
        );
        await expect(item.locator('[data-testid="evidence-rating"]')).toHaveText(
          expectedItem.rating === null ? "星级未知" : `${expectedItem.rating} 星`,
        );
        const link = item.locator('[data-testid="evidence-source-link"]');
        await expectSafeExternalLink(link);
        await expect(link).toHaveAttribute("href", expectedItem.source_url);
      }
    }
    await expectSummariesWithinLimit(page);

    // GWT-2：按星级过滤——优先选一个有证据的星级；翻页应保留筛选
    const ratingWithEvidence = [1, 2, 3, 4, 5].find(
      (rating) => (evidence.rating_counts[String(rating)] ?? 0) > 0,
    );
    if (ratingWithEvidence === undefined) {
      await page.locator('[data-testid="rating-filter-1"]').click();
      await expect(page).toHaveURL(/[?&]rating=1(&|$)/);
      await expect(page.locator('[data-testid="evidence-empty"]')).toBeVisible();
    } else {
      await page.locator(`[data-testid="rating-filter-${ratingWithEvidence}"]`).click();
      await expect(page).toHaveURL(new RegExp(`[?&]rating=${ratingWithEvidence}(&|$)`));
      const filtered = await fetchClusterEvidence(request, clusterId, ratingWithEvidence);
      expect(filtered.total, "对账用的筛选结果应非空").toBeGreaterThan(0);
      const ratings = page.locator('[data-testid="evidence-rating"]');
      const ratingCount = await ratings.count();
      expect(ratingCount, "筛选后应显示该星级证据").toBeGreaterThan(0);
      for (let index = 0; index < ratingCount; index += 1) {
        await expect(ratings.nth(index)).toHaveText(`${ratingWithEvidence} 星`);
      }
      if (filtered.total_pages > 1) {
        await page
          .locator('[data-testid="evidence-pagination"]')
          .getByRole("link", { name: "下一页" })
          .click();
        await expect(page).toHaveURL(new RegExp(`[?&]rating=${ratingWithEvidence}&page=2$`));
      }
    }

    await expectSiteCopyWithoutForbiddenWords(page);
    await expectNoHorizontalOverflow(page);
  });

  test("GWT-4：草稿簇与非法编号返回 404，不泄露内容", async ({ page, request }) => {
    for (const id of ["999999999", "abc", "0"]) {
      const response = await page.goto(`/cluster/${id}`);
      expect(response?.status(), `/cluster/${id} 应返回 404`).toBe(404);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText("未找到这张需求卡");
      await expect(page.locator('[data-testid="cluster-top-blocks"]')).toHaveCount(0);
    }

    // 草稿簇：公开接口拿不到，页面也必须是 404
    const probe = await request.get(`${API_BASE_URL}/api/clusters/${KNOWN_DRAFT_CLUSTER_ID}`);
    test.skip(probe.ok(), `簇 ${KNOWN_DRAFT_CLUSTER_ID} 已不是草稿，当前无草稿样本可测`);
    const response = await page.goto(`/cluster/${KNOWN_DRAFT_CLUSTER_ID}`);
    expect(response?.status(), "草稿簇应返回 404").toBe(404);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("未找到这张需求卡");
    await expect(page.locator('[data-testid="cluster-top-blocks"]')).toHaveCount(0);
  });
});
