# 需求雷达 Demand Radar

面向产品经理的 Web 情报站：每天从 App Store 公开评论里采集真实用户抱怨，按主题归簇，产出竞品档案页、需求卡页与三分支搜索，证据可点回原文。

## 当前状态

阶段三 层 1：**M2 已收口**；**M3 已收口（负责人 2026-12-30 确认）**——DR-031 榜单首页（PR #35，`b6b6041`）、DR-032 竞品档案页（PR #38，`df225b4`）、DR-033 需求卡页（PR #41，`cb4dbde`）、**DR-034 搜索三分支（PR #44，`3fe1b18`）**；**M4 第一个功能点 DR-041 鉴权登录已合并 main `abec1f5`（PR #54，main CI run 52769454585 success）**；**M4 第二个功能点 DR-042 收藏与反馈已合并 main `e3fad1b`（PR #57，main CI run 52810956392 success）并回填 `e6bade1`（PR #58）**；**M4 第三个功能点 DR-043 后台簇审核与发布已合并 main `a4a0a69`（PR #60，main CI run 52949923706 success；独立审查 0B/0M/7m 已修复）**：单行工作副本 + 最新快照双态、状态机（发布/重新发布/下架/归档/合并拆分）、发布门禁、后台 `/admin/clusters` 列表与审核工作台、首页/搜索/需求卡全面读快照、发布后删 Redis 缓存 + Redis pub/sub 通知前端 4 worker 清本地页面/SSR 缓存：收藏（`POST/DELETE/GET /api/favorites`，唯一键幂等 + 仅已发布簇）、反馈（`POST /api/feedback` + 后台 `GET /api/admin/feedback` 待处理列表 + `/admin` 展示）、删除用户（`DELETE /api/auth/account` 密码确认、单事务清除关联数据并写无个人标识删除记录、`/account` 页）、缓存页占位 + 客户端 Portal 登录入口/收藏/反馈、`authFetch` + `/admin` SSR 自动刷新（TD-083 关闭）、关注按钮写反馈（TD-061 关闭）：`/api/auth/register|login|refresh|logout|me` + JWT 双令牌（httpOnly Cookie）+ `/api/admin/*` 中间件（游客 401 / 非管理员 403 + 审计）+ 登录 5 次/15 分钟锁定 + `logs/audit.jsonl` + `/login`、`/register`、最小 `/admin` 壳 + CLI `users ensure-admin`。DR-034 新增 `intent_term` 意图词表（迁移 `0003`，`python -m app.cli search seed-terms` 幂等灌库）、`config/search.yaml` 与 `prompts/conclusion.md` 模板；`GET /api/search` 按意图分流到竞品档案页、验证假设或品类概览，低分兜底返回最接近 3 个簇 + 关注按钮 + 纠错入口，不返回“无法理解”或空白页；`POST /api/search/corrections` 游客纠错写 `feedback` 候选池（幂等 + 两级计数闸）。在线不调模型，数字全部来自 SQL。**M4 第四个功能点 DR-044 主题词表配置与试跑已合并 main `749c953`（PR #63，main CI run 52993160695 success；独立审查 3 轮 0B/0M/2m 可合并）**；**M4 第五个功能点 DR-045 任务监控与更新日志已合并 main `bdfc521`（PR #66，main CI run 53008774963 success；独立审查 3 轮 0B/0M/4m 可合并）**；**M4 第六个功能点 DR-046 每日调度已合并 main `d8f0a6a`（PR #69，main CI run 53108537558 success；独立审查 4 轮 0B/0M/5m 可进 PR）**：scheduler 03:00 入队父任务 + worker 执行八步（产品刷新/评论/联想/归一化/嵌入/归类/归簇+指标/更新日志）、失败停止/降级继续、父 JSON 续跑、CLI `daily run/status`、`config/daily.yaml` 与最小百度联想采集器：任务监控（8 个任务项/连续失败 3 次告警）、手动补跑指定日期（appstore_review 异步 backfill env）、每日更新日志（daily_update_log + 后台/CLI 生成 + 公开 latest + 四个前台页脚同源）、`/admin/tasks` 页面与代理白名单：主题词表 CRUD + 最近 1000 条证据只读试跑对比、意图词表 CRUD + 搜索词试跑、保存后参考缓存主动刷新（Redis `{scope:"reference"}` + 代际保护 + 前端搜索短缓存清理）、词表导出、`/admin/themes` 双 Tab 页面。**DR-046 实现后：后端全量 516 项测试、前端单测 24 项通过、Playwright E2E 50 passed / 1 skipped（跳过为既有 admin-clusters 门禁满足夹具缺失）；M3 最终构建五场景 200 VU × 5 分钟压测全部达标**（首页 P95 89ms / 档案 196ms / 需求卡 193ms / 搜索页 433ms / 搜索接口 73ms，错误率 0%，带响应体内容断言无降级页）。收口复审 5 个问题由 Hotfix A（PR #47，`efdb3bc`）、Hotfix B（PR #48，`8fc0d3a`）、Hotfix C（PR #49，`713a7ad`）全部修复并合并；收口前补充复审修复、覆盖率并发配置与验收记录随 **PR #51 (`6ba7032`)** 合并；**M3 收口验收记录 `docs/milestone-M3-closure.md`，负责人 2026-12-30 已确认 M3 收口并同意 TD-077 替代口径（TD-077 关闭）**；技术债共 94 条（TD-001~TD-094）。**M4 第七个功能点 DR-047 采集目录管理已合并 main `0fbd2b5`（PR #72，main CI run 53121480279 success；本地门禁 535 passed / 关键包 88% / 前端单测 24 / E2E 52 passed+1 skipped；独立审查 3 轮 0B/0M/4m 可进 PR）**；**M4 已按负责人比赛豁免收口（`docs/milestone-M4-closure.md`；连续 3 天自动日更/人工截图/独立冒烟脚本未满足，2027-01-01 负责人豁免）**；**DR-048 需求探针已合并 main `3d0ef8c`（PR #78，main CI run 53172135258 success）：三模板 × 百度/360/搜狗/B 站公开联想 → 清洗聚合 `demand_probe` → `/demand` Top 20 + 首页/搜索入口，明确“搜索意图不是搜索量”；独立审查首轮 0B/4M/10m，修复后复审 0B/0M；按比赛演示增强，不计入一期 MVP）**；**M4.1 比赛增强 DR-049 监控词已合并 main `e9328e8`（PR #80，main CI run 53192194501 success；登录用户最多 5 词、每日百度+360 公开联想命中写 `watch_hit`、`/account/watches` 站内列表、后台可禁用；后端 583 passed / 关键包 88% / E2E 51+9 skipped；独立审查 0B/0M）**；**DR-050 实时联想已合并 main `e39aff7`（PR #81，main CI run 53198264733 success；搜索 fallback/空态登录用户点击后四源并行、3s 总预算、Redis 10min 缓存 + 分钟/小时限流 + 429/403 熔断、不写库；后端 600 passed / 关键包 88% / E2E 53+9 skipped；独立审查 0B/0M）**；**DR-051 异步评论补采已合并 main `9869f37`（PR #82，main CI run 53265147948 success；202 + 轮询、iTunes 前 3 App ×1 页、最多 20 条 ≤60 字摘要、owner-only、7 天可见、不写核心表；后端 615 passed / 关键包 88% / E2E 53+9 skipped；独立审查 0B/0M）**；**M5 决策增强 DR-052 机会简报已合并 main `cb1bfa9`（PR #85，main CI run 53287385788 success）：`/opportunity/[id]` 首屏判断（优先验证/持续观察/暂不投入）+ 置信度 + 数据缺口、为什么现在、人群场景、替代/竞品缺口、角度、反证、验证动作、3–5 条证据；只读已发布快照、不调 LLM、无新表；后端 635 passed / 关键包 88% / E2E 54+9 skipped；未上线**；**M5 第二个点 DR-053 结构化需求标签已合并 main `394caf0`（PR #87，main CI run 53330789848 success；第 5 轮独立审查 0B/0M）：迁移 0009 `evidence_tag`/`evidence_tag_processed`、规则+离线 LLM 抽取 7 类标签、引用/quote 护栏、后台 `/admin/tags` 审核/合并、机会简报 `structured_tags` 回填、eval 20 黄金+3 对抗、CLI `tags extract`；后端 664 passed / 关键包 88% / E2E 55+9 skipped；未上线**；**M5 第三个点 DR-054 证据包导出/分享已合并 main `0bcb9d3`（PR #89，main CI run 53350176274 success；独立审查第 3 轮 0B/0M/9m 已修/登记 TD-117）：迁移 0010 `export_share`、Markdown/JSON 导出、浏览器打印视图、只读分享链接（token 只存 SHA-256、30 天可撤销、过期/下架 404）、`export_log` 与审计；后端 682 passed / 关键包 88% / E2E 58+9 skipped；未上线**；上述三点均为比赛演示增强，**未上线**（层 3 未启动，本期无域名无 HTTPS）。

