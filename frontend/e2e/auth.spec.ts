/**
 * 鉴权与登录 E2E（DR-041）。
 *
 * 覆盖：注册→自动登录→普通用户访问 /admin 被拒（403 页面）→退出→未登录访问 /admin 跳登录页；
 * 登录页错误密码提示与正确登录；Cookie 为 httpOnly（JS 读不到）。
 * 管理员后台壳用例需要环境变量 E2E_ADMIN_EMAIL / E2E_ADMIN_PASSWORD（未提供时跳过）。
 *
 * 测试会在 dev 库创建 e2e-auth-* 用户/会话行；清理命令见 e2e/README.md。
 */
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import {
  expectNoHorizontalOverflow,
  expectSiteCopyWithoutForbiddenWords,
} from "./helpers";

const PASSWORD = "E2e-Password-9";

function uniqueEmail(prefix: string): string {
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 8)}@example.com`;
}

async function registerViaApi(request: APIRequestContext, email: string): Promise<void> {
  const resp = await request.post("/api/auth/register", {
    headers: { "Content-Type": "application/json" },
    data: { email, password: PASSWORD },
  });
  expect(resp.status(), "注册测试用户").toBe(201);
}

async function loginViaUi(page: Page, email: string, password: string): Promise<void> {
  await page.goto("/login");
  await page.locator('[data-testid="login-email"]').fill(email);
  await page.locator('[data-testid="login-password"]').fill(password);
  await page.locator('[data-testid="login-submit"]').click();
}

test.describe("鉴权与登录（DR-041）", () => {
  test("未登录访问 /admin 跳转登录页并带上 next", async ({ page }) => {
    await page.goto("/admin");
    await page.waitForURL(/\/login\?next=%2Fadmin|\/login\?next=\/admin/);
    await expect(page.locator('[data-testid="login-page"]')).toBeVisible();
    await expect(page.locator('[data-testid="login-form"]')).toBeVisible();
  });

  test("注册→自动登录→普通用户访问 /admin 被拒→退出→再访问被要求登录", async ({
    page,
  }) => {
    const email = uniqueEmail("e2e-auth");
    await page.goto("/register");
    await page.locator('[data-testid="register-email"]').fill(email);
    await page.locator('[data-testid="register-password"]').fill(PASSWORD);
    await page.locator('[data-testid="register-confirm"]').fill(PASSWORD);
    await page.locator('[data-testid="register-submit"]').click();
    await page.waitForURL((url) => url.pathname === "/");

    // Cookie 是 httpOnly：浏览器脚本读不到令牌
    const jsCookies = await page.evaluate(() => document.cookie);
    expect(jsCookies).not.toContain("dr_access");
    expect(jsCookies).not.toContain("dr_refresh");

    // 普通用户不能进运营后台
    await page.goto("/admin");
    await expect(page.locator('[data-testid="admin-forbidden"]')).toBeVisible();
    await expect(page.locator('[data-testid="admin-forbidden"]')).toContainText("无权限访问运营后台");
    await expect(page.locator('[data-testid="admin-forbidden"]')).toContainText(email);
    await expectNoHorizontalOverflow(page);

    // 退出后回到登录页；再访问 /admin 需要重新登录
    await page.locator('[data-testid="logout-button"]').click();
    await page.waitForURL((url) => url.pathname === "/login");
    await page.goto("/admin");
    await page.waitForURL(/\/login/);
    await expect(page.locator('[data-testid="login-page"]')).toBeVisible();
    await expectSiteCopyWithoutForbiddenWords(page);
  });

  test("登录页：错误密码给出统一提示，正确密码登录成功", async ({ page, request }) => {
    const email = uniqueEmail("e2e-login");
    await registerViaApi(request, email);

    // 代理本地拒绝也带 trace_id（此处用非 JSON 内容类型触发 415）
    const rejected = await request.post("/api/auth/login", {
      headers: { "Content-Type": "text/plain" },
      data: "not-json",
    });
    expect(rejected.status()).toBe(415);
    expect(typeof (await rejected.json()).trace_id).toBe("string");

    await loginViaUi(page, email, "Wrong-Password-9");
    const error = page.locator('[data-testid="login-error"]');
    await expect(error).toBeVisible();
    await expect(error).toHaveText("邮箱或密码不正确");

    await page.locator('[data-testid="login-password"]').fill(PASSWORD);
    await page.locator('[data-testid="login-submit"]').click();
    await page.waitForURL((url) => url.pathname === "/");
    await expect(page.locator('[data-testid="login-page"]')).toHaveCount(0);

    // 契约上 refresh/logout 无请求体：不传 body 也不能被代理 415/422 拦掉
    const refreshed = await page.request.post("/api/auth/refresh");
    expect(refreshed.status(), "空 body 刷新").toBe(200);
    expect((await refreshed.json()).user.email).toBe(email);
    const loggedOut = await page.request.post("/api/auth/logout");
    expect(loggedOut.status(), "空 body 登出").toBe(204);
  });

  test("登录页：安全 next 只跳站内路径（非法 next 回首页）", async ({ page, request }) => {
    const email = uniqueEmail("e2e-next");
    await registerViaApi(request, email);
    await page.goto("/login?next=//evil.example/phish");
    await page.locator('[data-testid="login-email"]').fill(email);
    await page.locator('[data-testid="login-password"]').fill(PASSWORD);
    await page.locator('[data-testid="login-submit"]').click();
    await page.waitForURL((url) => url.pathname === "/");
    expect(new URL(page.url()).host).toBe(new URL("http://127.0.0.1:3000").host);
  });

  test("连续 5 次密码错误后锁定，页面提示剩余等待时间", async ({ page, request }) => {
    const email = uniqueEmail("e2e-lock");
    await registerViaApi(request, email);
    for (let i = 0; i < 5; i += 1) {
      const resp = await request.post("/api/auth/login", {
        headers: { "Content-Type": "application/json" },
        data: { email, password: "Wrong-Password-9" },
      });
      expect(resp.status(), `第 ${i + 1} 次错误登录`).toBe(401);
    }

    await loginViaUi(page, email, PASSWORD);
    const error = page.locator('[data-testid="login-error"]');
    await expect(error).toBeVisible();
    await expect(error).toHaveText(/尝试次数过多，请 \d+ 分钟后重试/);
    await expect(page).toHaveURL(/\/login/);
  });

  test("管理员登录后看到后台壳并可退出", async ({ page }) => {
    const email = process.env.E2E_ADMIN_EMAIL;
    const password = process.env.E2E_ADMIN_PASSWORD;
    test.skip(!email || !password, "未提供 E2E_ADMIN_EMAIL / E2E_ADMIN_PASSWORD，跳过管理员后台壳用例");

    await page.goto("/login?next=/admin");
    await page.locator('[data-testid="login-email"]').fill(email ?? "");
    await page.locator('[data-testid="login-password"]').fill(password ?? "");
    await page.locator('[data-testid="login-submit"]').click();
    await page.waitForURL((url) => url.pathname === "/admin");
    await expect(page.locator('[data-testid="admin-shell"]')).toBeVisible();
    await expect(page.locator('[data-testid="admin-shell"]')).toContainText(email ?? "");
    await expect(page.locator('[data-testid="admin-shell"]')).toContainText("后台功能建设中");

    await page.locator('[data-testid="logout-button"]').click();
    await page.waitForURL((url) => url.pathname === "/login");
    await page.goto("/admin");
    await page.waitForURL(/\/login/);
  });
});
