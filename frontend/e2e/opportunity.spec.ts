/**
 * 机会简报页 E2E（DR-052 GWT-1~5/8/9）。
 *
 * 场景：产品经理从需求卡点“生成机会简报”，首屏先看到判断与置信度；
 * 证据摘要 ≤60 字且可点回公开来源；375px 无横向溢出。
 */
import { expect, test, type APIRequestContext } from "@playwright/test";

import type { OpportunityBriefResponse } from "../lib/types";
import {
  API_BASE_URL,
  expectInFirstScreen,
  expectNoHorizontalOverflow,
  expectSafeExternalLink,
  expectSiteCopyWithoutForbiddenWords,
  expectSummariesWithinLimit,
  fetchFirstPublishedClusterId,
} from "./helpers";

async function fetchOpportunity(
  request: APIRequestContext,
  clusterId: number,
): Promise<OpportunityBriefResponse> {
  const resp = await request.get(`${API_BASE_URL}/api/opportunities/${clusterId}`, {
    headers: { Accept: "application/json" },
  });
  expect(resp.ok(), "机会简报接口应成功").toBeTruthy();
  return (await resp.json()) as OpportunityBriefResponse;
}

test.describe("机会简报（DR-052）", () => {
  test("GWT-1~5/8/9：首屏判断、证据、入口与 375px", async ({ page, request }) => {
    const clusterId = await fetchFirstPublishedClusterId(request);
    const brief = await fetchOpportunity(request, clusterId);

    const clusterResp = await page.goto(`/cluster/${clusterId}`);
    expect(clusterResp?.status(), "需求卡应返回 200").toBe(200);
    const entry = page.getByTestId("opportunity-brief-link");
    await expect(entry).toBeVisible();
    await entry.click();
    await page.waitForURL(`**/opportunity/${clusterId}`);

    await expect(page.getByTestId("opportunity-verdict")).toBeVisible();
    await expectInFirstScreen(page.getByTestId("opportunity-verdict"), "机会简报判断条");
    await expect(page.getByTestId("opportunity-verdict-label")).toHaveText(
      brief.verdict.label,
    );
    await expect(page.getByTestId("opportunity-confidence")).toContainText(
      brief.verdict.confidence_label,
    );
    await expect(page.getByTestId("opportunity-title")).toHaveText(brief.summary.title);
    await expect(page.getByTestId("opportunity-evidence-item")).toHaveCount(
      Math.min(brief.evidence.length, 5),
    );
    await expectSummariesWithinLimit(page);

    const firstEvidenceLink = page
      .getByTestId("opportunity-evidence-item")
      .first()
      .locator("a");
    await expectSafeExternalLink(firstEvidenceLink);
    if (!brief.audience.audience_tags.length && !brief.audience.scene_tags.length) {
      await expect(page.getByTestId("opportunity-audience-empty")).toHaveText(
        "运营尚未标注人群/场景",
      );
    }
    if (!brief.risks.counter_evidence) {
      await expect(page.getByTestId("opportunity-counter-evidence")).toHaveText(
        "暂无反证记录",
      );
    }
    await expect(page.getByTestId("opportunity-structured-tags")).toBeVisible();
    if (brief.structured_tags.items.length === 0) {
      await expect(page.getByTestId("opportunity-tags-empty")).toContainText(
        "暂无结构化标签",
      );
    } else {
      await expect(page.getByTestId("opportunity-tag-item").first()).toBeVisible();
    }
    await expectSiteCopyWithoutForbiddenWords(page);

    await page.setViewportSize({ width: 375, height: 812 });
    await page.reload();
    await expect(page.getByTestId("opportunity-verdict")).toBeVisible();
    await expectNoHorizontalOverflow(page);
  });
});
