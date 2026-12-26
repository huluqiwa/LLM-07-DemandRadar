import { defineConfig } from "@playwright/test";

/**
 * Playwright E2E 配置（M3 收口）。
 *
 * 对本机 compose 栈跑全链路：前台默认 http://127.0.0.1:3000（E2E_BASE_URL 可覆盖），
 * 公开 API 默认 http://127.0.0.1:8000（E2E_API_URL 可覆盖，见 e2e/helpers.ts）。
 * - 使用本机已安装的 Chrome（channel: "chrome"），不下载浏览器；
 * - 不接入 GitHub CI（CI 没有 compose 栈），作为里程碑收口与层 3 发布门禁的必跑项：npm run e2e；
 * - 串行执行（workers=1）：纠错提交是真实写操作，并发会互相干扰。
 */
const BASE_URL = process.env.E2E_BASE_URL ?? "http://127.0.0.1:3000";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  forbidOnly: Boolean(process.env.CI),
  reporter: [["list"]],
  use: {
    baseURL: BASE_URL,
    channel: "chrome",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    // 桌面端：全部功能链路与首屏断言（1280×800）。
    {
      name: "desktop-chrome",
      use: { viewport: { width: 1280, height: 800 } },
    },
    // 移动端：只跑版式用例（375×812），验证首屏不破版、无横向溢出。
    {
      name: "mobile-375",
      testMatch: /layout\.spec\.ts/,
      use: {
        viewport: { width: 375, height: 812 },
        deviceScaleFactor: 3,
        isMobile: true,
        hasTouch: true,
      },
    },
  ],
});
