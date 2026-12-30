/**
 * 搜索三分支 E2E（DR-034 GWT-1~5）。
 *
 * 场景：产品经理在首页搜索框依次输入「记账 广告」「记账」「喵喵记账」「asdfgh」，
 * 分别得到验证假设结论、品类概览、竞品档案页与低分兜底；页面上的数字与文案
 * 必须与公开 API 一致（数字只来自 SQL），任何分支都不出现“无法理解”或空白页。
 *
 * 纠错提交是真实写操作（写 feedback 候选池）：用例把幂等键固定加 `e2e-` 前缀，
 * 便于测试后按前缀清理。
 */
import { expect, test, type Page } from "@playwright/test";

import {
  GWT_QUERIES,
  SITE_BASE_URL,
  expectInFirstScreen,
  expectNoHorizontalOverflow,
  expectSafeExternalLink,
  expectSiteCopyWithoutForbiddenWords,
  expectSummariesWithinLimit,
  fetchProfile,
  fetchSearch,
} from "./helpers";

const SEARCH_INPUT = 'form[role="search"] input[name="q"]';

/** 从页头的全局搜索框提交查询（原生 GET 表单）。 */
async function submitSearch(page: Page, query: string): Promise<void> {
  const input = page.locator(SEARCH_INPUT).first();
  await input.fill(query);
  await input.press("Enter");
  await page.waitForLoadState("domcontentloaded");
}

/** 证据卡上星级的展示文案。 */
function ratingText(rating: number | null): string {
  return rating === null ? "星级未知" : `${rating} 星`;
}

