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

可选环境变量：`E2E_BASE_URL`（前台地址）、`E2E_API_URL`（公开 API 地址，用于发现数据与对账）、`E2E_ADMIN_EMAIL` / `E2E_ADMIN_PASSWORD`（管理员后台壳用例的测试管理员凭据；未提供时该用例自动跳过）。

## 鉴权用例（DR-041，`auth.spec.ts`）

- 会通过注册接口/页面创建 `e2e-auth-*`、`e2e-login-*`、`e2e-next-*` 普通用户并登录/退出；跑完后按邮箱前缀清理（用户会话随级联删除），并清掉测试期间的搜索日志与纠错计数键：

```sql
DELETE FROM app_user WHERE email LIKE 'e2e-%@example.com';
DELETE FROM feedback WHERE idempotency_key LIKE 'e2e-%' OR content LIKE 'e2e-%';
DELETE FROM feedback WHERE content LIKE '关注意向：%' AND user_id IS NULL;
DELETE FROM search_log WHERE id > <测试前最大 id>;
```

- 收藏/反馈/删除账号用例（`engagement.spec.ts`）还会产生删除记录 `logs/account_deletions.jsonl`；本地跑完后删除该测试日志文件（不要提交），并清 Redis 纠错总闸键。

- 管理员后台壳用例需要测试管理员：临时创建一个启用管理员（bcrypt cost 12，不要用真实管理员密码），带环境变量运行后删除该行：

```sql
-- 哈希由 Python bcrypt.gensalt(12) 生成；示例密码 E2e-Admin-Pass-9（仅本地测试）
INSERT INTO app_user (email, password_hash, role, is_active, failed_login_count)
VALUES ('e2e-admin@example.com', '<bcrypt-hash>', 'admin', true, 0);
```

```powershell
$env:E2E_ADMIN_EMAIL="e2e-admin@example.com"; $env:E2E_ADMIN_PASSWORD="E2e-Admin-Pass-9"; npm run e2e
```

- 后端会向 `logs/audit.jsonl` 追加登录/越权审计事件；本地测试后可删除该测试日志文件（不要提交）。


## 后台簇审核用例（DR-043，`admin-clusters.spec.ts`）

- 需要 `E2E_ADMIN_EMAIL` / `E2E_ADMIN_PASSWORD`；未提供时跳过。
- “发布→编辑→重新发布→下架”用例需要一个门禁满足（≥5 条证据、≥3 款产品）的草稿簇；dev 库没有时该用例自动跳过。可在本地临时插入一条 5 证据/3 产品的 draft 簇作为夹具（跑完可删除，用例结束会恢复标题/一句话等原工作字段，但会留下新版本快照）。用例同时验证发布后公共页面缓存被立即清空（不等待 300 秒）。
- 管理员相关用例跑完后按需删除测试用户与临时簇；`logs/audit.jsonl` 会记录后台操作审计（本地测试后可删除）。

## 后台词表配置用例（DR-044，`admin-themes.spec.ts`）

- 需要 `E2E_ADMIN_EMAIL` / `E2E_ADMIN_PASSWORD`；未提供时前两条跳过，普通用户 403 用例始终执行。
- 主题/意图词用例会选第一条主题/意图词：先改关键词或权重 → 试跑（校验结果面板且数据库未变）→ 保存（校验 API 已变）→ 导出 JSON（下载文件名）→ 最后在 `finally` 里恢复原值。跑完可核对 `theme`/`intent_term` 已恢复；`logs/audit.jsonl` 会追加后台操作审计，本地测试后可删除。
- 普通用户用例会注册 `e2e-vocab-*@example.com`、访问 `/admin/themes` 断言 403，并在结束时调用账号删除接口清理自己；主题/意图词内容会恢复原值，但 `updated_at` 会变化、`logs/audit.jsonl` 会留下审计事件，本地跑完仍建议按上面的命令清理残留测试用户与审计文件。

## 后台任务监控与更新日志用例（DR-045，`admin-tasks.spec.ts`）

- 需要 `E2E_ADMIN_EMAIL` / `E2E_ADMIN_PASSWORD`；未提供时第一条跳过，普通用户 403 用例始终执行。
- 用例会在 `/admin/tasks` 点击「立即生成更新日志」，生成/覆盖当日 `daily_update_log` 一行，并断言后台日志表与首页页脚显示同一组数字；补跑按钮通过 Playwright 路由拦截返回 202，不触发真实外网 RSS 采集。
- 跑完后清理测试生成的更新日志与审计文件：
  `DELETE FROM daily_update_log WHERE log_date = CURRENT_DATE;`（或按实际测试日期删除）；`logs/audit.jsonl` 可删除；普通用户用例会自删账号。

## 约定

- 用例不写死 dev 库 ID，运行时从公开 API 取；页面数字与文案必须与 API 返回一致。
- 纠错表单会真实提交一次（写 `feedback` 候选池），幂等键固定带 `e2e-` 前缀，测试后按前缀清理。
- `correction-proxy.spec.ts` 验证纠错代理的入站防护（非 JSON、冒充外站、超大请求体、非法 UTF-8 都在本地拒绝）；其中一条放行用例也会真实写一条 `e2e-proxy-` 前缀的候选池记录。一小时内反复跑全量会触发全站总闸（默认 30 次/小时），需要先清掉 Redis 里的 `demandradar:search:correction:*` 计数键。
- 两个已知前提：① “请求体恰好等于上限”的用例从**运行测试的 shell** 读 `CORRECTION_MAX_BODY_BYTES`（默认 2048），而容器里的值来自 `.env`；如果在 `.env` 里改了它，跑 E2E 前要在 shell 里导出同名变量。② “主机名大小写”的用例把请求发到 `http://localhost:<端口>`，依赖本机 `localhost` 能解析到容器绑定的 `127.0.0.1`。
- 外链点击用例把站外请求替换为假响应，只验证“新窗口打开的地址”，不依赖公网。
- 失败时的 trace / 截图在 `frontend/test-results/`（已 gitignore）。

## 采集目录用例（DR-047，`admin-catalog.spec.ts`）

- 需要 `E2E_ADMIN_EMAIL` / `E2E_ADMIN_PASSWORD`；未提供时跳过。
- 搜索/收录的外部 iTunes 响应由 Playwright 路由 mock，不访问真实外网、不写入 dev 产品表；真实采集/归一化由后端测试覆盖。
- 普通用户用例会注册 `e2e-catalog-*` 账号并在用例内删除；若中断，按上面的 `e2e-%@example.com` SQL 清理。
