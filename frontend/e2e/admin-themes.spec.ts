/**
 * 后台词表配置 E2E（DR-044 关键链路）。
 *
 * 依赖 E2E_ADMIN_EMAIL / E2E_ADMIN_PASSWORD，未提供时跳过。
 * 用例修改第一条主题关键词与第一条意图词权重：先试跑对比，再保存并校验 API，
 * 最后在 finally 里恢复原值（试跑不写库；审计日志由本地清理）。
 */
import {
  expect,
  test,
  type APIRequestContext,
  type Page,
} from "@playwright/test";

const PASSWORD = "E2e-Password-9";

type ThemeItem = {
  id: number;
  code: string;
  name: string;
  parent_id: number | null;
  keywords: string[];
  regex_patterns: string[];
  priority: number;
  is_active: boolean;
};

type IntentTermItem = {
  id: number;
  term: string;
  term_type: "evaluative" | "category";
  category_id: number | null;
  weight: number;
  is_active: boolean;
};

async function adminApiLogin(
  request: APIRequestContext,
  email: string,
  password: string,
): Promise<void> {
  const resp = await request.post("/api/auth/login", {
    headers: { "Content-Type": "application/json" },
    data: { email, password },
  });
  expect(resp.status(), "管理员 API 登录").toBe(200);
}

async function adminLogin(
  page: Page,
  email: string,
  password: string,
  next: string,
): Promise<void> {
  await page.goto(`/login?next=${encodeURIComponent(next)}`);
  await page.locator('[data-testid="login-email"]').fill(email);
  await page.locator('[data-testid="login-password"]').fill(password);
  await page.locator('[data-testid="login-submit"]').click();
  await page.waitForURL((url) => url.pathname === next);
}

async function getThemes(request: APIRequestContext): Promise<ThemeItem[]> {
  const resp = await request.get("/api/admin/themes");
  expect(resp.status(), "读取主题词表").toBe(200);
  const body = (await resp.json()) as { items: ThemeItem[] };
  return body.items;
}

async function getIntentTerms(
  request: APIRequestContext,
): Promise<IntentTermItem[]> {
  const resp = await request.get("/api/admin/intent-terms");
  expect(resp.status(), "读取意图词表").toBe(200);
  const body = (await resp.json()) as { items: IntentTermItem[] };
  return body.items;
}

async function restoreTheme(
  request: APIRequestContext,
  theme: ThemeItem,
): Promise<void> {
  const resp = await request.patch(`/api/admin/themes/${theme.id}`, {
    headers: { "Content-Type": "application/json" },
    data: {
      name: theme.name,
      parent_id: theme.parent_id,
      keywords: theme.keywords,
      regex_patterns: theme.regex_patterns,
      priority: theme.priority,
      is_active: theme.is_active,
    },
  });
  expect(resp.status(), `恢复主题 #${theme.id}`).toBe(200);
}

async function restoreIntentTerm(
  request: APIRequestContext,
  item: IntentTermItem,
): Promise<void> {
  const resp = await request.patch(`/api/admin/intent-terms/${item.id}`, {
    headers: { "Content-Type": "application/json" },
    data: {
      term: item.term,
      category_id: item.category_id,
      weight: item.weight,
      is_active: item.is_active,
    },
  });
  expect(resp.status(), `恢复意图词 #${item.id}`).toBe(200);
}