test.describe("搜索三分支（DR-034）", () => {
  test.beforeEach(async ({ page }) => {
    await page.goto("/");
  });

  test("GWT-2：搜索「记账 广告」首屏给出结论、3 条最硬证据与竞品格局", async ({
    page,
    request,
  }) => {
    const api = await fetchSearch(request, GWT_QUERIES.verify);
    expect(api.intent, "该查询应识别为验证假设").toBe("verify_hypothesis");
    if (api.intent !== "verify_hypothesis") {
      return;
    }

    await submitSearch(page, GWT_QUERIES.verify);
    await expect(page).toHaveURL(/\/search\?q=/);

    // 结论：首屏出现，且文案与 API 完全一致
    const conclusionText = page.locator('[data-testid="search-conclusion-text"]');
    await expect(conclusionText).toHaveText(api.conclusion.text);
    expect(api.conclusion.fallback, "种子数据下该查询应有结论").toBe(false);
    await expectInFirstScreen(conclusionText, "一句话结论");

    // 结果页搜索框回填当前查询
    await expect(page.locator(SEARCH_INPUT).first()).toHaveValue(GWT_QUERIES.verify);

    // 3 条最硬证据：星级、日期、产品名、可点回来源
    expect(api.evidence.length, "API 应返回 3 条最硬证据").toBe(3);
    const items = page.locator('[data-testid="search-evidence-item"]');
    await expect(items).toHaveCount(3);
    for (let index = 0; index < 3; index += 1) {
      const expected = api.evidence[index];
      const link = items.nth(index).locator('[data-testid="search-evidence-link"]');
      await expectSafeExternalLink(link);
      await expect(link).toHaveAttribute("href", expected.source_url);
      const text = await link.innerText();
      expect(text, "证据应显示产品名").toContain(expected.product_name);
      expect(text, "证据应显示星级").toContain(ratingText(expected.rating));
      expect(text, "证据应显示评论日期").toContain(expected.review_date);
    }

    // 竞品格局一句话
    await expect(page.locator('[data-testid="search-landscape-text"]')).toHaveText(
      api.landscape?.text ?? "",
    );

    // 相关需求簇数量与 API 一致，且可点进需求卡
    const clusterCards = page.locator(
      '[data-testid="search-clusters"] [data-testid="cluster-card"]',
    );
    expect(api.clusters.length, "应返回相关需求簇").toBeGreaterThan(0);
    await expect(clusterCards).toHaveCount(api.clusters.length);

    await expectSiteCopyWithoutForbiddenWords(page);
    await expectSummariesWithinLimit(page);
    await expectNoHorizontalOverflow(page);

    // 搜索结果 → 需求卡页（链接在外层 <a data-testid="cluster-card-link"> 上）
    const firstClusterLink = page
      .locator('[data-testid="search-clusters"] [data-testid="cluster-card-link"]')
      .first();
    const href = await firstClusterLink.getAttribute("href");
    expect(href, "需求卡链接应为站内 /cluster/{id}").toMatch(/^\/cluster\/[1-9]\d*$/);
    await firstClusterLink.click();
    await expect(page).toHaveURL(new RegExp(`${href}$`));
    await expect(page.locator('[data-testid="cluster-top-blocks"]')).toBeVisible();
  });

  test("GWT-3：搜索「记账」返回品类概览：赛道判断与 Top 3 需求簇", async ({ page, request }) => {
    const api = await fetchSearch(request, GWT_QUERIES.explore);
    expect(api.intent, "两字品类词应识别为宽泛探索").toBe("explore");
    if (api.intent !== "explore") {
      return;
    }

    await submitSearch(page, GWT_QUERIES.explore);
    await expect(page.locator('[data-testid="search-explore"]')).toBeVisible();

    expect(api.category, "应识别出品类").not.toBeNull();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(api.category?.name ?? "");

    const trackJudgment = page.locator('[data-testid="search-track-judgment-text"]');
    await expectInFirstScreen(trackJudgment, "赛道判断一句话");
    await expect(trackJudgment).toHaveText(api.track_judgment.text);
    expect(api.track_judgment.fallback, "种子数据下该品类应有赛道判断").toBe(false);

    expect(api.clusters.length, "宽泛探索应返回 Top 3").toBe(3);
    await expect(
      page.locator('[data-testid="search-clusters"] [data-testid="cluster-card"]'),
    ).toHaveCount(3);

    await expectSiteCopyWithoutForbiddenWords(page);
    await expectNoHorizontalOverflow(page);
  });

  test("GWT-1：搜索「喵喵记账」跳转竞品档案页，顶部提示最近 7 天新增主题变化", async ({
    page,
    request,
  }) => {
    const api = await fetchSearch(request, GWT_QUERIES.product);
    expect(api.intent, "产品名应识别为查竞品").toBe("product");
    if (api.intent !== "product") {
      return;
    }
    const profile = await fetchProfile(request, api.product.id);

    await submitSearch(page, GWT_QUERIES.product);
    await expect(page).toHaveURL(new URL(api.redirect_url, SITE_BASE_URL).toString());
    await expect(page.locator('[data-testid="profile-header"]')).toBeVisible();

    // 横幅位于档案头部之前，文案来自档案接口的 recent_theme_changes_7d
    const banner = page.locator('[data-testid="search-theme-change-banner"]');
    await expect(banner).toBeVisible();
    await expect(banner).toContainText("该产品最近 7 天新增主题变化");
    await expect(page.locator('[data-testid="search-theme-change-banner-text"]')).toHaveText(
      profile.recent_theme_changes_7d?.text ?? "",
    );
    // 评论覆盖区间没包住两个对比窗口时，横幅标题旁给出“样本区间不足”；区间完整时不出现
    const coverageBadge = page.locator('[data-testid="theme-change-coverage-badge"]');
    if (profile.recent_theme_changes_7d?.coverage_short) {
      await expect(coverageBadge).toHaveText("样本区间不足");
    } else {
      await expect(coverageBadge).toHaveCount(0);
    }
    // 评论数据止于最近窗口之前时，横幅不得写成“没有变化”
    if (profile.recent_theme_changes_7d?.coverage_stale) {
      await expect(page.locator('[data-testid="search-theme-change-banner-text"]')).not.toContainText(
        "暂无新增",
      );
    }
    const bannerBox = await banner.boundingBox();
    const headerBox = await page.locator('[data-testid="profile-header"]').boundingBox();
    expect(bannerBox, "横幅应有布局盒").not.toBeNull();
    expect(headerBox, "档案头部应有布局盒").not.toBeNull();
    expect(bannerBox?.y ?? 0, "横幅应在档案头部之前").toBeLessThan(headerBox?.y ?? 0);

    // 直接访问档案页不显示横幅
    await page.goto(`/product/${api.product.id}`);
    await expect(page.locator('[data-testid="profile-header"]')).toBeVisible();
    await expect(banner).toHaveCount(0);
  });

  test("GWT-4/GWT-5：低分查询给出最接近 3 个簇、关注按钮与纠错入口，不出现“无法理解”", async ({
    page,
    request,
  }) => {
    const api = await fetchSearch(request, GWT_QUERIES.fallback);
    expect(api.intent, "低分查询默认走验证假设").toBe("verify_hypothesis");
    expect(api.intent_source, "低分查询应标记为兜底").toBe("fallback");
    if (api.intent !== "verify_hypothesis") {
      return;
    }

    // 让纠错表单的幂等键带 e2e- 前缀，测试后可按前缀清理
    await page.addInitScript(() => {
      const original = crypto.randomUUID.bind(crypto);
      Object.defineProperty(crypto, "randomUUID", {
        value: () => `e2e-${original()}`,
        configurable: true,
      });
    });
    await page.goto("/");
    await submitSearch(page, GWT_QUERIES.fallback);

    const fallbackText = page.locator('[data-testid="search-conclusion-fallback"]');
    await expectInFirstScreen(fallbackText, "兜底结论");
    await expect(fallbackText).toHaveText(api.conclusion.text);
    expect(api.conclusion.fallback).toBe(true);

    // 最接近的 3 个簇
    expect(api.closest_clusters.length, "兜底应返回最接近的 3 个簇").toBe(3);
    await expect(
      page.locator('[data-testid="closest-clusters"] [data-testid="cluster-card"]'),
    ).toHaveCount(3);

    // “我要关注这类问题”：登录上线前只提示，不写库
    await page.locator('[data-testid="watch-cta"]').click();
    await expect(page.locator('[data-testid="watch-cta-notice"]')).toHaveText(
      "关注功能将在登录上线后开放",
    );

    // “这其实是某产品”纠错：真实提交一次（写 feedback 候选池）
    const select = page.locator('[data-testid="search-correction-select"]');
    await expect(select.locator("option")).toHaveCount(api.product_options.length);
    const chosen = api.product_options[api.product_options.length - 1];
    await select.selectOption({ value: String(chosen.id) });
    await page.locator('[data-testid="search-correction-submit"]').click();
    await expect(page.locator('[data-testid="search-correction-success"]')).toHaveText(
      "已记录，运营会核实",
    );

    await expectSiteCopyWithoutForbiddenWords(page);
    await expectNoHorizontalOverflow(page);
  });

  test("长句无主题的验证假设兜底同样给最接近簇、关注按钮与纠错入口", async ({
    page,
    request,
  }) => {
    const query = "我很想知道大家平时都是怎么用这个工具的";
    const api = await fetchSearch(request, query);
    expect(api.intent, "长句命中长度信号，应为验证假设").toBe("verify_hypothesis");
    if (api.intent !== "verify_hypothesis") {
      return;
    }
    expect(api.intent_source, "不是低分兜底，应标记 scored").toBe("scored");
    expect(api.conclusion.fallback, "无目标主题/证据时结论降级").toBe(true);
    expect(api.closest_clusters.length, "仍返回最接近的 3 个簇").toBe(3);
    expect(api.watch_cta_enabled, "所有无证据兜底都提供关注按钮").toBe(true);
    expect(api.correction_enabled, "所有无证据兜底都提供纠错入口").toBe(true);
    expect(api.product_options.length).toBeGreaterThan(0);

    await submitSearch(page, query);
    const fallbackText = page.locator('[data-testid="search-conclusion-fallback"]');
    await expectInFirstScreen(fallbackText, "兜底结论");
    await expect(fallbackText).toHaveText(api.conclusion.text);
    await expect(
      page.locator('[data-testid="closest-clusters"] [data-testid="cluster-card"]'),
    ).toHaveCount(3);
    await expect(page.locator('[data-testid="watch-cta"]')).toBeVisible();
    await expect(page.locator('[data-testid="search-correction"]')).toBeVisible();
    await expectSiteCopyWithoutForbiddenWords(page);
    await expectNoHorizontalOverflow(page);
  });

  test("空查询、超长查询与特殊字符：给出提示与搜索框，按纯文本渲染", async ({ page }) => {
    await page.goto("/search");
    await expect(page.locator('[data-testid="search-empty"]')).toBeVisible();
    await expect(page.locator(SEARCH_INPUT).first()).toBeVisible();

    await page.goto(`/search?q=${encodeURIComponent("测".repeat(101))}`);
    await expect(page.locator('[data-testid="search-too-long"]')).toBeVisible();

    // 恰好 100 个字符仍可搜索
    await page.goto(`/search?q=${encodeURIComponent("测".repeat(100))}`);
    await expect(page.locator('[data-testid="search-too-long"]')).toHaveCount(0);
    await expect(page.locator('[data-testid="search-conclusion"]')).toBeVisible();

    // 类 HTML 的查询按纯文本回显，不产生脚本或图片节点
    const payload = "<script>alert(1)</script><img src=x onerror=alert(2)>";
    await page.goto(`/search?q=${encodeURIComponent(payload)}`);
    const conclusion = page.locator('[data-testid="search-conclusion"]');
    await expect(conclusion).toBeVisible();
    await expect(conclusion).toContainText(payload);
    await expect(page.locator("script", { hasText: "alert(1)" })).toHaveCount(0);
    await expect(page.locator("img[src='x']")).toHaveCount(0);
  });
});