## 先读哪份

| 你想知道 | 读这个 |
| --- | --- |
| 项目规则与开发纪律（最高约束） | `AGENTS.md` |
| 要做哪些功能、怎么算做完 | `docs/spec.md` |
| 先做什么后做什么、每步收口条件 | `docs/milestone.md` |
| 数据表、接口、指标公式、技术取舍 | `docs/design.md` |
| 接着干活从哪开始 | `docs/handoff.md` |
| 有哪些已知坑和欠账 | `docs/tech-debt.md` |
| M2 收口验收证据 | `docs/milestone-M2-closure.md` |
| M3 收口验收记录（负责人已确认） | `docs/milestone-M3-closure.md` |
| DR-041 鉴权设计简报（K1–K8 已确认） | `docs/design-briefs/DR-041.md` |
| DR-042 收藏与反馈设计简报（K1–K6 已确认） | `docs/design-briefs/DR-042.md` |
| DR-043 后台簇审核与发布设计简报（K1–K6 已确认） | `docs/design-briefs/DR-043.md` |
| DR-044 主题词表配置与试跑设计简报（K1–K6 已确认） | `docs/design-briefs/DR-044.md` |
| DR-045 任务监控与更新日志设计简报（K1–K6 已确认） | `docs/design-briefs/DR-045.md` |
| DR-046 每日调度设计简报（K1–K6 已确认） | `docs/design-briefs/DR-046.md` |
| DR-047 采集目录管理设计简报（K1–K6 已确认） | `docs/design-briefs/DR-047.md` |
| DR-048 需求探针（搜索意图信号）设计简报（K1–K6 已确认，PR #78 已合并） | `docs/design-briefs/DR-048.md` |
| DR-049 监控词（站内命中）设计简报 | `docs/design-briefs/DR-049.md` |
| DR-050 实时联想（搜索旁路）设计简报 | `docs/design-briefs/DR-050.md` |
| DR-051 异步评论补采（临时证据）设计简报 | `docs/design-briefs/DR-051.md` |
| DR-052 机会简报（决策增强）设计简报（K1–K8 已确认） | `docs/design-briefs/DR-052.md` |
| DR-053 结构化需求标签设计简报（K1–K8 已确认） | `docs/design-briefs/DR-053.md` |
| DR-054 证据包导出/分享设计简报（K1–K8 已确认） | `docs/design-briefs/DR-054.md` |
| 采哪些 App | `docs/product-candidates.md` |

