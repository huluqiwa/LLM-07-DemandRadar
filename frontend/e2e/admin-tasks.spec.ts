/**
 * 后台任务监控与更新日志 E2E（DR-045 关键链路）。
 *
 * 依赖 E2E_ADMIN_EMAIL / E2E_ADMIN_PASSWORD，未提供时跳过。
 * 用例会生成当日更新日志并断言首页页脚与后台日志读同一行数字；跑完需清理
 * daily_update_log 测试行与审计文件（见 e2e/README.md）。
 */
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { API_BASE_URL } from "./helpers";

const PASSWORD = "E2e-Password-9";

type UpdateLogItem = {
  id: number;
  log_date: string;
  data_cutoff: string | null;
  source_added: Record<string, number>;
  new_clusters: number;
  published_clusters: number;
  generated_at: string;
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

async function adminUiLogin(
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

test.describe("后台任务监控与更新日志（DR-045）", () => {
  const adminEmail = process.env.E2E_ADMIN_EMAIL;
  const adminPassword = process.env.E2E_ADMIN_PASSWORD;

  test("任务监控展示、补跑受理与更新日志页脚同源", async ({ page, request }) => {
    test.skip(!adminEmail || !adminPassword, "未提供 E2E 管理员凭据，跳过任务监控用例");
    await adminApiLogin(request, adminEmail ?? "", adminPassword ?? "");
    await adminUiLogin(page, adminEmail ?? "", adminPassword ?? "", "/admin/tasks");
    await expect(page.locator('[data-testid="admin-tasks-page"]')).toBeVisible();
    const rows = page.locator('[data-testid="admin-task-row"]');
    expect(await rows.count(), "应展示配置的受监控任务项").toBeGreaterThanOrEqual(8);
    await expect(page.locator('[data-testid="admin-tasks-page"]')).toContainText(
      "App Store 评论采集",
    );
    await expect(page.locator('[data-testid="admin-recent-run-row"]').first()).toBeVisible();

    // 手动补跑：拦截浏览器 POST，避免 E2E 触发真实外网 RSS 采集
    await page.route("**/api/admin/tasks/appstore_review/rerun", async (route) => {
      if (route.request().method() !== "POST") {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({
          task_run_id: 999999,
          source: "appstore_review",
          date: "2026-12-20",
          status: "running",
        }),
      });
    });
    await page.locator('[data-testid="admin-rerun-date"]').fill("2026-12-20");
    await page.locator('[data-testid="admin-rerun-submit"]').click();
    await expect(page.locator('[data-testid="admin-tasks-message"]')).toContainText(
      "补跑任务已启动 #999999",
    );
    await page.unroute("**/api/admin/tasks/appstore_review/rerun");

    // 生成更新日志并读取公开接口同一行
    await page.locator('[data-testid="admin-log-generate"]').click();
    await expect(page.locator('[data-testid="admin-tasks-message"]')).toContainText(
      "已生成",
    );
    await expect(page.locator('[data-testid="admin-log-row"]').first()).toBeVisible();
    const latestResp = await request.get(`${API_BASE_URL}/api/update-log/latest`);
    expect(latestResp.status(), "读取公开最新更新日志").toBe(200);
    const latestBody = (await latestResp.json()) as { item: UpdateLogItem | null };
    expect(latestBody.item).not.toBeNull();
    const item = latestBody.item as UpdateLogItem;
    const sourceCount = item.source_added.appstore_review ?? 0;
    const suggestCount = item.source_added.suggest_baidu ?? 0;
    const sourceText = `App Store 评论 ${sourceCount} 条、百度联想词 ${suggestCount} 条`;
    const adminRow = page.locator('[data-testid="admin-log-row"]').first();
    await expect(adminRow).toContainText(item.log_date);
    await expect(adminRow.locator('[data-testid="admin-log-source-added"]')).toHaveText(
      sourceText,
    );
    await expect(adminRow.locator('[data-testid="admin-log-new-clusters"]')).toHaveText(
      String(item.new_clusters),
    );
    await expect(
      adminRow.locator('[data-testid="admin-log-published-clusters"]'),
    ).toHaveText(String(item.published_clusters));

    // 首页页脚显示同一条更新日志（等公共缓存失效消息被前端 worker 消费）
    await page.waitForTimeout(300);
    await page.goto("/");
    const footerLog = page.locator('[data-testid="footer-update-log"]');
    await expect(footerLog).toBeVisible();
    await expect(footerLog).toContainText(`更新日志 ${item.log_date}`);
    await expect(footerLog).toContainText(sourceText);
    await expect(footerLog.locator('[data-testid="footer-new-clusters"]')).toHaveText(
      String(item.new_clusters),
    );
    await expect(
      footerLog.locator('[data-testid="footer-published-clusters"]'),
    ).toHaveText(String(item.published_clusters));
  });

  test("普通用户访问 /admin/tasks 显示无权限", async ({ page, request }) => {
    const email = `e2e-tasks-${Date.now()}-${Math.random().toString(16).slice(2, 8)}@example.com`;
    const resp = await request.post("/api/auth/register", {
      headers: { "Content-Type": "application/json" },
      data: { email, password: PASSWORD },
    });
    expect(resp.status(), "注册普通测试用户").toBe(201);
    await adminUiLogin(page, email, PASSWORD, "/admin/tasks");
    await expect(page.locator('[data-testid="admin-forbidden"]')).toBeVisible();
    const deleted = await request.delete("/api/auth/account", {
      headers: { "Content-Type": "application/json" },
      data: { password: PASSWORD },
    });
    expect(deleted.status(), "清理普通测试账号").toBe(204);
  });
});
