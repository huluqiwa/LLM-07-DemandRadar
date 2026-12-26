# E2E（Playwright）

对**已经启动的**本机 compose 栈跑前台全链路用例，是里程碑收口与层 3 发布门禁的必跑项（不进 GitHub CI，CI 没有这套栈）。

## 前置

- 七个容器 healthy：`docker compose ps`（前台 <http://127.0.0.1:3000>，API <http://127.0.0.1:8000>）
- dev 库已有种子数据：记账理财品类、产品「喵喵记账」、至少一个已发布簇（用例按 spec DR-034 的 GWT 查询词断言）
- 本机已安装 Google Chrome（配置用 `channel: "chrome"`，不下载浏览器）
- `frontend` 已 `npm install`（`@playwright/test` 为开发依赖）

## 运行

```powershell
cd frontend
npm run e2e                     # 桌面(1280×800) 全部用例 + 移动端(375×812) 版式用例
npx playwright test --project=desktop-chrome     # 只跑桌面
npx playwright test --project=mobile-375         # 只跑 375px 版式
npx playwright test e2e/search.spec.ts           # 只跑某个文件
```

可选环境变量：`E2E_BASE_URL`（前台地址）、`E2E_API_URL`（公开 API 地址，用于发现数据与对账）。

## 约定

- 用例不写死 dev 库 ID，运行时从公开 API 取；页面数字与文案必须与 API 返回一致。
- 纠错表单会真实提交一次（写 `feedback` 候选池），幂等键固定带 `e2e-` 前缀，测试后按前缀清理。
- 外链点击用例把站外请求替换为假响应，只验证“新窗口打开的地址”，不依赖公网。
- 失败时的 trace / 截图在 `frontend/test-results/`（已 gitignore）。