## 目录约定

根目录只放**工具必须在根才能工作**的文件，人读的文档一律在 `docs/`。

```
AGENTS.md              项目规则（AI 工具按约定只读根目录这份）
README.md              本文件
.env / .env.example    配置（.env 不入库，只入库键名）
.gitignore
docker-compose.yml     七服务：api / worker / scheduler / postgres / redis / embeddings / frontend
config/                程序读取的配置（产品清单、榜单权重等）
prompts/               提示词模板
backend/               FastAPI + 采集器 + 流水线 + 定时任务
frontend/              Next.js 15
evals/                 模型输出评估集
benchmarks/            k6 压测与吞吐报告
docs/                  全部过程文档（见上表）
```

## 启动

```powershell
docker compose up -d        # 需先停掉另一套项目（campus-elf）的容器，内存不够
docker compose ps           # 七个容器应全部 healthy
curl http://127.0.0.1:8000/healthz
```

初始化采集目录（仅首次 / 灾后重建）：`docker compose exec -T api python -m app.cli products seed`
初始化运营管理员（幂等，读 `.env` 的 `ADMIN_EMAIL` / `ADMIN_INIT_PASSWORD`）：`docker compose exec -T api python -m app.cli users ensure-admin`
前台登录 / 注册 / 账号与数据 / 后台入口：<http://127.0.0.1:3000/login>、<http://127.0.0.1:3000/register>、<http://127.0.0.1:3000/account>、<http://127.0.0.1:3000/admin>
手工采集一款产品：`docker compose exec -T api python -m app.cli collect reviews --track-id 6449834812`
证据入库与向量补齐：`docker compose exec -T api python -m app.cli evidence run`（先 normalize 再 embed；仅补空向量）

门禁命令、已知坑与下一步见 `docs/handoff.md`。