test.describe("后台词表配置（DR-044）", () => {
  const adminEmail = process.env.E2E_ADMIN_EMAIL;
  const adminPassword = process.env.E2E_ADMIN_PASSWORD;

  test("主题编辑→试跑→保存→导出→恢复", async ({ page, request }) => {
    test.skip(
      !adminEmail || !adminPassword,
      "未提供 E2E 管理员凭据，跳过词表配置用例",
    );
    await adminApiLogin(request, adminEmail ?? "", adminPassword ?? "");
    const themes = await getThemes(request);
    expect(themes.length, "dev 库应至少有一个主题").toBeGreaterThan(0);
    const original = themes[0];
    if (!original) {
      return;
    }
    const addedKeyword = `e2e试跑词${Date.now().toString().slice(-6)}`;

    try {
      await adminLogin(
        page,
        adminEmail ?? "",
        adminPassword ?? "",
        "/admin/themes",
      );
      await expect(
        page.locator('[data-testid="admin-themes-page"]'),
      ).toBeVisible();
      await expect(
        page.locator('[data-testid="vocab-theme-list"]'),
      ).toBeVisible();

      // 列表第一行默认选中
      const keywordsInput = page.locator(
        '[data-testid="vocab-theme-keywords-input"]',
      );
      await expect(keywordsInput).toHaveValue(original.keywords.join("\n"));
      await keywordsInput.fill([...original.keywords, addedKeyword].join("\n"));

      // 试跑只读：展示对比结果，不落库
      await page.locator('[data-testid="vocab-theme-dryrun"]').click();
      await expect(
        page.locator('[data-testid="vocab-theme-dryrun-result"]'),
      ).toBeVisible();
      await expect(
        page.locator('[data-testid="vocab-theme-dryrun-result"]'),
      ).toContainText("未保存任何改动");
      await expect(
        page.locator('[data-testid="vocab-theme-dryrun-result"]'),
      ).toContainText("抽样 1000 条");
      await expect(
        page.locator('[data-testid="vocab-theme-dryrun-result"]'),
      ).toContainText("改前命中");
      await expect(
        page.locator('[data-testid="vocab-theme-dryrun-by-theme"]'),
      ).toBeVisible();
      await expect(page.locator('[data-testid="vocab-message"]')).toContainText(
        "未写入数据库",
      );
      const beforeSave = await getThemes(request);
      expect(
        beforeSave.find((item) => item.id === original.id)?.keywords,
      ).toEqual(original.keywords);

      // 保存后立即出现在列表与 API
      await page.locator('[data-testid="vocab-theme-save"]').click();
      await expect(page.locator('[data-testid="vocab-message"]')).toContainText(
        "已保存主题",
      );
      const afterSave = await getThemes(request);
      expect(
        afterSave.find((item) => item.id === original.id)?.keywords,
      ).toContain(addedKeyword);

      // 导出当前主题词表 JSON
      const themeDownloadPromise = page.waitForEvent("download");
      await page.locator('[data-testid="vocab-theme-export"]').click();
      const themeDownload = await themeDownloadPromise;
      expect(themeDownload.suggestedFilename()).toBe("themes-export.json");
    } finally {
      await restoreTheme(request, original);
    }
    const restored = await getThemes(request);
    expect(restored.find((item) => item.id === original.id)?.keywords).toEqual(
      original.keywords,
    );
  });

  test("意图词编辑→试跑→保存→导出→恢复", async ({ page, request }) => {
    test.skip(
      !adminEmail || !adminPassword,
      "未提供 E2E 管理员凭据，跳过词表配置用例",
    );
    await adminApiLogin(request, adminEmail ?? "", adminPassword ?? "");
    const terms = await getIntentTerms(request);
    expect(terms.length, "dev 库应至少有一个意图词").toBeGreaterThan(0);
    const original = terms[0];
    if (!original) {
      return;
    }
    const nextWeight = Math.abs(original.weight - 0.55) < 0.01 ? 0.77 : 0.55;

    try {
      await adminLogin(
        page,
        adminEmail ?? "",
        adminPassword ?? "",
        "/admin/themes",
      );
      await page.locator('[data-testid="vocab-tab-intent"]').click();
      await expect(
        page.locator('[data-testid="vocab-intent-list"]'),
      ).toBeVisible();

      // 新增意图词草稿试跑（不保存）
      await page.locator('[data-testid="vocab-intent-new"]').click();
      await page
        .locator('[data-testid="vocab-intent-term-input"]')
        .fill("e2e试跑新词");
      await page.locator('[data-testid="vocab-intent-dryrun"]').click();
      await expect(
        page.locator('[data-testid="vocab-intent-dryrun-result"]'),
      ).toBeVisible();
      const newTermDryrun = await getIntentTerms(request);
      expect(newTermDryrun.some((item) => item.term === "e2e试跑新词")).toBe(
        false,
      );
      await page.locator('[data-testid="vocab-intent-row"]').first().click();

      const weightInput = page.locator(
        '[data-testid="vocab-intent-weight-input"]',
      );
      await expect(weightInput).toHaveValue(String(original.weight));
      await weightInput.fill(String(nextWeight));

      await page.locator('[data-testid="vocab-intent-dryrun"]').click();
      await expect(
        page.locator('[data-testid="vocab-intent-dryrun-result"]'),
      ).toBeVisible();
      await expect(
        page.locator('[data-testid="vocab-intent-dryrun-result"]'),
      ).toContainText("未保存任何改动");
      const beforeSave = await getIntentTerms(request);
      expect(beforeSave.find((item) => item.id === original.id)?.weight).toBe(
        original.weight,
      );

      await page.locator('[data-testid="vocab-intent-save"]').click();
      await expect(page.locator('[data-testid="vocab-message"]')).toContainText(
        "已保存意图词",
      );
      await expect(page.locator('[data-testid="vocab-message"]')).toContainText(
        "参考缓存已刷新",
      );
      const afterSave = await getIntentTerms(request);
      expect(afterSave.find((item) => item.id === original.id)?.weight).toBe(
        nextWeight,
      );

      const intentDownloadPromise = page.waitForEvent("download");
      await page.locator('[data-testid="vocab-intent-export"]').click();
      const intentDownload = await intentDownloadPromise;
      expect(intentDownload.suggestedFilename()).toBe(
        "intent-terms-export.json",
      );
    } finally {
      await restoreIntentTerm(request, original);
    }
    const restored = await getIntentTerms(request);
    expect(restored.find((item) => item.id === original.id)?.weight).toBe(
      original.weight,
    );
  });

  test("普通用户访问 /admin/themes 显示无权限", async ({ page, request }) => {
    const email = `e2e-vocab-${Date.now()}-${Math.random().toString(16).slice(2, 8)}@example.com`;
    const resp = await request.post("/api/auth/register", {
      headers: { "Content-Type": "application/json" },
      data: { email, password: PASSWORD },
    });
    expect(resp.status(), "注册普通测试用户").toBe(201);
    await page.goto("/login?next=/admin/themes");
    await page.locator('[data-testid="login-email"]').fill(email);
    await page.locator('[data-testid="login-password"]').fill(PASSWORD);
    await page.locator('[data-testid="login-submit"]').click();
    await page.waitForURL((url) => url.pathname === "/admin/themes");
    await expect(page.locator('[data-testid="admin-forbidden"]')).toBeVisible();
    await expect(page.locator('[data-testid="admin-forbidden"]')).toContainText(
      "无权限访问运营后台",
    );
    // 清理测试账号（账号删除接口需当前密码确认）
    const deleted = await request.delete("/api/auth/account", {
      headers: { "Content-Type": "application/json" },
      data: { password: PASSWORD },
    });
    expect(deleted.status(), "清理普通测试账号").toBe(204);
  });
});
