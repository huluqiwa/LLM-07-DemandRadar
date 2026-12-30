/**
 * 收藏与反馈 E2E（DR-042 GWT-1~4 / TD-083 / TD-061）。
 *
 * 覆盖：游客点收藏被引导登录；登录后收藏/取消与 access 过期自动刷新；
 * 页脚提交反馈进候选池；管理员后台看到待处理反馈；/account 密码确认删除账号；
 * 搜索兜底“我要关注这类问题”登录后写反馈。
 * 创建的测试用户用 e2e-*@example.com 前缀，反馈内容用 e2e- 前缀；清理命令见 e2e/README.md。
 */
import { expect, test } from "@playwright/test";

import {
  expectNoHorizontalOverflow,
  fetchFirstPublishedClusterId,
} from "./helpers";

const PASSWORD = "E2e-Password-9";

function uniqueEmail(prefix: string): string {
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 8)}@example.com`;
}

async function registerViaUi(
  page: import("@playwright/test").Page,
  email: string,
): Promise<void> {
  await page.goto("/register");
  await page.locator('[data-testid="register-email"]').fill(email);
  await page.locator('[data-testid="register-password"]').fill(PASSWORD);
  await page.locator('[data-testid="register-confirm"]').fill(PASSWORD);
  await page.locator('[data-testid="register-submit"]').click();
  await page.waitForURL((url) => url.pathname === "/");
}

test.describe("收藏与反馈（DR-042）", () => {
  test("GWT-2：游客点击收藏返回 401 并被引导登录", async ({ page, request }) => {
    const clusterId = await fetchFirstPublishedClusterId(request);
    await page.goto(`/cluster/${clusterId}`);
    const button = page.locator('[data-testid="favorite-button"]');
    await expect(button).toBeVisible();
    await button.click();
    await page.waitForURL(/\/login\?next=/);
    expect(new URL(page.url()).searchParams.get("next")).toBe(`/cluster/${clusterId}`);
    await expect(page.locator('[data-testid="login-page"]')).toBeVisible();
  });

  test("登录后收藏/取消、access 过期自动刷新、页脚提交反馈", async ({
    page,
    request,
  }) => {
    const email = uniqueEmail("e2e-fav");
    const clusterId = await fetchFirstPublishedClusterId(request);
    await registerViaUi(page, email);

    await page.goto(`/cluster/${clusterId}`);
    const favorite = page.locator('[data-testid="favorite-button"]');
    await expect(favorite).toBeVisible();
    await favorite.click();
    await expect(favorite).toHaveText("★ 已收藏");
    await page.reload();
    await expect(page.locator('[data-testid="favorite-button"]')).toHaveText("★ 已收藏");

    // TD-083：把 access Cookie 改坏，刷新页面后客户端 authFetch 自动刷新并恢复登录态
    await page.context().addCookies([
      {
        name: "dr_access",
        value: "expired-token",
        domain: "127.0.0.1",
        path: "/",
        httpOnly: true,
        sameSite: "Lax",
      },
    ]);
    await page.reload();
    await expect(page.locator('[data-testid="auth-account-link"]')).toHaveText(email);
    await expect(page.locator('[data-testid="favorite-button"]')).toHaveText("★ 已收藏");

    await page.locator('[data-testid="favorite-button"]').click();
    await expect(page.locator('[data-testid="favorite-button"]')).toHaveText("☆ 收藏");

    // 页脚反馈入口（多行正文允许换行）
    await page.locator('[data-testid="feedback-open"]').click();
    await page
      .locator('[data-testid="feedback-content"]')
      .fill(`e2e-${email} 希望增加按月份筛选\n第二行补充说明`);
    await page.locator('[data-testid="feedback-submit"]').click();
    await expect(page.locator('[data-testid="feedback-success"]')).toContainText("已收到（编号 #");
    await expectNoHorizontalOverflow(page);

    // m1：access Cookie 被浏览器删除但 refresh 仍有效，/account SSR 同样自动续期
    await page.context().clearCookies({ name: "dr_access" });
    await page.goto("/account");
    await expect(page.locator('[data-testid="account-page"]')).toContainText(email);
  });

  test("登录后点击关注按钮写一条 general 反馈（TD-061）", async ({ page }) => {
    const email = uniqueEmail("e2e-watch");
    await registerViaUi(page, email);
    await page.goto("/search?q=asdfgh");
    const watch = page.locator('[data-testid="watch-cta"]');
    await expect(watch).toBeVisible();
    await watch.click();
    await expect(page.locator('[data-testid="watch-cta-notice"]')).toHaveText(
      "已记录你的关注，运营会在候选池中看到",
    );
  });

  test("GWT-4：/account 密码确认删除账号后旧登录态失效", async ({ page }) => {
    const email = uniqueEmail("e2e-delete");
    await registerViaUi(page, email);
    await page.goto("/account");
    await expect(page.locator('[data-testid="account-page"]')).toContainText(email);

    await page.locator('[data-testid="account-delete-password"]').fill("Wrong-Password-9");
    await page.locator('[data-testid="account-delete-confirm"]').check();
    await page.locator('[data-testid="account-delete-submit"]').click();
    await expect(page.locator('[data-testid="account-delete-error"]')).toHaveText(
      "邮箱或密码不正确",
    );

    await page.locator('[data-testid="account-delete-password"]').fill(PASSWORD);
    await page.locator('[data-testid="account-delete-submit"]').click();
    await page.waitForURL((url) => url.pathname === "/");
    await page.goto("/account");
    await page.waitForURL((url) => url.pathname === "/login");
    expect(new URL(page.url()).searchParams.get("next")).toBe("/account");
  });

  test("TD-083：/admin SSR 在 access 过期但 refresh 有效时自动续期", async ({ page }) => {
    const adminEmail = process.env.E2E_ADMIN_EMAIL;
    const adminPassword = process.env.E2E_ADMIN_PASSWORD;
    test.skip(!adminEmail || !adminPassword, "未提供 E2E 管理员凭据，跳过 /admin 刷新用例");

    await page.goto("/login?next=/admin");
    await page.locator('[data-testid="login-email"]').fill(adminEmail ?? "");
    await page.locator('[data-testid="login-password"]').fill(adminPassword ?? "");
    await page.locator('[data-testid="login-submit"]').click();
    await page.waitForURL((url) => url.pathname === "/admin");
    await expect(page.locator('[data-testid="admin-shell"]')).toBeVisible();

    // 真实过期场景：access Cookie 已被浏览器删除（Max-Age 到期），只剩 Path=/api/auth 的 refresh
    await page.context().clearCookies({ name: "dr_access" });
    await page.goto("/admin");
    await page.waitForURL((url) => url.pathname === "/admin");
    await expect(page.locator('[data-testid="admin-shell"]')).toBeVisible();
  });

  test("GWT-3：管理员在后台待处理反馈列表看到新反馈", async ({ page, request }) => {
    const adminEmail = process.env.E2E_ADMIN_EMAIL;
    const adminPassword = process.env.E2E_ADMIN_PASSWORD;
    test.skip(!adminEmail || !adminPassword, "未提供 E2E 管理员凭据，跳过后台反馈列表用例");

    const userEmail = uniqueEmail("e2e-feedback");
    const marker = `e2e-${userEmail} 后台可见反馈`;
    const reg = await request.post("/api/auth/register", {
      headers: { "Content-Type": "application/json" },
      data: { email: userEmail, password: PASSWORD },
    });
    expect(reg.status(), "注册测试用户").toBe(201);
    const submit = await request.post("/api/feedback", {
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": `e2e-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`,
      },
      data: { target_type: "general", content: marker },
    });
    expect(submit.status(), "提交反馈").toBe(201);

    await page.goto("/login?next=/admin");
    await page.locator('[data-testid="login-email"]').fill(adminEmail ?? "");
    await page.locator('[data-testid="login-password"]').fill(adminPassword ?? "");
    await page.locator('[data-testid="login-submit"]').click();
    await page.waitForURL((url) => url.pathname === "/admin");
    await expect(page.locator('[data-testid="admin-feedback-list"]')).toContainText(marker);
  });
});
