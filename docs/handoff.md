# handoff.md — 交接文档

> 每个功能点完成后必须更新本文件第 1 节。任何 AI 工具接手前先读：`AGENTS.md` → `docs/spec.md` → `docs/milestone.md` → 本文件。

## 1. 当前状态（2027-01-02 · **M3 已收口并获负责人确认**；M4 DR-041 已合并 main `abec1f5`；DR-042 收藏与反馈已合并 main `e3fad1b`（PR #57）并回填 `e6bade1`（PR #58）；DR-043 后台簇审核与发布已合并 main `a4a0a69`（PR #60）并回填 `6f965f3`（PR #61）；**DR-044 主题词表配置与试跑已合并 main `749c953`（PR #63）并回填 `ee3bf4f`（PR #64）；DR-045 任务监控与更新日志已合并 main `bdfc521`（PR #66，main CI run 53008774963 success；设计简报 PR #65 合并 `ca0eb5c`；独立审查 3 轮 0B/0M/4m 可合并）**；DR-046 每日调度已合并 main `d8f0a6a`（PR #69，main CI run 53108537558 success）；DR-047 采集目录管理已合并 main `0fbd2b5`（PR #72，main CI run 53121480279 success；独立审查 3 轮 0B/0M/4m 可进 PR）；**M4 已按比赛豁免收口（`docs/milestone-M4-closure.md`，3 天 soak/人工截图/独立冒烟未满足，负责人 2027-01-01 豁免）**；**DR-048 需求探针（M4.1 比赛增强）已合并 main `3d0ef8c`（PR #78，main CI run 53172135258 success；独立审查首轮 0B/4M/10m → 修复后复审 0B/0M）**；**M4.1 比赛增强 DR-049 监控词已合并 main `e9328e8`（PR #80，main CI run 53192194501 success；0B/0M）、DR-050 实时联想已合并 main `e39aff7`（PR #81，main CI run 53198264733 success；0B/0M）、DR-051 异步评论补采已合并 main `9869f37`（PR #82，main CI run 53265147948 success；0B/0M）**；**M5 决策增强第一个点 DR-052 机会简报已合并 main `cb1bfa9`（PR #85，main CI run 53287385788 success；0B/0M）**；**M5 第二个点 DR-053 结构化需求标签已合并 main `394caf0`（PR #87，main CI run 53330789848 success；第 5 轮独立审查 0B/0M）**；**M5 第三个点 DR-054 证据包导出/分享已合并 main `0bcb9d3`（PR #89，main CI run 53350176274 success；独立审查第 3 轮 0B/0M/9m 已修/登记 TD-117）**

| 项 | 状态 |
| --- | --- |
| 当前阶段 | 阶段三 层 1：**M3 已收口（负责人 2026-12-30 确认）**；M4 第一个功能点 **DR-041 鉴权登录已合并 main `abec1f5`（PR #54）**：注册/登录/刷新/登出/me + JWT 双令牌 + `/api/admin/*` 中间件 + 登录锁定 + JSONL 审计 + `/login`、`/register`、`/admin` 壳；本地门禁与 E2E 通过；独立审查首轮 0 Blocker / 2 Major / 11 Minor 修复后复审 0 Blocker / 0 Major / 4 Minor 已修复；main 推送 CI run 52769454585 success；DR-042 收藏与反馈已实现（分支 `feature/DR-042-favorites-feedback`，本地门禁 435 passed / 关键包 93% / 前端单测 21 / E2E 44；已合并 main `e3fad1b`（PR #57）并回填 `e6bade1`（PR #58）；**DR-043 后台簇审核与发布已合并 main `a4a0a69`（PR #60）并回填 `6f965f3`（PR #61）；DR-044 主题词表配置与试跑已合并 main `749c953`（PR #63）；DR-045 任务监控与更新日志已合并 main `bdfc521`（PR #66）；DR-046 每日调度已合并 main `d8f0a6a`（PR #69）；DR-047 采集目录管理已合并 main `0fbd2b5`（PR #72，main CI run 53121480279 success）**→ 之后 M4 收口；**DR-048 需求探针为 M4.1 比赛增强，已合并 main `3d0ef8c`，557 passed / 关键包 88% / E2E 48 passed / 9 skipped；DR-049/050/051 亦为 M4.1 比赛增强，已分别合并 `e9328e8`/`e39aff7`/`9869f37`：后端全量 615 passed / 关键包 88% / E2E 53 passed / 9 skipped；均未上线**；**M5 第一个点 DR-052 机会简报：独立 `/opportunity/[id]`，判断/置信度/数据缺口/证据/竞品/验证动作；后端 635 passed / 关键包 88% / E2E 54+9 skipped；PR #85 已合并 main `cb1bfa9`，未上线**；**DR-053 结构化需求标签已合并 main `394caf0`（PR #87），迁移 0009，后端 664 passed / 关键包 88% / E2E 55+9 skipped；未上线**；**DR-054 证据包导出/分享已合并 main `0bcb9d3`（PR #89），迁移 0010，后端 682 passed / 关键包 88% / E2E 58+9 skipped；未上线** |
| 数据现状 | `product` 50 款、`evidence` 14067 条（2027-01-02 日批 #82 已完成采集/联想/归一化/嵌入/归类/归簇/更新日志）；`demand_probe` 60 条；`theme` 13 行；**`cluster` 6303 = draft 6262 + published 30 + archived 11**；`cluster_version` 30；**`intent_term` 89 行**；**迁移 `0010` 已应用（DR-053 新增 `evidence_tag`/`evidence_tag_processed`，DR-054 新增 `export_share`；`export_share`/`export_log` 本地 0 行）**；`data_cutoff=2026-12-31`；`task_run` 最新 #89 |
| 技术债 | **117 条**（TD-001~TD-117；DR-048 新增 TD-095~098，DR-049/050/051 新增 TD-099~103，DR-052 新增 TD-104~107，DR-053 新增 TD-108~111，DR-054 新增 TD-112 PDF 仅浏览器打印、TD-113 分享无访问密码、TD-114 过期分享清理、TD-115 分享实时口径、TD-116 导出不可定制、TD-117 网关分享路径日志脱敏）；其余见 `docs/tech-debt.md`，无未处置条目 |
| 技术栈版本 | 后端 fastapi 0.168.4 / starlette 1.11.2 / pytest 9.2.0 / pytest-asyncio 1.5.0 / bcrypt 4.2.1 / pytest-cov 7.1.0；前端 next 16.5.3 / eslint-config-next 16.5.3 / tailwindcss 4.3.5 / clsx 2.1.1 / tailwind-merge 3.7.3 / playwright 1.66.1；本地容器 7 个 healthy（frontend 4 workers；api 8 进程；postgres max_connections=200） |
| 分支 | `main` 最新 `0bcb9d3`（DR-054 证据包导出/分享合并后）；当前分支 `docs/DR-054-backfill`（文档回填） |
| 最近 CI | DR-054 实现 PR #89 CI 四 check success（run 53349712539）、main 推送 run 53350176274 success；本地门禁 682 passed / 88% / E2E 58+9；设计简报随实现 PR 合入 |
| 一期交付 | **未上线**（层 3 未启动，无域名无 HTTPS） |

**M1→M2 门禁核对**：真实数据 10500 条 ≥ 1 万 ✅、覆盖区间 50/50 正确 ✅、嵌入覆盖 100% ≥ 99% ✅。允许进入 M2。

### 1.13 DR-034 做到哪了（2026-12-26，已合并 PR #44）

| 项 | 结果 |
| --- | --- |
| 实现范围 | 数据/配置：`intent_term` 表 + 迁移 `0003`、`config/intent_terms.seed.yaml`（60 评价词 + 29 品类别名）、`config/search.yaml`、`prompts/conclusion.md`、`search_config.py`/`search_templates.py`/`search_terms.py`、CLI `search seed-terms`。后端：`search_intent.py`、`repositories/public_search.py`、`services/public_search.py`、`routers/public.py`（`GET /api/search`、`POST /api/search/corrections`）、`schemas/public.py`、`services/public_profile.py`（`recent_theme_changes_7d`）。前端：`/search` SSR 页与空/超长/降级/兜底态、`SearchPageView.tsx`、`SearchResultView.tsx`、`WatchCta.tsx`、`SearchCorrectionForm.tsx`、`app/api/search/corrections/route.ts`、`ProductProfileView.tsx`（仅 `from=search` 显示 `search-theme-change-banner`）、`lib/search-url.ts`、`lib/api.ts`/`types.ts`、`SearchForm.tsx` |
| 测试 / 门禁 | 后端新增 45 项（`test_search_units.py` 25 + `test_public_search.py` 20），全量 **324 passed**；ruff check / format --check / mypy 全绿；前端 lint/typecheck/build 全绿；PR #44 CI（run 51971992649）四 check 全绿，main CI（run 51972236381）success |
| GWT-1~7 证据 | GWT-1：`喵喵记账` → product 1.0、`redirect_url=/product/2?from=search`、`/search` 307；`/product/2?from=search` 横幅列出最近 7 天新增 3 主题（各 1 条，窗口 2026-12-16~2026-12-22 vs 2026-12-09~2026-12-15），直接访问无横幅；GWT-2：`记账 广告` → verify 1.0，结论 4 款产品/224 条/喵喵记账 128 条，3 条证据（1 星、2026-12-22、外链安全属性），格局 5 款在架中 4 款、喵喵最多 128，5 个相关簇（32/9/30/88/1）；GWT-3：`记账` → explore 0.9，记账理财 10 个已发布簇、Top3 32/9/30、最高缺口分 51.95；GWT-4：`asdfgh` → `source=fallback` 0、“证据不足，请扩大搜索范围”、3 个最接近簇、关注按钮 + 纠错下拉（50 个产品 option）、页面无“今天/今日/无法理解”；GWT-5：seed 60/29，静态扫描 app 代码无种子词条；GWT-6：模板缺字段/无数据 fallback 单测与真库测试覆盖；GWT-7：纠错代理 `POST /api/search/corrections` 不存在产品 999999 返回 404 并透传后端 JSON；空态 `search-empty`、101 字符 `q` 显示 `search-too-long`；Chrome CDP 375×812 与 1280×812 文档 `scrollWidth == innerWidth`（含 verify/explore/fallback 与 `/product/2?from=search`） |
| 关键偏差/坑 | ① dev 产品 `aliases` 为空，“查竞品”实测命中产品名本身（H6 保留）；② 静态词表扫描误伤“扫描”，别名改 `pdf工具`/`扫描文档`；③ 模板静态检查收窄为完整 fallback 句 + ≥6 字长片段，避免误伤既有文案；④ 首页/搜索页 HTML 均不缓存搜索响应，纠错只写 `feedback(target_type='search')`；⑤ 游客纠错限流原为 IP HMAC 哈希（5 次/10 分钟）且 Next 代理透传 `x-forwarded-for`——**已由 Hotfix A 改为两级计数闸 + 可信代理跳数 + 代理入站校验（见 §1.14）**；⑥ `search_log` 写 `query/intent/result_count`（`user_id/ip_hash` 为 NULL），写失败不阻断搜索；⑦ 旧档案缓存缺 `recent_theme_changes_7d` 时重查；前端在接口没给文案时显示中性兜底“主题变化暂时无法给出”（Hotfix A 起不再替接口断言“暂无新增”） |
| 新登记 TD | TD-059 意图词表后台界面（DR-044/M4）；TD-060 搜索日志 90 天匿名化（M4/层 3 前）；TD-061 关注按钮仅提示（M4）；TD-062 在线向量补充召回未缓存/未压测（M3 收口）；TD-048 关闭；TD-010 已完成 |
| 未验证/遗留 | 未单独跑搜索/首屏 k6 压测（搜索 P95 ≤800ms 留 M3 收口）；Playwright/真实浏览器交互 E2E 未补（WatchCta 点击提示、纠错表单真实提交仅由 SSR/代理 HTTP/后端测试覆盖）；独立审查已于 2026-12-27 在 M3 收口补做（结论见 `docs/review-log.md`，带出 Hotfix A / B / C）；一期未上线 |
| 下一步 | **M3 里程碑收口（层 2）**：先完成三个修复包（Hotfix A / B / C，见 §1.14），再按 `docs/milestone.md` M3 收口条件逐项验收、产出验收记录并等负责人确认；不做部署、不上线 |

### 1.14 M3 收口独立复审与修复包（2026-12-27）

| 项 | 结果 |
| --- | --- |
| 起因 | M3 收口对 PR #35 / #38 / #41 / #44 做独立复审：1 Blocker / 4 Major / 30 Minor，归并为 5 个问题；负责人批准“5 个问题按建议修掉”，拆成 Hotfix A / B / C 三个 PR，逐个走层 1 门禁（TDD + 独立复审 + PR CI）。明细见 `docs/review-log.md`“M3 收口独立复审”，处置决定见 `docs/spec.md` §3.10（D17） |
| Hotfix A 范围（D17-P1 / P2） | 分支 `hotfix/DR-034-correction-guard`。**纠错防刷**：两级计数闸——全站总闸默认 30 次/小时始终生效；按客户端闸默认关闭（开启前提见 `config/search.yaml` 注释），可信跳数 `correction_trusted_proxy_hops` 决定是否采信 `x-forwarded-for` 及采信哪一跳；幂等键只在 `target_type='search'` 内判重；`product_id` 限 bigint；查询词与幂等键拒绝控制字符、孤立代理项、双向控制符；Next 代理转发前校验来源（403）、内容类型（415）、请求体上限 `CORRECTION_MAX_BODY_BYTES` 默认 2048 字节（413）。**档案横幅**：以评论覆盖区间为前提——数据止于窗口前标记 `coverage_stale`（不写“暂无新增”），窗口未被完整覆盖标记 `coverage_short`（附“仅供参考”，前端显示“样本区间不足”） |
| Hotfix A 测试 / 门禁 | 后端全量 **369 passed**（新增 `test_correction_guard_units.py` 28 项；`test_public_search.py` 30 → 36 项；`test_public_profile_units.py` 10 项，增覆盖区间边界），关键包分支覆盖率 88%（门槛 85%），ruff / format / mypy 全绿；前端 lint / typecheck 通过；Playwright E2E **31 passed**（新增 `e2e/correction-proxy.spec.ts` 7 项：415 / 403 / 主机名大小写放行 / 非法 UTF-8 400 / 413 含分块发送 / 恰好等于上限 / 同源放行；`search.spec.ts` 增“标记与接口一致”断言）；真容器验证：伪造来源、纯文本、超大请求体、非法 UTF-8 均被代理在本地拒绝且不消耗内部计数，真实 Redis 里全站计数键带 1 小时倒计时 |
| Hotfix A 独立审查 | 独立子 Agent 审查：第 1 轮 0 Blocker / 2 Major / 14 Minor → 全部修复或登记；第 2 轮 0 Blocker / 0 Major / 10 Minor，结论“可合并”→ 8 条修复、2 条登记（TD-071 已按负责人 2026-12-29 决定改说法并关闭；TD-072 已于 M3 收口完成）；第 3 轮（只看增量）0 Blocker / 0 Major / 5 Minor，结论“可合并”→ 5 条已修；首轮 CI 密钥扫描误报 2 处（测试夹具幂等键）→ 新增 `.gitleaks.toml` 精确白名单（不按目录放行）后 CI 全绿；明细见 `docs/review-log.md` |
| PR / CI（Hotfix A） | PR #47（7 个提交：防刷 / 横幅 / 代理 / 文档 / 密钥扫描白名单 / 回填 / 文案定稿）已由负责人授权实现者 squash 合并 → `efdb3bc`；main 推送 CI（run 52506767633）success |
| Hotfix B（已合并） | 替代品流向与横向对照排除已停用、样本不足的产品并逐行标注；指标任务只改写草稿簇（D17-P3 / P4）。分支 `hotfix/DR-032-profile-consistency` → **PR #48 已由负责人授权合并（squash `8fc0d3a`）**，main 推送 CI（run 52567936144）success；详见 §1.15 |
| Hotfix C（已合并） | 数据库连接池可配置并校验、等待向量前释放连接、参考表进程内缓存 30s 单飞、搜索日志后台批量写 + lifespan 定时落库、API 8 进程、档案/需求卡页面 HTML 缓存 300s（含降级判定）、元数据缓存 30s、搜索页结果缓存 30s；第 1 轮 5 Major / 4 Minor、第 2 轮 0 Blocker / 0 Major / 8 Minor 均已修复；详见 §1.16；**PR #49 已由负责人授权合并（squash `713a7ad`）**，main 推送 CI（run 52712051685）success |

### 1.15 Hotfix B 做到哪了（2026-12-29，已合并 PR #48）

| 项 | 结果 |
| --- | --- |
| 范围（D17-P3 / P4） | **P3 替代品流向与横向对照**：替代候选只从在架且样本充足的同品类产品里选（停用、覆盖不足、快照样本不足一律排除）；横向对照表保留全部同品类产品，逐行标注不可比原因并排序——在架且样本充足（缺口分降序）→ 在架但样本不足（`sample_label="样本区间不足"`）→ 已停用（`is_active=false`、`inactive_label="已停用"`，排最后）；前端对照表“样本状态”列优先展示停用原因。**P4 指标任务只改写草稿簇**：`compute_metrics` 只重算并写回 `status='draft'` 的簇、只为草稿簇写簇级快照；已发布簇的数字发布时冻结（`cluster` 列 + `cluster_version`），首页列表与需求卡读同一份冻结数字；`scripts/recheck_metrics.sql` 的簇级复算只看草稿簇（D17-P4） |
| 测试 / 门禁 | 后端全量 **375 passed**（新增 6 项：替代候选排除停用/样本不足、候选全排除返空、对照表停用标注与排序、无品类停用产品回退行、已发布簇哨兵列不被改写与分档/最高分只统计草稿簇、复算 SQL 排除已发布簇），关键包分支覆盖率 88%（门槛 85%），ruff / format / mypy 全绿；前端 lint / typecheck 通过；Playwright E2E **31 passed**（`profile.spec.ts` 增“对照表逐行标注与接口一致”断言）；独立审查 0 Blocker / 0 Major / 9 Minor（全部修复，见 `docs/review-log.md`“Hotfix B 独立审查”）；未在浏览器实测“已停用（不参与排序）”UI 分支（dev 无停用产品，只有接口测试与代码审查兜底） |
| 新增技术债 | TD-073：已发布簇的分数冻结到下次重新发布（重新发布能力归 DR-043） |
| PR / CI | PR #48（3 个提交：`27cbaad` 资料页 / `cb52e05` 指标 / `43e8e7e` 文档）；CI run 52511744979 四 check 全绿；已由负责人授权 squash 合并 → `8fc0d3a`，main 推送 CI（run 52567936144）success |

### 1.16 Hotfix C 做到哪了（2026-12-30，已合并 PR #49）

| 项 | 结果 |
| --- | --- |
| 范围（D17-P5） | **后端**：`config.py`/`db.py` 数据库连接池可配置并校验取值范围（`DB_POOL_SIZE=8`、`DB_MAX_OVERFLOW=8`、`DB_POOL_TIMEOUT_SECONDS=5`）；`services/public_search.py` 参考表进程内缓存 30s 单飞（`config/search.yaml` 的 `reference_cache_ttl_seconds`，0 关闭）、向量召回前 `rollback` 释放连接、搜索日志进程内缓冲 + 后台批量写（参数 `search_log_flush_batch=200` / `search_log_flush_interval_seconds=1.0` / `search_log_max_buffer=5000`，每批 ≤200 条，`SET LOCAL synchronous_commit = off`，满丢弃计数、失败计数）、`search_log_flush_loop` 定时落库任务；`routers/public.py` 搜索接口返回前 `rollback` 结算请求连接再注册后台日志任务；`main.py` lifespan 启动定时任务、停机取消并写完剩余缓冲。**前端**：`lib/page-html-cache.ts`（档案/需求卡页面 HTML 缓存 300s，单飞、默认 64 条、降级页 5s）、`lib/ssr-data-cache.ts`（`ssrCacheGetOrLoad` 单飞；簇详情元数据 30s、搜索接口结果 30s，只缓存成功结果）；`app/product/[id]/page.tsx`、`app/cluster/[id]/page.tsx` 渲染缓存 + `dangerouslySetInnerHTML`，降级判定覆盖整页失败与证据接口失败；`app/search/page.tsx` 结果缓存 30s；六个组件 `Link`→原生 `<a>`（eslint 仅这六文件关闭 `no-html-link-for-pages`）。**配置**：`docker-compose.yml`（api 8 进程、postgres `max_connections=200`、frontend 全部缓存/超时环境变量）、`.env.example` 同步；`config/search.yaml` 新增参考表与搜索日志 6 个键 |
| 测试 | 后端新增 **15 项**（375 → **390 passed**；`test_config.py` 3 项：池参数默认/覆盖/非法值；`test_public_search.py` 12 项：参考表缓存/TTL=0、8 并发单飞、向量前释放连接、后台写日志、请求会话释放、日志批量、后台写失败不抛错、定时落库、lifespan 停机落库、批次上限与丢弃计数、取消时批次放回缓冲、嵌入不可用返回 200），关键包分支覆盖率 **90%**（门槛 85%）；ruff/format/mypy 全绿。前端 `npm run lint` / `typecheck` / `test:cache`（**10 项**）/ `build` 全绿；Playwright E2E **31 passed**（最终镜像）；`docker compose config --quiet` 通过 |
| 独立审查 | 第 1 轮 0 Blocker / **5 Major（F1–F5）/ 4 Minor（F6–F10）**全部按建议修复；第 2 轮增量复审 **0 Blocker / 0 Major / 8 Minor（R1–R8）**，结论“可合并”，8 条已全部处置（R1 取消兜底、R2 定时任务多批+终止条件、R3 测试合法配置+取消测试、R4 ttl=0 先判、R5 测试放宽+降级纯函数抽离、R6 压测证据补强、R7 文档/计数回填、R8 历史修订指针），明细见 `docs/review-log.md`“Hotfix C 独立审查” |
| 压测复测 | 最终构建（复审 R1–R5 修复后）200 VU × 5 分钟：首页 P95 **89ms**、档案页 **196ms**、需求卡页 **193ms**、搜索页 **433ms**、搜索 API **73ms**（verify 110 / explore 51 / fallback 49ms），五场景错误率 **0%**；低并发带响应体冒烟五场景 64/64 checks；200 VU × 30s 带响应体内容断言首页/档案/需求卡/搜索页 checks 全部通过（无降级页）；14 个阶段前后端错误日志计数全为 0（`benchmarks/k6-m3.md §7`、`benchmarks/k6-m3-final-checks.txt`、`benchmarks/k6-m3-rerun.tsv`） |
| 新增技术债 | TD-074（日志缓冲 + 定时落库 + `synchronous_commit=off` 的丢失边界与计数）、TD-075（参考表 30s 每进程缓存）、TD-076（参考表锁无超时 / reset 仅测试）；TD-068 已完成；TD-069 更新（缓存单测已补） |
| 清理 | 压测/E2E 写出的测试行与 Redis 纠错总闸键每次跑后清理（`search_log` 基线 271 行、`feedback` `e2e-` 0 行） |
| 待办 | 已合并 main `713a7ad`，main 推送 CI（run 52712051685）success；D17 P5 / review-log / handoff / spec / README 已回填（本分支）；下一步 M3 收口确认后进入 M4 |

### 1.17 M3 收口验收（2026-12-30，**负责人已确认收口**）

| 项 | 结果 |
| --- | --- |
| 验收记录 | `docs/milestone-M3-closure.md`：M3 收口条件 5 项全部达标、DR-031~034 共 20 条 GWT 逐条核对、D17-P1~P5 闭环、里程碑级验证（后端 391 passed / 关键包分支覆盖率 **93%**（全量 app 90%，TD-072 修复后提高）/ E2E **32 passed** / k6 五场景达标 / alembic 0003 head 无漂移 / 7 容器 healthy / 文档一致） |
| 技术债评审 | 77 条全部有处置（已完成 16 / 已采纳 34 / 已延后 26 / 已拒绝 1）；本轮 TD-005、TD-072 → 已完成；TD-010/017/025 补收口复核；TD-077（原 30 条 Minor 明细未落盘）经负责人 2026-12-30 确认接受替代处置口径并关闭 |
| 补充独立复审 | 收口前对当前 M3 代码做独立复审（结果见 `docs/review-log.md`“M3 收口前补充独立复审”）：无红线级 Blocker；2 个 Major 已修（F1 所有无证据兜底统一给关注按钮+纠错入口并新增 E2E；F2 embeddings 改为 `service_started` 不拖垮整站）、F3 覆盖率配置由本分支 PR CI 复核、F4 TD-077 待负责人确认、F5/F8 文档已修正、F6–F8 非阻断项记入收口记录 §8 |
| 负责人确认 | 2026-12-30 已确认（“都按你说的做”）：① 授权合并 PR #51（已合并 main `6ba7032`，main CI run 52726576714 success）；② **确认 M3 收口**；③ 接受 TD-077 替代处置口径并关闭；确认记录与 PR #52（`cda1cdd`）已落盘；下一步进入 M4 DR-041 |

### 1.18 DR-041 鉴权登录设计简报（2026-12-30，待负责人确认 K1–K8）

| 项 | 结果 |
| --- | --- |
| 设计简报 | `docs/design-briefs/DR-041.md`：目标与 GWT-1~5、现状（表已建好无迁移、已有 1 个 admin、前端无登录页/代理）、方案总览（Next 同源代理 + httpOnly Cookie + HS256 access JWT 2h + 不透明 refresh 7d 落 SHA-256 + `/api/admin` 中间件 + JSONL 审计）、接口契约、候选方案对比（认证接入/刷新令牌形态/权限校验位置/审计承载/用户来源/管理员初始化）、实现顺序与 TDD 清单、测试策略、预判技术债、4 个业务场景示例 |
| K1–K8 待确认 | K1 普通用户自注册（推荐开放 `/api/auth/register` 自动登录、role 固定 user）vs 仅 CLI/管理员开户；K2 是否加 `/api/auth/me` + `/login`、`/register`、最小 `/admin` 壳（公共页面渲染本期不改，登录入口随 DR-042）；K3 Cookie 方案（`dr_access` Path=/ 2h、`dr_refresh` Path=/api/auth 7d，HttpOnly/SameSite=Lax/Secure=COOKIE_SECURE，Next 同源代理）；K4 新增 CLI `users ensure-admin`；K5 审计 `logs/audit.jsonl`（JSONL 仅追加，DR-045/047 再评估 DB 表）；K6 锁定 5 次/15min、第 6 次起 429、刷新每次轮换滑动 7 天；K7 HS256 access 2h + refresh 不透明落库、`/api/admin/*` 中间件每请求查库校验 active/role；K8 邮箱归一/密码 8–72 字节/未知邮箱与错误密码同 401/停用 403 |
| 静态约束（已写进简报） | `backend/app/**/*.py` 不得出现主题种子关键词字面量（如「账号」「授权」等），代码/日志/错误文案用替代措辞；令牌不入 localStorage/响应体/日志；无 HTTPS 已知风险 TD-001 |
| 预判 TD | 自注册无邮箱验证/无限流；登出后 access 最长 2h 有效；审计 JSONL 无轮转/180 天保留；过期 session 行不清理；无后台踢下线界面（服务层留 `revoke_user_sessions`） |
| 下一步 | 本简报提 PR → **等负责人逐项确认 K1–K8**（确认前不写生产代码）→ 从 main 拉代码分支按数据→接口→界面 TDD 开发 → 独立审查（高风险：越权/状态机/Cookie/审计）→ PR |

### 1.19 DR-041 鉴权登录做到哪了（2026-12-30，已合并 PR #54 → main `abec1f5`）

| 项 | 结果 |
| --- | --- |
| 范围 | **数据/配置**：`config/auth.yaml` + `auth_config.py`（锁定 5 次/15 分钟、bcrypt cost 12、密码 8–72 字节、Cookie 名/路径、审计路径）；`app/audit.py`（JSONL 只追加）；`app/auth_tokens.py`（bcrypt、HS256 JWT sub/role/typ/iat/exp/jti、不透明 refresh + SHA-256、邮箱/密码规则）；`app/errors.py`（统一错误体 helper）。**接口**：`services/auth.py`（登录锁定状态机、注册、刷新原子轮换、登出、`me`、`revoke_user_sessions`）；`routers/auth.py`（`/api/auth/register|login|refresh|logout|me`）；`main.py` 注册路由 + `/api/admin/*` 中间件（游客 401、非管理员/停用 403 + `admin_access_denied` 审计、角色每请求查库）；CLI `users ensure-admin`（复用 `resolve_operator_admin`）。**前端**：`lib/auth-proxy.ts`（安全 next/同源/JSON/体积/严格 UTF-8）、`app/api/auth/[action]/route.ts`（同源代理，透传 Cookie/Set-Cookie，204 无 body）、`lib/auth-server.ts`、`components/LoginForm|RegisterForm|LogoutButton.tsx`、`app/login|register|admin` 页面。**配置**：`.env.example`/`docker-compose.yml` 透传 `AUTH_MAX_BODY_BYTES`（默认 4096）；`.github/workflows/ci.yml` 前端单测改为 `npm run test:unit` |
| 测试 / 门禁 | 后端新增 27 项（`test_auth_units.py` 9 + `test_auth.py` 17 + `test_config.py` 1，全量 **418 passed**），关键包分支覆盖率 **93%**；ruff/format/mypy 通过；前端 lint/typecheck/`test:unit`（16 项：缓存 10 + 鉴权代理 6）/build 通过；Playwright E2E **38 passed**（新增 `auth.spec.ts` 6 项：未登录 /admin 跳登录带 next、注册→自动登录→普通用户 403→退出、登录错误提示与成功（含代理本地拒绝 trace_id）、安全 next、连续 5 次错误后锁定倒计时提示、管理员壳（临时测试管理员，跑后清理））；`docker compose config --quiet` 通过 |
| GWT-1~5 证据 | GWT-1 连续 4 次错 401、第 5 次置 `locked_until≈now+15min`、第 6 次正确密码 429+Retry-After、到期正确登录 200 并清零；GWT-2 刷新返回新 refresh 且旧 session `revoked_at` 非空、旧 token 重放 401、并发刷新只成功一次；GWT-3 普通用户 `/api/admin/clusters/1/publish` 403 + `audit.jsonl` 记录（trace_id 与响应头一致、不含 token/邮箱），游客 401、伪造 role=admin 仍按库判定 403、管理员放行 404；GWT-4 `password_hash` `$2b$12$`、无明文密码在库/响应/审计、响应体不含令牌；GWT-5 登出 204、session 撤销、清 Cookie、旧 refresh 401、重复登出幂等 |
| 关键偏差/坑 | ① 后端代码/日志/错误文案避开主题种子关键词字面量（如「账号」「权限」「密码错误」等），改用「用户」「角色」「邮箱或密码不正确」；② 刷新令牌 Cookie Path=/api/auth，访问令牌 Path=/；③ 登出代理 204 不能传空串 body（`new NextResponse(null)`），否则 Response 构造抛错变 502；④ `/api/admin` 中间件注册在 trace_id 中间件之前（trace 外层先跑），403 响应与审计 trace_id 一致；⑤ 登录锁定分支 `SELECT ... FOR UPDATE` 后未写库需 `rollback` 释放行锁；⑥ 测试用 `APP_RUNTIME_DIR` 临时目录隔离 `audit.jsonl`，E2E 产生的 `e2e-*@example.com` 用户/会话与 `logs/audit.jsonl` 已清理；⑦ 公开页面缓存不改，登录入口与收藏按钮随 DR-042；⑧ 独立审查首轮 0 Blocker / 2 Major / 11 Minor 修复后复审 0 Blocker / 0 Major / 4 Minor，已全部修复：M1 注册/登录/CLI 邮箱比较统一 `lower(email)`（旧库大写邮箱可登录、`ensure-admin` 归一后入库）；M2 API 启动加载校验 `config/auth.yaml`，`JWT_SECRET` ≥32 字节、`ACCESS_TOKEN_MINUTES` 1–1440、`REFRESH_TOKEN_DAYS` 1–365 启动即校验；Minor 补 429 剩余分钟提示、鉴权响应 `Cache-Control: no-store`、代理本地拒绝统一 `{code,message,trace_id}`、删除用户/路径变体 401/403、guard 查询失败 503+审计、JWT 拒绝 Unicode 数字/超长 sub/越界时间戳、Cookie Secure 开关测试、e2e 锁定用例、代理允许 refresh/logout 空 body、guard 503/no-store/密钥不外泄测试、完整审查记录落盘；前端刷新接线登记 TD-083 |
| 新增技术债 | TD-078 自注册无邮箱验证/来源限流；TD-079 登出后 access 最长 2h 有效；TD-080 审计 JSONL 无轮转/保留自动化（含同步写/匿名 401 放大）；TD-081 过期/撤销 session 行不清理；TD-082 无后台踢下线/停用界面（服务层留 `revoke_user_sessions`）；TD-083 前端自动刷新未接线（DR-042 接入） |
| 未验证/遗留 | 未做 200 VU 压测（登录不在 M3/M4 在线性能门槛内；bcrypt cost 12 单次约 0.35s，已 `asyncio.to_thread` 避免阻塞）；管理员壳 E2E 依赖临时测试管理员（环境变量），默认跳过；未上线 |
| 下一步 | ✅ 负责人授权后 squash 合并 main `abec1f5`，feature 分支已删，main 推送 CI（run 52769454585）success；下一步进入 DR-042 收藏与反馈（含账号删除，接入 `revoke_user_sessions` 与前端刷新 TD-083） |

### 1.37 DR-054 证据包导出/分享做到哪了（2027-01-03，已合并 main `0bcb9d3`，PR #89）

| 项 | 结果 |
| --- | --- |
| 范围 | **后端**：迁移 `0010` 新增 `export_share`（token_hash 唯一、expires_at > created_at CHECK、cluster/creator FK CASCADE、索引）；`config/export.yaml` + `export_config.py`；`services/opportunity_export.py` 生成 Markdown/JSON（`[E{id}]`、来源链接、≤60 字摘要、标签、数据截止/方法论）、分享创建/列表/撤销/公开读取（token 仅存 SHA-256、30 天可撤销、配额 20、过期/撤销/簇下架归档 404、实时读取已发布简报）；`routers/opportunity_export.py`（导出/分享/公开配置）、`routers/shared_opportunity.py`；`log_redaction.py` 对 `uvicorn.access` 分享路径 token 脱敏；`export_log` 记录 markdown/json/pdf/share/share_revoke + 审计。**前端**：机会简报操作条（导出 Markdown/JSON、复制、打印、生成/撤销分享、有效期 7/30/90 天）、`/opportunity/[id]/print` 打印视图、`/share/opportunity/[token]` 只读分享页、Next 同源代理 `/api/opportunity-exports`、`/api/opportunity-shares`、`/api/opportunity-shares/[id]`、`/api/export-config`。PDF 走浏览器打印（TD-112） |
| 独立审查 | 第 2 轮 0B/2M/6m（路径配置不能生效、enabled 未驱动前端）全部修复；第 3 轮 **0B/0M/9m**（文档残留/计数、导出摘要防御截断、撤销行锁、关闭态/边界测试、上海时区日期、日志脱敏正则、URL 控制字符、延迟分享列表请求；打印页关闭态未单独 E2E 为剩余 Minor），另补聚焦复审 Minor 已明确打印页记录口径并登记 TD-117；结论“可以进 PR”，明细见 `docs/review-log.md` |
| 门禁 | 后端全量 **682 passed**（新增 18 项）；关键包分支覆盖率 **88%**；ruff/format/mypy 全绿；前端 lint/tsc/24 单测/build；E2E **58 passed / 9 skipped**（DR-054 spec 3 项）；迁移 head `0010`；`alembic check` 无漂移；PR #89 CI 四 check success（run 53349712539）、main 推送 run 53350176274 success |
| 已知边界 | PDF 仅浏览器打印（TD-112）；分享公开只读无密码（TD-113）；过期分享行不自动清理（TD-114）；分享实时读取已发布简报（TD-115）；导出不可自定义章节（TD-116）；网关分享路径日志脱敏待层 3（TD-117）；**未上线** |
| 下一步 | DR-055 每周变化摘要 → DR-056 对比模式与数据源扩展；M5 收口需补 AI 评估/压测/全量验证 |

**场景示例**：产品经理登录打开某已发布簇的机会简报，点击“导出 Markdown”下载 `demand-radar-opportunity-32.md`（含结论、3 条带 `[E...]` 来源链接的 ≤60 字摘要与已批准标签、数据截止 2026-12-31），`export_log` 新增 `markdown` 行；再点击“生成只读分享链接”选择 30 天，得到 `http://<IP>:<PORT>/share/opportunity/<token>` 并复制给同事；同事未登录打开看到只读简报（无导出/编辑按钮、`noindex`）；产品经理撤销后同事刷新为 404。运营侧若把 `config/export.yaml` 的 `enabled` 设为 false 并重启，操作条显示“暂未开放”，打印页显示关闭态，API 返回 503。

### 1.36 DR-053 结构化需求标签做到哪了（2027-01-03，已合并 main `394caf0`，PR #87）

| 项 | 状态 |
| --- | --- |
| 功能点 | 从已发布簇冻结成员证据离线抽取 7 类结构化标签（任务场景/触发时机/现有替代/迁移意图/功能诉求/支付意愿/人群细分），人工审核/合并后回填机会简报 |
| 数据/API | 迁移 `0009` 新增 `evidence_tag`（7 类 CHECK、value/quote 长度 CHECK、唯一键、审核人/时间、FK CASCADE/SET NULL）与 `evidence_tag_processed`（`status ∈ success/rules_only`、`tag_count >= 0` CHECK）；后台 `GET/PATCH/POST /api/admin/evidence-tags*`；公开机会简报 `structured_tags` 仅聚合 approved |
| 抽取 | `config/evidence_tags.yaml` + `prompts/evidence_tags.md`；只送脱敏 `summary_60`、不送 `body`；规则预筛先落库，LLM 批处理逐批提交；`evidence_id`/`quote` 子串/长度/HTML 控制字符护栏；失败批回滚不标记；规则-only 写 `rules_only` 不阻塞后续 LLM 补抽；模型默认 `LLM_MODEL_FAST`、温度取 `LLM_TEMPERATURE`；trace 记模型/提示词版本/耗时/拒绝数/citation_ok |
| 前端/CLI | `/admin/tags` 待审核/已批准/已拒绝列表、批准/拒绝、同义合并；机会简报“结构化需求标签”区（附证据 ID 链接），`segment` 补充“谁最痛”，`workaround/switching_intent` 补充“现有替代”；CLI `python -m app.cli tags extract --limit N [--no-llm]`（已接入 `_dispatch`） |
| 评估 | `evals/evidence_tags.jsonl`（20 黄金 + 3 对抗）+ `evals/run_evidence_tags.py --dry-run/live`；格式/引用 100%（`rejected==0`）、语义 ≥85%、对抗 raw/已接受标签均不得含禁词；自测覆盖伪造 evidence_id/quote 与混合响应 |
| 独立审查 | 第 1 轮 1B/6M/10m；第 2 轮 2M；第 3 轮 2M/11m；第 4 轮 1B/1M/3m（发现 `tags` 未接 `_dispatch`、对抗判定短路）；第 5 轮 **0B/0M 可进 PR**；明细见 `docs/review-log.md` |
| 门禁 | 后端全量 **664 passed**（新增 29 项）；关键包分支覆盖率 **88%**（门槛 85%）；ruff/format/mypy 全绿；前端 lint/tsc/24 单测/build；E2E **55 passed / 9 skipped**；迁移 head `0009`；eval dry-run 20 黄金 + 3 对抗 |
| 已知边界 | 仅用 `summary_60` 抽取（TD-108）；同义合并靠人工（TD-109）；标签无时效衰减（TD-110）；证据 ID 仅跳簇页未直达来源/375px 多 ID 溢出风险（TD-111）；`scene_tags` 与数据缺口口径仍按人工标签（TD-105）；未跑 live 评估批次；**未上线** |
| 下一步 | DR-054 证据包导出/分享 → DR-055 每周变化摘要 → DR-056 对比模式与数据源扩展 |

**场景示例**：运营在后台运行 `tags extract --limit 50`，证据摘要“广告太多，已经换用 iCost 了，愿意付费去广告”先由规则抽出“迁移意图=已经换用 iCost”“支付意愿=愿意付费去广告”，LLM 再补“功能诉求=无广告版”；标签全部为 `pending`。运营打开 `/admin/tags` 核对 ≤60 字 quote 与证据摘要，批准其中 2 条、拒绝 1 条。产品经理打开该簇机会简报，在“结构化需求标签”看到已批准标签与证据 ID；未审核/已拒绝标签和草稿簇均不出现在公开页。

### 1.35 DR-052 机会简报做到哪了（2027-01-02，已合并 main `cb1bfa9`，PR #85）

| 项 | 状态 |
| --- | --- |
| 功能点 | 已发布簇 → 独立 `/opportunity/[id]` 决策页：优先验证/持续观察/暂不投入 + 置信度 + 数据缺口；为什么现在、谁最痛、现有替代、竞品缺口、可切入角度、反证与风险、下一步验证、3–5 条证据 |
| 数据/API | 无新表、无迁移；`GET /api/opportunities/{cluster_id}` 公开只读；只认已发布+最新 `cluster_version`，草稿/归档/缺快照 404；不返回 `evidence.body`；Redis 300s；`recent_scope` + `coverage_*` 标记 |
| 判定 | `config/opportunity.yaml` 阈值；无人群/场景标签或无趋势 → 低置信度；反证在风险区提示、不算数据缺口；`why_now` 按同品类同主题在架产品 live `evidence` 统计，避免发布簇冻结导致“最近新增”恒 0 |
| 前端 | `/opportunity/[id]` SSR + 页级 HTML 300s + meta 30s；需求卡“生成机会简报”入口；首屏判断条；375px 无横向溢出；覆盖不足时显示“数据止于 X/样本区间不足” |
| 独立审查 | 首轮 0B/5M/11m；修复窗口锚点/反证语义/置信度/重复查询/测试；复审又发现 A.2.5 覆盖标记、测试真实性/过滤覆盖，全部修复；最终 **0B/0M 可进 PR** |
| 门禁 | 后端全量 **635 passed**；关键包 88%；ruff/format/mypy 全绿；前端 lint/tsc/24 单测/build；E2E **54 passed / 9 skipped**（新增 opportunity 1 项；跳过为既有 admin 夹具）；无迁移 |
| 已知边界 | 替代/竞品缺口仍为推断；JTBD/迁移意图/功能请求待 DR-053；v1 无导出/分享（DR-054）；分类覆盖用 min/max 会掩盖部分产品陈旧（TD-107）；未上线 |
| 下一步 | PR #85 已合并；下一步 DR-053 结构化需求标签 → DR-054 证据包导出/分享 → DR-055 变化摘要 |

**场景示例**：产品经理在需求卡点“生成机会简报”；首屏看到“优先验证 / 低置信度”，并明确“人群/场景未标注、趋势样本不足”；“为什么现在”按数据截止显示同品类同主题最近 7 天新增条数，若同品类数据止于 X 则标“样本区间不足”；下方竞品缺口、反证、验证动作和 3 条低星证据均可点回来源。他不会再拿“0 条新增”误读成市场没变化，也不会把“优先验证”当成立项结论。

### 1.34 DR-049/050/051 监控词、实时联想、异步补采做到哪了（2027-01-02，已合并 `e9328e8` / `e39aff7` / `9869f37`）

| 项 | 状态 |
| --- | --- |
| 功能点 | DR-049 监控词：登录用户 ≤5 词，每日百度+360 公开联想命中写 `watch_hit`，`/account/watches` 站内列表，后台可禁用；DR-050 实时联想：搜索 fallback/空态登录用户点击后四源并行、3s 总预算、Redis 缓存/限流/熔断，不写库；DR-051 异步评论补采：202 任务 + 轮询，iTunes 前 3 App ×1 页、≤20 条 ≤60 字摘要，owner-only、7 天可见、不写核心表 |
| 数据 | DR-049 迁移 `0007` `watch_keyword`/`watch_hit`（唯一键、CHECK、FK CASCADE）；DR-051 迁移 `0008` `on_demand_job`/`on_demand_item`（状态机、配额、owner、过期、摘要 ≤60、FK CASCADE）；本地 dev 库已到 `0008` head，`watch_keyword`/`on_demand_job` 均 0 行 |
| 后端 | DR-049 `watch_config.py` + `config/watch.yaml` + `services/watch_keywords.py` + `routers/watch.py`（创建/删除 Redis 每日写配额、Idempotency-Key 同词幂等、后台 PATCH 审计、日批单词独立事务、账号删除 CASCADE）；DR-050 `live_probe_config.py` + `config/live_probe.yaml` + `services/live_probe.py` + `routers/live_probe.py`（四源并行、单源失败跳过、全失败/空源 degraded、10min 缓存、10/分钟+30/小时、429/403 熔断 300s、不写 DB/搜索日志）；DR-051 `on_demand_config.py` + `config/on_demand.yaml` + `services/on_demand.py` + `routers/on_demand.py`（202、进程内后台任务、stale 恢复 + TaskRun 关闭、1 活跃/3 日/50 全局、7 天过期 404、只写临时表） |
| 前端 | `/account/watches` + `WatchKeywordManager`（新增/删除/最近命中/上限与错误态）；搜索 fallback/空态 `LiveProbePanel`（点击才请求、游客 401 登录入口、429/degraded/缓存文案、结果词跳现有搜索、375px）；面板下 `OnDemandCollector`（创建任务、按 `poll_seconds` 轮询、≤60 字摘要、来源外链、空结果/失败/429/401 文案）；Next 同源代理 `/api/live-probe`、`/api/on-demand-jobs`、`/api/watch-keywords` |
| 独立审查 | DR-049 最终 **0B/0M**；DR-050 首轮 0B/2M/10m（429 状态丢失、代理超时无余量）修复后 **0B/0M**；DR-051 首轮 0B/5M/10m（stale/配额、TaskRun、空语义、配置死键、测试）修复后 **0B/0M** |
| 门禁 | 后端最终全量 **615 passed**；关键包分支覆盖率 **88%**（CI 门槛 85%）；ruff/format/mypy 全绿；前端 lint/tsc/24 单测/build；Playwright **53 passed / 9 skipped**（跳过为既有 admin 夹具；实时/补采外部请求全部 mock，不访问真实外网）；迁移 head `0008`；PR #80/#81 main CI success，PR #82 合并 `9869f37` |
| 已知边界 | 监控词只查百度+360 且命中依赖公开联想可用性；实时联想不承诺上游不被限流、熔断为全局单键；补采在 API 进程内执行、重启中断靠 stale 恢复（TD-099），过期行不物理清理（TD-100），摘要 PII 未过滤（TD-101），全局配额无 advisory lock/无幂等键（TD-102），实时联想熔断单键/客户端复用/过滤配置漂移（TD-103）；iTunes 搜索结果质量仅作临时参考；三点均不进入榜单/搜索证据/指标 |
| 下一步 | 本文档回填 PR → 比赛演示（首页 → 搜索 → 实时联想 → 补采 → 收藏/反馈）→ 二期再评估补采任务队列化、摘要 PII 过滤、监控词命中历史与过期清理 |

**场景示例（比赛演示，一个完整闭环）**：产品经理登录后打开 `/account/watches`，添加“宠物殡葬”，页面提示“每日 03:00 后更新，命中会在这里出现”。他回到首页搜索“宠物殡葬”，现有证据不足，页面给出 3 个最接近簇；他点“实时探一下”，2 秒内看到百度/360/搜狗/B 站返回的“宠物殡葬服务”“宠物火化机构”等词，面板明确写“实时公开联想，未入库；不是搜索量”。他点“补采相关 App 评论”，任务返回 202，页面每 2 秒轮询；十几秒后显示最多 20 条来自 iTunes 前 3 个 App 的公开评论摘要（每条 ≤60 字、带星级/日期/来源链接），标注“临时结果，7 天后不再展示，未进入榜单与指标”。他点某条来源链接回到 App Store 原页，再把其中一条摘要复制进自己的需求文档；整个过程不展示评论正文，也不把补采结果混入公开证据库。

### 1.33 DR-048 需求探针做到哪了（2027-01-02，已合并 main `3d0ef8c`，PR #78）

| 项 | 状态 |
| --- | --- |
| 功能点 | 三模板（有没有一个 App / 小程序 / 网站可以）× 百度/360/搜狗/B 站公开免登录联想 → 原始写 `suggest_term` → 清洗聚合 `demand_probe` → `/demand` Top 20 + 首页入口/Top 3 + 搜索兜底；并入每日 `collect_suggest`（不新增第 9 步） |
| 数据 | 迁移 `0006`：`demand_probe`（唯一 normalized_term、来源数/排名/窗口天数/首末日期/原始样例、排序索引）；`alembic heads` = `0006` |
| 后端 | `config/demand_probe.yaml` + `demand_probe_config.py`；四源适配器（百度 GB18030、搜狗 GB18030 + JSONP 尾部参数、360/B 站 JSON；结构异常 FetchError；无 Cookie；原始词 200 字截断）；规则清洗（25+ 前缀、黑名单、命中计数日志）；`GET /api/demand-probes`（独立 COUNT、Cache-Control 300s、pg_trgm 关联已发布簇）；TaskRun trace_id + 异常 rollback |
| 前端 | `/demand` 深色 Top 20（来源/排名/窗口内出现天数/首末日期/关联证据/搜索互链/关注入口）、首页入口 + Top 3 预览、搜索空态/降级/无结果兜底、更新日志四源中文标签 |
| 独立审查 | 首轮 0 Blocker / 4 Major / 10 Minor；4 Major（UTC 更新日、first_seen 跨窗口、trace_id/rollback、真实清洗）修复后增量复审 **0 Blocker / 0 Major** |
| 门禁 | 后端全量 **557 passed**；关键包分支覆盖率 **88%**；ruff/format/mypy 全绿；前端 lint/tsc/24 单测/build；E2E **48 passed / 9 skipped**（既有 admin 夹具）；PR #78 CI 四 check 全绿，main CI run 53172135258 success |
| 真实数据 | 四源真实响应成功；本机采集原始 94 条、清洗后 56–60 条需求句；`data_updated_at` 按 Asia/Shanghai 业务日 |
| 已知边界 | `source_count` 常为 1（TD-095）；关联证据 pg_trgm 近似/O(探针×簇)（TD-096）；旧行不清理（TD-097）；公开联想无 SLA（TD-098）；未做 200 VU；**未上线** |
| 下一步 | 本文档回填 PR → 比赛演示（`/`、`/demand`、搜索闭环）→ 二期评估语义归并/真实搜索量 |

**场景示例（比赛演示）**：产品经理打开首页，点“需求探针 DEMAND PROBE →”进入 `/demand`；首屏看到“搜索意图覆盖，不是搜索量”。他看到“录入门禁卡”（360 #4、窗口内出现 1 天），点“在现有证据里搜”跳到 `/search?q=录入门禁卡`。搜索页给出最接近的已发布需求簇/证据，或明确告知暂无直接证据并给兜底；他回到 `/demand` 点底部“我要关注这类问题”，登录后写入运营候选池。整个过程不展示任何评论正文，需求句和数字均来自规则/SQL。

### 1.32 DR-048 需求探针设计简报（2027-01-01，K1–K6 已确认）

| 项 | 结果 |
| --- | --- |
| 设计简报 | `docs/design-briefs/DR-048.md`：三个需求模板（有没有一个 App/小程序/网站可以）× 四源公开联想（百度/360/搜狗/B 站）→ 清洗/去噪 → `demand_probe` Top 20 → `/demand` 页面与搜索互链 |
| 关键推荐 | K1 三模板四源，B 站补充，抖音/微博/知乎无稳定免登录接口不接；K2 迁移 0006 `demand_probe` 聚合表 + 原始 `suggest_term`；K3 规则清洗/黑名单/来源覆盖+排名+连续天数排序，不调模型，明确“搜索意图覆盖不是搜索量”；K4 `/demand` + 首页入口 + 搜索互链；K5 并入现有 `collect_suggest` 步骤，不新增第 9 步，单源失败 partial、全失败 degraded；K6 10 天、E2E mock 外部、不接搜索量/付费/登录态 |
| 下一步 | ✅ 简报 PR #77 已合并；K1–K6 已确认，实现见 §1.33（PR #78 / main `3d0ef8c`） |

### 1.31 DR-047 采集目录管理做到哪了（2027-01-01，已合并 main `0fbd2b5`，PR #72）

| 项 | 结果 |
| --- | --- |
| 范围 | 迁移 `0005` product 采集状态三列；`catalog_config.py` + `config/catalog.yaml`；`collector/appstore.py` Search/探针；`services/catalog.py`（search/add/update/start/backfill/list）；`collection.collect_appstore_reviews(standalone=True)`；`evidence.normalize_raw_ids`；`routers/admin_catalog.py` + schemas；CLI products add/list/disable/enable/set-category；`/admin/catalog` 前端与代理白名单 |
| 关键行为 | Search + 第 1 页探针（并发 3/8s/整体 20s/50 条封顶/缓存）；收录重新 lookup + 品类校验 + 唯一 trackId 查重 + 稀疏/样本未知 409 确认；停用只改 `collect_enabled`；补采 `catalog_backfill`（source=admin_catalog）standalone 采集 + 定向归一化，不动每日游标；审计 add/enable/disable/category/note；同产品 advisory lock + stale 互斥 |
| 测试 / 门禁 | 新增 20 项（`test_catalog.py` 12 + `test_catalog_units.py` 6 + 迁移 2），全量 **535 passed**；关键包分支覆盖率 **88%**（全量 app 88%，CI 门槛 85%）；ruff/format/mypy 与静态词表/意图种子词扫描通过；前端 lint/typecheck/`test:unit` 24/build 通过；E2E **52 passed / 1 skipped**（新增 `admin-catalog.spec.ts` 2 项，外部搜索/收录 mock，不污染 dev 库）；`alembic` 0005 head |
| 关键技术点/坑 | ① 补采 task_run 必须保留 source=admin_catalog（collection task_run_id 分支曾覆盖为 appstore_review，已修并加断言）；② 收录扫描静态主题词，服务/路由文案用“收录”而非“加入”；③ `catalog_backfill` 监控项 kind=pipeline，避免污染更新日志 source_added；④ E2E 搜索/收录全部 route mock，避免真实 iTunes 和产品表污染；⑤ 目录变更先 commit 再写审计（审计失败只告警，非事务一致；崩溃可能缺一条审计，运营变更以 DB 为准）；⑥ `catalog_backfill` task_run 的 error_message 先存 `{product_id,track_id}`，采集成功/失败后被 collection 的 issues 覆盖，产品关联以 `trace_id=catalog:<id>` 和 product 状态为准 |
| 新增/更新技术债 | 新增 TD-093（API 进程内补采不持久，stale 重试）、TD-094（第 1 页探针近似/50 条封顶）；合计 94 条（已完成 31 / 已采纳 32 / 已延后 30 / 已拒绝 1） |
| 未验证/遗留 | 待独立复审；未做 200 VU（后台低频）；真实 iTunes 搜索/收录未在 E2E 访问（MockTransport/路由 mock）；主题/缺口分等次日 03:00；未上线 |
| 下一步 | ✅ PR #72 已合并 main `0fbd2b5`；M4 已按比赛豁免收口（`docs/milestone-M4-closure.md`）→ 进入层 3 比赛演示准备 |

### 1.30 DR-047 采集目录管理设计简报（2027-01-01，K1–K6 已确认）

| 项 | 结果 |
| --- | --- |
| 设计简报 | `docs/design-briefs/DR-047.md`：GWT-1~6；后台搜 App → 候选评分/评分数/近 30 日/覆盖 → 加入/停用/启用/改品类 → 单产品首次补采 → 目录状态；候选方案对比、迁移 `0005`、接口/CLI/页面、测试与风险 |
| 关键推荐 | K1 iTunes Search + 评论第 1 页探针（并发 3/30 日/50 条封顶/缓存）；K2 `product` 加 `last_collected_at/status/error` 三列 + 迁移 0005；K3 首次补采只做 standalone 采集 + 定向归一化（5 分钟只承诺档案页可访问/证据/覆盖，主题与缺口分等次日 03:00）；K4 停用只关 `collect_enabled`、重复返回已存在、稀疏 409 可确认、品类必填且启用；K5 API/CLI 共用 `services/catalog.py` + 四类审计；K6 `/admin/catalog` + 代理白名单，E2E mock 外部搜索/加入，不做 200 VU/文件上传/批量导入 |
| 下一步 | 本简报 PR → **等负责人逐项确认 K1–K6（确认前不写生产代码）** → 从 main 拉 `feature/DR-047-catalog-admin`，按数据→接口→界面 TDD 开发 → 独立审查（中风险：批量误加入/重复/停用误删/外部搜索限流）→ PR |

### 1.29 DR-046 每日调度做到哪了（2027-01-01，已合并 main `d8f0a6a`，PR #69）

| 项 | 结果 |
| --- | --- |
| 范围 | `config/daily.yaml` + `daily_config.py`；`collector/suggest.py` + `services/suggest.py`；`services/product_refresh.py`；`services/daily_pipeline.py`；`scheduler.py`/`worker.py` 常驻循环；CLI `daily run/status`；`config/collector.yaml` suggest 段；`config/tasks.yaml` daily_collect + suggest_baidu 监控项；`main` 启动加载 daily 配置；无新迁移 |
| 编排 | scheduler 业务时区 03:00 创建 `daily_collect` 父 task_run（source=scheduler，不跑长任务）；worker 轮询领取并执行八步（产品刷新 → 评论采集 → 联想采集 → 归一化 → 嵌入 → 归类 → 归簇+指标 → 更新日志）；每步复用既有 service 并保留自己的 task_run；failed 停止后续、partial/degraded 继续；父 JSON 记录步骤状态/耗时/子任务；worker 重启跳过已完成步骤；业务日判重 |
| 测试 / 门禁 | 新增 40 项（`test_daily_units.py` 8 + `test_daily_pipeline.py` 28 + `test_suggest_collector_units.py` 4），全量 **516 passed**；关键包分支覆盖率 **90%**（全量 app 89%，CI 门槛 85%）；ruff/format/mypy 与静态词表/意图种子词扫描通过；前端 lint/typecheck/`test:unit` 24/build 通过；E2E 50 passed / 1 skipped（跳过为既有 `admin-clusters` 门禁满足夹具缺失，本点无新增页面）；`alembic` 仍 0004 head |
| 关键技术点/坑 | ① scheduler 只入队，worker 执行，避免 256m scheduler 跑嵌入/归簇；② 父任务复用 task_run + JSON，不新增队列/迁移；③ 八步顺序/失败语义/tz 由 `config/daily.yaml` 驱动；④ 联想公开接口走配置、失败按种子降级；⑤ 40 分钟目标与 TD-025 实测 1–2h 冲突按 K6 保留目标、记录实测；⑥ TD-090 记录步骤数据写入无法回滚、TD-091 已用 advisory lock 完成、TD-092 记录父任务扫描/索引 |
| 新增/更新技术债 | TD-088 已完成（联想采集器）、TD-091 已完成（advisory lock 关闭父任务并发创建）；TD-090 保留（worker 长任务写入无回滚）；新增 TD-092（父任务扫描 1000 行/表达式索引）；合计 92 条（已完成 31 / 已采纳 30 / 已延后 30 / 已拒绝 1） |
| 未验证/遗留 | 未做 200 VU 压测（夜批低频）；真实全链路夜批冒烟未跑（worker/scheduler 容器在 E2E 前临时停止）；全链路实测耗时待 M4 收口写入 benchmarks/；未上线 |
| 下一步 | ✅ PR #69 已合并 main `d8f0a6a`，main CI run 53108537558 success；文档回填 PR → 然后 DR-047 采集目录管理 |

### 1.28 DR-046 每日调度设计简报（2027-01-01，K1–K6 已确认；PR #68 合并 `7377dab`）

| 项 | 结果 |
| --- | --- |
| 设计简报 | `docs/design-briefs/DR-046.md`：GWT-1~4；scheduler 按业务时区 03:00 创建 `daily_collect` 父 task_run（不跑长任务）、worker 轮询领取执行八步（refresh_products → collect_reviews → collect_suggest → normalize_and_dedup → embed_pending → classify_themes → cluster_and_metrics → write_daily_log）；每步复用既有 service 并保留自己的 task_run；failed 停止后续、partial/degraded 继续；父 JSON 记录步骤状态；业务日判重 + worker 重启按已完成步骤续跑；补最小百度联想采集器（公开接口/配置/入库/mock）；refresh_products 批量刷新；write_daily_log 复用 DR-045；CLI `daily run/status`；40 分钟目标与 TD-025 实测 1–2h 冲突列入 K6；候选方案对比、TDD 与场景示例 |
| K1–K6 待确认 | K1 scheduler 入队 + worker 执行（不新增队列表/迁移）；K2 八步/失败语义/步骤超时/父 JSON；K3 最小百度联想采集器（否则需把 GWT-1 改七步）；K4 产品刷新 + 更新日志 + 日批不跑 LLM 一句话；K5 业务日判重/worker 续跑/CLI；K6 03:00 保留、40 分钟作为目标而非硬门禁、记录实测耗时、不做外部通知/200 VU/新渠道 |
| 下一步 | 本简报 PR → **等负责人逐项确认 K1–K6（确认前不写生产代码）** → 从 main 拉 `feature/DR-046-daily-scheduler` 按数据→接口→界面/编排 TDD 开发 → 独立审查（中风险：重复触发/长任务/失败污染/suggest 外部接口）→ PR |

### 1.27 DR-045 任务监控与更新日志做到哪了（2027-01-01，已合并 PR #66 → main `bdfc521`）

| 项 | 结果 |
| --- | --- |
| 范围 | 迁移 `0004`（raw_review/task_run env、target_date、daily_update_log、notification_channel 空表、索引）；`config/tasks.yaml` + `tasks_config.py`；`services/task_monitor.py`/`backfill.py`/`update_log.py`/`notifications.py`；`routers/admin_tasks.py`/`admin_logs.py`；公开 `GET /api/update-log/latest`；CLI `logs generate`；前端 `/admin/tasks` + `AdminTasksWorkbench` + 四个前台页脚 `FooterUpdateLog` + 代理白名单 `tasks|logs` |
| 测试 / 门禁 | 后端新增 17 项（`test_tasks_units.py` 5 + `test_tasks_monitor.py` 10 + 迁移对象 2），全量 **476 passed**；关键包覆盖率 **90%**；ruff/format/mypy 与静态词表/意图种子词扫描通过；前端 lint/typecheck/`test:unit` 24/build 通过；E2E 51 passed（新增 `admin-tasks.spec.ts` 2 项，含全量复跑）；真容器 `PUBSUB NUMSUB`=12；`alembic` 升级 `0004 head` |
| 关键技术点/坑 | ① 补跑先落 running task_run 再后台执行，部分唯一索引防同日期并发（409）；② backfill 只写 raw_review/evidence env=backfill，只归一化本批 raw ids，不改 live 游标/失败计数/最后成功时间，仅同步 coverage_start/end；③ 更新日志按业务时区当日边界统计 live evidence，排除 backfill；④ 新增代码已避开主题种子词（“通知/推送/不支持”等）与意图种子词；⑤ 后台代理白名单加 tasks/logs，`/admin/tasks` 与公开页脚读同一 daily_update_log 行 |
| 新增/更新技术债 | TD-023 已完成；TD-004 更新为已预留通知表/接口；新增 TD-087（进程内补跑不持久）、TD-088（百度联想采集器缺失）、TD-089（监控有界 N+1/聚合索引取舍）；合计 89 条（已完成 29 / 已采纳 29 / 已延后 30 / 已拒绝 1） |
| 未验证/遗留 | 第 2 轮复审待跑；未做 200 VU 压测（低频后台）；百度联想采集器未实现（TD-088）；未上线 |
| 下一步 | ✅ 负责人确认后 squash 合并 main `bdfc521`（PR #66），feature 分支已删，main 推送 CI（run 53008774963）success；下一步 DR-046 每日调度 |

### 1.26 DR-045 任务监控与更新日志设计简报（2026-12-31，K1–K6 已确认；PR #65 合并 `ca0eb5c`）

| 项 | 结果 |
| --- | --- |
| 设计简报 | `docs/design-briefs/DR-045.md`：GWT-1~4；`config/tasks.yaml` 受监控任务项与最近运行/耗时/新增/状态/失败原因/连续失败 3 次告警（D12 预留 `notification_channel` 空表与 `dispatch_task_alert` 接口，不实现通道）；手动补跑指定日期（仅 appstore_review、异步 202 后台执行、迁移 0004 加 `raw_review.env`/`task_run.env`/`target_date`、evidence env=backfill、只归一化本批、同日期 running 409、stale 恢复、不计入新增）；`daily_update_log` 持久化更新日志（log_date 唯一、data_cutoff/source_added 仅 live/new_clusters/published_clusters、CLI+后台生成+公共缓存失效）；公开 `/api/update-log/latest` 与四个前台页脚同源；后台 `/admin/tasks` 页面与代理白名单 `tasks|logs`；候选方案对比、TDD 与场景示例 |
| K1–K6 待确认 | K1 监控任务项与连续失败/告警口径（含 D12 通知预留）；K2 异步手动补跑与 backfill env 迁移；K3 更新日志表与 SQL 计数口径；K4 后台查看 + 公开页脚同源；K5 `/admin/tasks` 页面/代理/权限/审计；K6 迁移 0004 + 配置 + 范围（不做 suggest 采集器/03:00 调度/反馈处理/通知通道/压测） |
| 下一步 | 本简报 PR → **等负责人逐项确认 K1–K6（确认前不写生产代码）** → 从 main 拉 `feature/DR-045-task-monitor` 按数据→接口→界面 TDD 开发 → 独立审查（中风险：backfill 误入 live/并发重复/计数口径/权限）→ PR |

### 1.25 DR-044 主题词表配置与试跑做到哪了（2026-12-31，已合并 PR #63 → main `749c953`）

| 项 | 结果 |
| --- | --- |
| 范围 | 后端：`config/vocab_admin.yaml` + `app/vocab_admin_config.py`、`schemas/vocab_admin.py`、`services/vocab_admin.py`、`routers/admin_vocab.py`、`services/reference_invalidation.py`、`public_search.py` 参考缓存代际失效、`main.py` 注册路由/启动订阅/校验配置；无新迁移（alembic 0003 head）。前端：`/admin/themes` + `VocabAdminWorkbench.tsx` 双 Tab、`/admin` 入口、`/api/admin/[...path]` 白名单扩展 themes/intent-terms、`lib/admin-server.ts`、`lib/cache-invalidation.ts` 处理 reference scope、`ADMIN_MAX_BODY_BYTES` 默认 1 MiB |
| 测试 / 门禁 | 后端新增 13 项（`test_vocab_admin_units.py` 8 + `test_vocab_admin.py` 5），全量 **459 passed**；关键包分支覆盖率 **90%**；ruff/format/mypy 与静态词表扫描通过；前端 lint/typecheck/`test:unit` **23 项**（新增 reference 失效处理 1 项）/build 通过；Playwright E2E **49 passed**（新增 `admin-themes.spec.ts` 3 项；含门禁夹具跑通 admin-clusters）；真容器确认 `PUBSUB NUMSUB demandradar:cache:invalidate` = 12（8 API + 4 前端）；E2E 本轮测试用户/夹具/日志已清理（用例每次运行仍按 `frontend/e2e/README.md` 清理） |
| 关键技术点/坑 | ① 试跑严格只读：SELECT 后 `rollback`，不写业务表；但仍追加 `theme_dryrun`/`intent_term_dryrun` 审计到 `logs/audit.jsonl`（文件日志）；② 主题/意图试跑共用生产纯函数（`theme_match.py` / `search_intent.evaluate_intent`），不另写逻辑；③ 参考缓存代际保护防在途旧回写；意图保存先清本进程再 PUBLISH；API 8 进程与前端 4 worker 都订阅同频道，前端收到 `reference` 也清 SSR 搜索短缓存；④ 主题 code 正则 `^[a-z][a-z0-9_]{1,40}$`；正则静态拒绝嵌套量词/反向引用，运行期超时仍缺（TD-027）；⑤ `/api/admin/[...path]` 代理上限默认 1 MiB 以容纳词表全量草稿试跑，试跑代理上游超时 15s；⑥ 试跑计算在线程中执行并设 2.5s 超时，配置另限草稿总量（关键词 1500/正则 100/意图词 500）；⑦ 新中文注释/文案已避开主题种子关键词与意图种子词（静态扫描通过） |
| 新增/更新技术债 | TD-026/029/059/075 → 已完成；TD-027 → 已延后（静态校验已落地，运行期正则超时仍缺）；新增 TD-086（参考缓存主动刷新依赖 Redis pub/sub，故障退化 30s TTL，层 3 告警/复核）；合计 86 条（已完成 28 / 已采纳 27 / 已延后 30 / 已拒绝 1） |
| 未验证/遗留 | 独立审查第 3 轮 0 Blocker / 0 Major / 2 Minor 可合并（明细见 `docs/review-log.md`）；未做压测（词表管理低频，试跑最多 1000 条证据/搜索词）；未上线；主题候选池后台处理仍未做（留后续） |
| 下一步 | ✅ 负责人确认后 squash 合并 main `749c953`（PR #63），feature 分支已删，main 推送 CI（run 52993160695）success；下一步 DR-045 任务监控与更新日志 |

### 1.24 DR-044 主题词表配置与试跑设计简报（2026-12-31，K1–K6 已确认；PR #62 合并 `915d9bc`）

| 项 | 结果 |
| --- | --- |
| 设计简报 | `docs/design-briefs/DR-044.md`：GWT-1~4、主题词表 CRUD（复用 theme 表无迁移/软停用/code 不可改/父级成环/正则静态拒绝）、最近 1000 条证据只读试跑对比（改前/改后/新增/丢失/改判）、意图词表 CRUD+搜索词试跑、保存后搜索参考缓存主动刷新（Redis 发布 + API 订阅 + 代际保护，退化 30s TTL 记 TD-086）、词表导出（TD-029）、后台 `/admin/themes` 双 Tab 页面；候选方案对比、TDD 与场景示例 |
| K1–K6 待确认 | K1 主题 CRUD 与校验/审计；K2 主题试跑只读对比；K3 意图词 CRUD+试跑；K4 保存后生效（主题下次归类、意图词 Redis 主动刷新参考缓存）；K5 词表导出（关闭 TD-029）；K6 `/admin/themes` 页面与代理白名单 |
| 下一步 | 本简报 PR → **等负责人逐项确认 K1–K6（确认前不写生产代码）** → 从 main 拉 `feature/DR-044-vocab-admin` 按数据→接口→界面 TDD 开发 → 独立审查（中风险：试跑零写入/正则校验/权限/缓存刷新）→ PR |

### 1.23 DR-043 后台簇审核与发布做到哪了（2026-12-31，已合并 PR #60 → main `a4a0a69`）

| 项 | 结果 |
| --- | --- |
| 范围 | 后端：`services/cluster_admin.py`（状态机/门禁/编辑/发布/重新发布/下架/归档/合并/拆分/审计/缓存失效）、`routers/admin_clusters.py`、`schemas/admin_clusters.py`、`services/cache_invalidation.py`、`deps/auth.py::require_admin_actor`、`main.py`（中间件保存管理员 id/注册路由）、`cluster_review.py`（快照写 `evidence_ids`）、`repositories/clusters.py`/`public_search.py`/`public_cluster_detail.py` + `services/public_cluster_detail.py`（前台全读最新快照、证据链快照成员、旧快照回退）、`config/cluster.yaml` 后台字段上限、`config/api.yaml` 失效频道。前端：`lib/cache-invalidation.ts` + `instrumentation.ts`（每个 worker 订阅失效频道清本地缓存）、`app/api/admin/[...path]/route.ts`、`app/admin/clusters/` 列表与详情页、`components/AdminClusterWorkbench.tsx`、`lib/admin-server.ts`、`app/admin` 入口、`redis` 依赖、compose 透传 `REDIS_URL`/`CACHE_INVALIDATE_CHANNEL`。无新迁移 |
| 测试 / 门禁 | 后端新增 11 项（`test_cluster_admin_units.py` 4 + `test_cluster_admin.py` 7，全量 **446 passed**），关键包分支覆盖率 **92%**；ruff/format/mypy 与静态词表扫描通过；前端 lint/typecheck/`test:unit` **22 项**（新增 `cache-invalidation.test.mjs` 1）/build 通过；Playwright E2E **46 passed**（新增 `admin-clusters.spec.ts` 2 项：门禁不足按钮置灰；发布→编辑前台不变→重新发布立即变化→下架→恢复；真容器确认 4 个 worker 订阅失效频道）；`docker compose config --quiet` 通过 |
| GWT-1~5 证据 | GWT-1 证据 4/产品 2 → 422 `publish_blocked` 逐条原因、仍 draft、无快照；GWT-2 达标发布 version+1、快照含 `evidence_ids`/发布人/时间、审计、缓存失效、首页/详情立即可见；GWT-3 发布后 PATCH 工作字段首页/详情/证据链不变（快照成员冻结）、重新发布 version+1 后前台立即变；GWT-4 归档后首页/搜索移除、需求卡 404、快照/证据保留、终态非法转移 409；GWT-5 非法转移矩阵 409、下架回草稿再发布 version+1 |
| 关键技术点/坑 | ① 状态机错误分支在 `rollback()` 前先取出 status/version 字符串，避免过期 ORM 对象触发 MissingGreenlet；② 前台读快照必须 JOIN 最新 `cluster_version`，旧 30 条快照缺 `evidence_ids` 回退实时成员；③ Next 16 `instrumentation.ts` 在每个 Node worker 启动时订阅 Redis 频道（`PUBSUB NUMSUB` 真容器为 4），Redis 故障只 warning 退化 TTL 300s；④ 后台接口管理员 id 取中间件查库后写入的 `request.state.admin_user_id`，不信任请求体；⑤ 审计沿用 `logs/audit.jsonl`，`reason` 记录 `cluster_id=..;version=..;status=..` |
| 新增/更新技术债 | TD-044/045/047/050/056/073 → 已完成；新增 TD-085（缓存失效依赖 Redis pub/sub 与前端 redis 依赖，层 3 复核）；合计 85 条（已完成 24 / 已采纳 31 / 已延后 29 / 已拒绝 1） |
| 未验证/遗留 | 独立审查 0 Blocker / 0 Major / 7 Minor 已全部修复；未做 200 VU 压测（发布管理操作低频，前台快照 join 待 M4 收口 k6 复跑确认）；未上线；反馈处理动作仍留 TD-084 |
| 下一步 | ✅ 负责人确认后 squash 合并 main `a4a0a69`，feature 分支已删，main 推送 CI（run 52949923706）success；下一步进入 DR-044 主题词表配置与试跑（先出设计简报） |

### 1.22 DR-043 后台簇审核与发布设计简报（2026-12-31，待负责人确认 K1–K6）

| 项 | 结果 |
| --- | --- |
| 设计简报 | `docs/design-briefs/DR-043.md`：GWT-1~5、单行工作副本 + cluster_version 快照双态、状态转移表、门禁、前台读快照切换、后台接口/页面、Redis key 删除 + pub/sub 前端 worker 缓存失效、候选方案对比、TDD 与场景示例；依赖 DR-022/DR-041/DR-033；无新迁移 |
| K1–K6 待确认 | K1 双态与状态机（published→published 重新发布、published→draft 下架回草稿、published→archived 终态）；K2 门禁 + 快照写 evidence_ids + 旧快照回退；K3 后台列表/详情/编辑/发布/下架/归档/合并/拆分接口 + 鉴权/行锁/审计；K4 首页/搜索/需求卡全读快照；K5 Redis 删缓存 + pub/sub 清前端多 worker 缓存（新增 redis 依赖 + REDIS_URL，故障退化 TTL 300s，登记 TD-085）；K6 `/admin/clusters` 列表 + `/admin/clusters/[id]` 审核详情页 |
| 下一步 | 本简报 PR → **等负责人逐项确认 K1–K6（确认前不写生产代码）** → 从 main 拉 `feature/DR-043-cluster-admin` 按数据→接口→界面 TDD 开发 → 独立审查（高风险：状态机/越权/并发/双态泄漏/缓存失效）→ PR |

### 1.21 DR-042 收藏与反馈做到哪了（2026-12-31，已合并 PR #57 → main `e3fad1b`）

| 项 | 结果 |
| --- | --- |
| 范围 | 后端：`deps/auth.py`（`require_active_user`）、`services/favorites.py`（唯一键幂等、仅已发布簇）、`services/feedback.py`（目标校验、`user:{id}:{key}` 命名空间、后台 pending 列表）、`services/account.py`（密码确认硬删除 + 删除记录）、`audit.py`（`write_account_deletion_record`）、`feedback_config.py` + `config/feedback.yaml`、`config/auth.yaml` 增 `account_deletion_log_path`、新路由 `/api/favorites`（GET/POST/DELETE）、`/api/feedback`（POST）、`/api/admin/feedback`（GET）、`/api/auth/account`（DELETE）、`main.py` 注册路由 + `AuthError` 处理器 + no-store；前端：`lib/auth-client.ts`（`authFetch` 401 单飞刷新重试）、`lib/admin-server.ts`、`lib/engagement-proxy.ts`、`proxy.ts`（Next 16 Proxy）+ `/api/auth/session-refresh`（/admin SSR 续期）、同源代理路由 favorites/feedback/account、缓存页占位 + Portal（`SitePortals`/`AuthNav`/`FavoriteButton`/`FeedbackEntry`）、`/account` 页与 `AccountDeleteForm`、`/admin` 待处理反馈区块、`WatchCta` 写 general 反馈；无新迁移（0003 head） |
| 测试 / 门禁 | 后端新增 17 项（`test_engagement_units.py` 9 + `test_engagement.py` 8，全量 **435 passed**），关键包分支覆盖率 **93%**；ruff/format/mypy 通过；前端 lint/typecheck/`test:unit` **21 项**（新增 `auth-client.test.mjs` 5）/build 通过；Playwright E2E **44 passed**（新增 `engagement.spec.ts` 6 项：游客收藏 401 引导登录、收藏/取消 + access 过期自动刷新 + 页脚反馈、关注按钮写反馈、`/account` 删除、`/admin` 待处理反馈、`/admin` SSR access 过期续期）；`docker compose config --quiet` 通过 |
| GWT-1~4 证据 | GWT-1 同用户同簇同键两次 POST 200 同体且 `favorite` 1 行，并发只 1 行，草稿/归档 404；GWT-2 无 Cookie 收藏/取消/列表 401，前端 E2E 游客点击收藏跳 `/login?next=/cluster/{id}`；GWT-3 反馈写入 `feedback(status='pending', idempotency_key='user:{id}:{key}')`，重放 200 同 id、冲突 409、草稿/停用目标 404，管理员 `GET /api/admin/feedback` 与 `/admin` 列表可见且无个人标识，游客 401/普通用户 403；GWT-4 删除用户 204、清 Cookie、favorite/feedback/user_session/app_user 清除、search_log.user_id 置空、`logs/account_deletions.jsonl` 一行无个人标识、旧 refresh/access 失效、错误密码 401 不删、管理员 403；TD-061 关注按钮写反馈、TD-083 客户端与 SSR 自动刷新均 E2E 覆盖 |
| 关键坑 | ① `backend/app/**/*.py` 继续避开主题/意图静态关键词（如「账号」改「用户」、「泄露」改「暴露」、「密码错误」改「当前密码不正确」）；② 缓存页只加无用户态占位，交互必须由外层客户端 Portal 注入；③ refresh Cookie Path=/api/auth，`/admin` 请求不会带它，SSR 续期必须经 `/api/auth/session-refresh` 且重定向用请求 Host 拼公开 origin（容器内 `request.url` 可能是 0.0.0.0）；④ 客户端并发 401 需单飞刷新（刷新令牌轮换，重复并发只有一个成功）；⑤ 删除用户记录通过 `APP_RUNTIME_DIR` 解析，测试/E2E 后清理 `logs/account_deletions.jsonl`；⑥ E2E 清理需删 `feedback` 的 `e2e-%` 内容与 `关注意向：%` 行 |
| 新增/更新技术债 | TD-061、TD-083 → 已完成；新增 TD-084（后台待处理反馈只读，无处理动作，去 DR-045/DR-043）；合计 84 条（已完成 18 / 已采纳 36 / 已延后 29 / 已拒绝 1） |
| 未验证/遗留 | 未做 200 VU 压测（收藏/反馈是登录写接口，不在首屏门槛；本地 E2E 已覆盖交互与代理）；管理员后台反馈处理动作（accepted/rejected）未做（TD-084）；未上线 |
| 下一步 | ✅ 负责人确认后 squash 合并 main `e3fad1b`，feature 分支已删，main 推送 CI（run 52810956392）success；下一步进入 DR-043 后台簇审核发布（高风险，先出设计简报待确认） |

### 1.20 DR-042 收藏与反馈设计简报（2026-12-30，待负责人确认 K1–K6）

| 项 | 结果 |
| --- | --- |
| 设计简报 | `docs/design-briefs/DR-042.md`：GWT-1~4、账号删除事务与删除记录、缓存页 Portal 交互、收藏/反馈幂等、后台 pending 列表、TD-083 自动刷新、TD-061 去留、候选方案对比、TDD 与场景示例；依赖 DR-041/DR-033；无新迁移 |
| K1–K6 待确认 | K1 收藏接口自然键幂等与 GET cluster_ids；K2 反馈目标类型 1–500 字 + 命名空间键 + 后台只读 pending 列表；K3 保持 HTML 缓存 + 占位 Portal 注入登录入口/收藏/反馈；K4 账号删除（密码确认/同步硬删/删除记录无个人标识/管理员禁自助删除/`/account` 页）；K5 TD-083 客户端 authFetch + `/admin` middleware 刷新；K6 TD-061 关注按钮登录后写 general 反馈、游客引导登录 |
| 下一步 | 本简报 PR → **等负责人逐项确认 K1–K6（确认前不写生产代码）** → 从 main 拉 `feature/DR-042-favorites-feedback` 按数据→接口→界面 TDD 开发 → 独立审查（高风险：删除/越权/幂等/缓存页水合）→ PR |

### 1.12 DR-033 做到哪了（2026-12-26，已合并 PR #41）

| 项 | 结果 |
| --- | --- |
| 实现范围 | 后端：`config/api.yaml` 新增 6 个需求卡配置键（详情缓存 TTL/前缀、证据分页默认 20/上限 50、参照产品上限 3、角度配置文件名）、`api_config.py`、`config/cluster_angles.yaml`（13 主题 + `default`）、`cluster_angles.py`、`repositories/public_cluster_detail.py`、`services/public_cluster_detail.py`（快照头部/映射/参照候选/证据分组/Redis 300s 缓存与降级）、`repositories/public_products.py`（`is_active`）、`schemas/public.py`、`routers/public.py`（`GET /api/clusters/{id}`、`GET /api/clusters/{id}/evidence`）、`main.py`（启动加载角度配置）。前端：`lib/cluster-url.ts`、`lib/api.ts`/`types.ts`、`components/ClusterDetailView.tsx`、`ClusterEvidenceChain.tsx`、`AngleList.tsx`、`ReferenceProducts.tsx`、`ClusterCard.tsx`（恢复 `<a href="/cluster/{id}">`）、`app/cluster/[id]/{page,not-found,error}.tsx` |
| 测试 / 门禁 | 后端新增 16 项（纯函数单元 6 + 真库/API/缓存/参数校验 10），全量 **279 passed**；ruff check / format --check / mypy 全绿；前端 lint/typecheck/build 全绿；PR #41 CI 全绿（run 51943582996），main CI（run 51943771159）success |
| GWT-1~4 证据 | GWT-1 真容器 `/cluster/9` 四块首屏可见（Chrome CDP 375×812）；GWT-2 证据链按产品分组（喵喵记账 共21条）、星级筛选（`全部 (38)`/`1星 (24)`/`5星 (0)`）、分页（`?rating=1&page=2` 共24条第2/2页，上一页保留 rating）；GWT-3 `/cluster/30` 反证为空显示“暂无反证记录”且不隐藏；GWT-4 草稿 `/cluster/2` 与 `/cluster/abc` 404，API 404 不泄露；证据接口不返回 `body`，摘要最大 18 字；375px/1280px 无横向溢出；首页 `/` 含 `/cluster/9` 链接 |
| 关键偏差/坑 | ① 头部读最新已发布 `cluster_version` 快照，证据读实时 `cluster_evidence`（TD-056）；② `data_cutoff` 统一全局 `max(evidence.review_date)`（dev=2026-12-22）；③ `signal_label` A/B/C=强/中/弱，`trend_label`=上升/下降/持平；④ 主题未配置角度返回 `[]`，主题空/None 回退 `default`；⑤ 参照候选要求 `is_active`、样本充足、覆盖≥30 天、同主题缺口低，NULLS FIRST 取 3；⑥ 首页缓存 `renderToStaticMarkup` 不能渲染 Next `Link`，卡片用原生 `<a>`；⑦ 服务文案“最新版本快照”撞主题关键词静态扫描，改为“最新发布快照”；⑧ 冒烟旧 Redis key 导致 cutoff 陈旧，已清理 `demandradar:public:cluster:9/30`（TD-050） |
| 新登记 TD | TD-056 快照不含证据成员；TD-057 角度为配置模板；TD-058 参照产品为推断；TD-049 关闭；TD-050 扩展需求卡缓存；TD-045 部分推进；TD-055 扩展需求卡 SEO |
| 未验证/遗留 | 未单独跑 200 VU 压测（按 AGENTS 8.0 层 1 留 M3 收口）；Playwright 全链路 E2E 未补（M3 收口）；独立审查未做（TD-015 自审替代）；一期未上线 |
| 下一步 | 按 milestone 进入 **DR-034 搜索三分支**：先产出设计简报（含待拍板项）并等负责人确认后再编码（M3 顺序：DR-031 → DR-032 → DR-033 → DR-034） |

### 1.11 DR-032 做到哪了（2026-12-26，已合并 PR #38）

| 项 | 结果 |
| --- | --- |
| 实现范围 | 后端：`config/api.yaml` 新增 7 个档案配置键（缓存 TTL/前缀、下钻分页默认 20/上限 50、原声/缺口/替代各 3）、`api_config.py`、`repositories/public_products.py`、`services/public_profile.py`（样本判定/状态句/主题分段/对照排序/替代候选/缺口/Redis 300s 缓存与降级）、`schemas/public.py`、`routers/public.py`（`GET /api/products/{id}/profile`、`GET /api/products/{id}/evidence`）、`main.py`（404 保留自定义 detail）。前端：`lib/profile-url.ts`、`lib/api.ts`/`types.ts`、`components/EvidenceSummary.tsx`（字符级 ≤60）、`ThemeStackedBar.tsx`、`ProductEvidencePanel.tsx`、`ProductProfileView.tsx`、`app/product/[id]/{page,not-found,error}.tsx`（`force-dynamic` SSR、八块顺序、同页主题/星级/分页下钻、降级与 404） |
| 测试 / 门禁 | 后端新增 18 项（纯函数单元 9 + 真库/API/缓存/参数校验 9），全量 **263 passed**；ruff check / format --check / mypy 全绿；前端 lint/typecheck/build 全绿；PR #38 CI 全绿（run 51933038074），main CI（run 51933220444）success |
| GWT-1~5 证据 | GWT-1 真容器 `/product/1` 八块 `data-testid` 顺序正确；GWT-2 `/product/1` 显示“评论覆盖 2026-11-25 至 2026-12-22（共 28 天）”、样本不足徽标与状态句前缀，`/product/16` 显示快照不足原因，18 天边界由真库测试覆盖；GWT-3 三张原声卡整卡外链 `_blank`+`noopener noreferrer`；GWT-4 `/product/1?theme=13&rating=1` 20 条全 1 星、筛选高亮，`?theme=unclassified` 显示「未归类」列表；GWT-5 多页采样 52 个摘要节点最大 60 字；375px 下 product 1/下钻/16/49 均无横向溢出；`/product/999999` 与 `/product/abc` 404；product 49 空态正常 |
| 关键偏差/坑 | ① 页面状态句含“差评”触发主题关键词静态扫描，输出文案用 Unicode 转义常量（页面不变）；② `product_id` 限 bigint 正整数、`theme` 只接受 bigint 正整数或 `unclassified`（非法返回 422）；③ dev 无恰好 18 天产品，18 天边界靠真库测试，真实容器用 product 1（28 天）+ product 16（快照不足）覆盖同一不足分支；④ 原声整卡为外链；⑤ `ProductEvidencePanel.tsx` 导出名 `ThemeEvidencePanel`；⑥ worker/scheduler 容器已重建到新后端镜像 |
| 新登记 TD | TD-052 替代品为推断候选；TD-053 功能缺口仅主题级；TD-054 档案只读日快照；TD-055 SEO 未做；TD-042 关闭；TD-050 扩展档案缓存；TD-017 更新外链现状 |
| 未验证/遗留 | 未单独跑 200 VU 压测（按 AGENTS 8.0 层 1 留 M3 收口）；Playwright E2E 未补（M3 收口）；独立审查未做（TD-015 自审替代）；一期未上线 |
| 下一步 | 按 milestone 进入 **DR-033 需求卡页**：先产出设计简报（含 K1–K6 待拍板）并等负责人确认后再编码 |

### 1.10 DR-031 做到哪了（2026-12-26，已合并 PR #35）

| 项 | 结果 |
| --- | --- |
| 实现范围 | 后端 `config/api.yaml`（`home_page_size=20`、`list_max_page_size=50`、`list_cache_ttl_seconds=300`、`redis_timeout_seconds=0.5`、`cache_key_prefix`）、`api_config.py`、`schemas/public.py`、`repositories/clusters.py`（排序/分页/计数/最新评论日）、`services/public_clusters.py`（Redis 缓存+失效降级直查 DB）、`routers/public.py`（`GET /api/clusters`、`GET /api/meta`）、`main.py`（注册路由、`X-Trace-Id` 中间件、统一错误体 `{code,message,trace_id}`）；前端 Tailwind 4 + 最小 shadcn 原语、首页 SSR（Top20、数据截止日、空态/降级态、搜索框）、`/search` 占位页、页面 HTML 缓存（300s single-flight）、`cluster-server.cjs` 4 workers、`compress:false`；压测脚本/报告/资源采样 `benchmarks/k6-home.*` |
| 测试 / 门禁 | 后端新增 19 项（共 **245 passed**），ruff check / ruff format --check / mypy 全绿；前端 `npm run lint`、`npm run typecheck`、`npm run build`（无后端）全绿；PR #35 CI 全绿（run 51928269994），main CI（run 51928472502）success |
| GWT-1~4 证据 | GWT-1 真实容器冒烟：HTTP 200、20 张 `cluster-card`、含“数据截止 2026-12-22”、无“今天/今日”；GWT-2：空库→空态+搜索框，API 不可达→降级文案+搜索框、无裸报错/内部地址；GWT-4：只读 published、不返回 `evidence.body`、不调模型、`data_cutoff=max(evidence.review_date)`、Redis 故障降级，由新测试+全量回归覆盖；375px 设备模拟 `scrollWidth=375` 无横向溢出 |
| GWT-3 压测 | 最终通过（`benchmarks/k6-home.md`，2026-12-26 17:12:48–17:17:48 CST，compose 同网络 Linux k6 容器）：200 VU × 5m、sleep=1s、`DISCARD_BODIES=1`；请求 45,962，吞吐 152.53 rps，错误率 0%，检查通过率 100%；P50=127.41ms、**P95=1123.12ms（1.12s）≤1.5s**、P99=1776.44ms、max=4412.87ms；frontend 内存峰值 297.8/768 MiB、CPU max 606.9%；api avg CPU 9.4%；postgres 78.1/3072 MiB；redis 10.0/1024 MiB |
| 关键偏差/坑 | ① 首次单 worker 无页面缓存压测 P95=4.23s、错误率 4.74% 不达标 → 按 K2 预案加页面 HTML 缓存，并追加 4 workers + `compress:false`；两层缓存极端最多约 600s 陈旧（TD-050），层 3 前复核；② `DISCARD_BODIES=1` 仅 k6 丢弃响应体，服务端仍发约 77KB HTML，内容断言由独立冒烟/后端测试覆盖；③ 压测时 `campus-elf` 未停（约 5.0GiB、CPU 空载），按带背景负载仍通过记录，严格基线待停掉后复测；④ Windows 宿主 k6 受 Docker 端口转发约 120–150 rps 瓶颈，正式压测改用容器内 Linux k6；⑤ 独立审查未做（TD-015 已批准自审替代） |
| 新登记 TD | TD-048 `/search` 占位待 DR-034；TD-049 卡片暂不可点待 DR-033；TD-050 两层缓存发布未主动失效待 DR-043；TD-051 关闭 gzip 层 3 网关处理；TD-042 改为 DR-032/M3 收口核对 |
| 未验证/遗留 | `docs/spec.md` H7 待负责人追认多 worker/关闭 gzip 的工程取舍；正式生产 200 并发/公网未验证；一期未上线 |
| 下一步 | 按 milestone 进入 **DR-032 竞品档案页**：先产出设计简报并等待负责人确认；不跳过 M3 顺序（DR-032 → DR-033 → DR-034） |

### 1.7 DR-023 做到哪了（2026-12-26）

| 项 | 结果 |
| --- | --- |
| 配置 / 纯函数 | `config/metrics.yaml` + `pipeline/metrics_config.py`（强类型校验）；`pipeline/metrics.py`：`round_half_up`、`compute_gap_components`、`assign_gap_grade`、`compute_signal_level`、`compute_trend`、`compute_cluster_gap` |
| 仓储 / 服务 | `repositories/metrics.py`（窗口聚合 + `ON CONFLICT (scope, scope_id, snapshot_date)` upsert）；`services/metrics.py::compute_metrics`（业务日 `data_cutoff=max(evidence.review_date)`，只算活跃簇，写 product/global/cluster 快照并回写 cluster 指标，归档跳过，不更新 `updated_at`，task_run `metrics_snapshot`） |
| CLI / 排序 / 复算 | `python -m app.cli metrics compute [--json]`；`list_published_clusters` 排序改为 `gap_score DESC NULLS LAST, evidence_count DESC NULLS LAST, updated_at DESC, id ASC`；`scripts/recheck_metrics.sql` 纯 SQL 独立复算（当前参数写死默认值，TD-043） |
| 测试 | 全量 199 passed（新增 38：纯函数 29 + 真库集成/业务场景/CLI 9）；ruff / format / mypy 全绿；GWT-1~5 + 空库 noop + 异常回滚 + 排序/草稿归档排除 |
| 真实冒烟 | dev 库 10500 条：`metrics compute --json` 9.2s（task_run #26）→ `data_cutoff=2026-12-22`、快照 4762 行（global 1 / product 50 / cluster 4711 全草稿 / 归档 0）、最高 57.73、分档 极高 0 / 高 63 / 中 41 / 低 325 / 观察 4282；同日重跑 9.57s（#27）仍 4762 行；global 近 30 日证据 4717、负面 2332、样本不足产品 10；SQL 复算与快照比对 5011 行 0 不一致 |
| 关键坑 / 偏差 | ① 简报中 `log10(21)/3=0.440686` 是笔误，实际 `0.440740`（GWT-1 最终仍 8.81）；② `_build_product_snapshot` 实现时未使用 `product_id` 参数已移除，简报列的 `fetch_snapshots` 未被服务使用因此未实现（无死代码）；③ 服务额外同步 cluster 的 `evidence_count/product_count/coverage_start/coverage_end` 但不改 `updated_at`；④ `grade_counts` 只统计活跃簇（Hotfix B / D17-P4 后改为只统计草稿簇）；⑤ 测试新增 38（简报预估约 55 为上限估算）；⑥ 真实低档 325（预演 326，因预演脚本未覆盖无分/零分细节） |
| 新登记 TD | TD-038 快照不补历史 / TD-039 产品×主题存 JSONB / TD-040 簇级加权二次舍入 / TD-041 草稿也写快照且不清理 / TD-042 样本不足只打标待前台消费 / TD-043 复算 SQL 参数写死默认值 |
| 下一步 | **M2 里程碑收口（层 2）**：见 §7；不要把本点合并当成上线（一期仍未上线） |

### 1.8 M2 收口做完什么（2026-12-26，负责人已确认）

| 项 | 结果 |
| --- | --- |
| 收口工具 | PR #30（`fd41662`）：`backend/app/services/cluster_review.py` 最小发布 + 反证填写服务；CLI 新增 `clusters set-counter-evidence` 和 `clusters publish [--dry-run] [--json]`；`config/cluster.yaml` 新增 4 键；新增 `bcrypt==4.2.1`；无新增迁移 |
| 测试 / 门禁 | 新增 27 项（单元 18 + 真库集成/业务场景/CLI 9），全量 **226 passed**；ruff / format / mypy 全绿；PR #30 CI 全绿；main CI run 51831753813 success |
| 真实收口写库 | 合并 11 组（source 全归档、去重 0）→ `metrics compute` task #28（活跃簇 4700 快照 upserted 4751、skipped_archived 11）→ 12 条反证（task #29–#40，簇 1/9/17/18/32/639/1946/2502/2518/2760/3299/3867）→ dry-run 30/30 ready → 发布 30/30；`cluster_version` 30；`list_published_clusters` 返回 30 |
| 评估 / 复算 | 完整真实 LLM 评估 `logs/eval_m2_closure.json`：格式 100%（21/21）、语义 90.48%（19/21 ≥85%）、对抗 100%（4/4）、`passed=true`；`scripts/recheck_metrics.sql` 复算 5000 行（product×theme 300 + 活跃簇 4700）与快照 **0 不一致** |
| 收口条件 | ≥30 发布簇 ✅30；差评子集（rating≤3）主题未命中率 ✅28.4%（≤30%，全量命中 52.4% 一并报告）；极高档 ✅0（≤10）；反证簇 ✅12（≥10）；SQL 复算 ✅0 不一致 |
| 技术债 / B3 | 47 条全部处置；B3 口径写入 `spec.md` D12：告警渠道做成用户自定义接入的产品能力，M2 先用日志+看板兜底，接入实现列后续独立功能点；收口验收记录见 `docs/milestone-M2-closure.md` |
| 已知差距 | 30 个已发布簇仅 2 个有 `one_liner`（TD-034）；4362 个单条簇仍碎片化（TD-031）；归档簇 11 条旧快照残留（TD-041）；最小 CLI 无 HTTP/鉴权（TD-044~047）；未上线 |
| 下一步 | 负责人已于 2026-12-26 确认 M2 收口；进入 M3 的 DR-031 榜单首页：设计简报 `docs/design-briefs/DR-031.md` 已产出，待负责人确认 K1–K6 后编码 |

### 1.9 DR-031 设计简报（2026-12-26，K1–K6 已确认；实现结果见 §1.10）

| 项 | 结果 |
| --- | --- |
| 设计简报 | `docs/design-briefs/DR-031.md`：目标 GWT-1~4、现状、5 组候选方案对比、落地设计（`config/api.yaml`、公开 `/api/clusters` 与 `/api/meta`、Redis 300s 缓存、Next SSR 首页、空态/降级态）、TDD 清单、预判 TD-048~050 |
| 待拍板 | K1 样式组件栈（推荐 Tailwind 4 + 最小 shadcn 风格原语）、K2 缓存（推荐 force-dynamic SSR + Redis 300s 单层缓存）、K3 搜索占位页与卡片暂不跳转、K4 `/api/clusters` + `/api/meta` 同做、K5 缺 `one_liner` 用标题兜底、K6 DR-031 完成前跑 k6 压测 |
| 现状约束 | dev 库 30 个已发布簇、仅 2 个有 `one_liner`、`data_cutoff=2026-12-22`；前端 Next 16.5.3 尚未装 Tailwind/shadcn；后端尚无公开路由 |
| 下一步 | 负责人确认 K1–K6 后建 `feature/DR-031-homepage`，按数据→接口→界面 TDD 开发；未确认前不写代码 |

### 1.6 DR-022 做到哪了（2026-12-26）

| 项 | 结果 |
| --- | --- |
| 归簇纯函数 | `backend/app/pipeline/clustering.py`：种子锚定贪心（只与簇锚点比、并列取早建簇、0.85 容差、不链式）；`is_threshold_met`；`build_rule_title` |
| 配置 | `config/cluster.yaml`：`similarity_threshold=0.85`、`one_liner_min_evidence=5`、`one_liner_min_products=3`、`one_liner_max_evidence=8`、`one_liner_max_input_chars=800`、`one_liner_max_chars=60`、`llm_max_retries=1`、HTTP 重试 2 次退避、`llm_trace_path=logs/llm_calls.jsonl`；读取器 `pipeline/cluster_config.py` |
| LLM / 护栏 | `backend/app/llm.py` OpenAI 兼容客户端（`.env` 的 `LLM_*`、超时 30s、退避重试、不泄露 key）；`pipeline/one_liner.py` 摘要截断（只送 `summary_60` ≤8 条/≤800 字）、单次占位替换、JSON/长度/HTML/`javascript:`/引用成员校验；`prompts/cluster_one_liner.md` |
| 服务 / 仓储 | `services/clusters.py`：`generate_clusters`（增量、草稿态、统计、`task_run=cluster_generate`）、`merge_clusters`（草稿+同品类同主题，source archived，target version+1）、`split_cluster`（真子集新草稿，原簇 version+1，拆空归档）、`list_clusters`、`generate_one_liners`（达标簇、失败重试 1 次、留空降级、`task_run=cluster_one_liners`）；合并/拆分清空旧 `one_liner`。`repositories/clusters.py`：`MATERIALIZED` CTE 库内配对边 + `list_published_clusters` 仅 published |
| CLI | `python -m app.cli clusters generate\|list [--status ...] [--json]\|merge <source> <target>\|split <id> --evidence 1,2\|one-liners [--limit N] [--cluster-id ID]`；合并/拆分业务校验失败退出码 2，一句话失败/降级退出码 1 |
| 测试 | 161 passed（新增 55：纯函数 16 + LLM/解析 22 + 真库集成/业务场景/CLI 16 + compose 挂载 1）；ruff / format / mypy 全绿 |
| 真实冒烟 | dev 库 `clusters generate` 14.93s（task_run #22）：scanned 10500、eligible 5501、groups 152、edges 4407、created_clusters 4711、assigned 5501；单条簇 4362、2 条 209、3 条 64、4 条 25、≥5 条 51（最大 38），达标 19 个；`clusters one-liners --cluster-id 9` 7.75s（task_run #23）generated=1、attempts=1、引用 8 个真实成员，`one_liner` = “用户普遍抱怨广告过多，且需付费去广告，体验差。”；第二簇 `--cluster-id 3299`（21 证据/4 产品）17.89s（task_run #25）generated=1、attempts=1，`one_liner` = “用户以“垃圾”等泛化情绪词宣泄不满，缺乏具体问题描述，难以定位改进点。”，`logs/llm_calls.jsonl` 保留真实记录（citation_ok=true） |
| 评估集 | `evals/cluster_one_liner.jsonl`（21 黄金 + 4 对抗：提示词注入/伪造引用/无关要求/HTML）与 `evals/run_cluster_one_liner.py`（A4：格式引用 100%、语义 ≥85%，含 `--dry-run`）；本次仅 dry-run 通过，完整真实评估留 M2 收口 |
| 关键坑 | ① 增量归簇只处理未入簇证据，改主题词重分类后旧草稿簇不会自动迁簇（TD-033），重建顺序：先清 `cluster_evidence`/`cluster` 再 `clusters generate`；② 合并/拆分后要重跑 `clusters one-liners`（旧候选被清空，TD-034）；③ 本地跑 CLI/测试时 `logs/llm_calls.jsonl` 可通过 `APP_RUNTIME_DIR` 指到临时目录避免污染仓库；④ 容器内 prompts 挂 `/prompts:ro`、logs 挂 `/app/logs` |
| 新登记 TD | TD-031（碎片化：4362/4711 单条簇）、TD-032（0.85 无语义核验）、TD-033（增量不自动重建）、TD-034（one_liner 需重跑）、TD-035（仅 OpenAI 兼容）、TD-036（JSONL 无轮转）、TD-037（input_tokens 暂为 null） |
| 下一步 | **DR-023 指标与快照**（先出设计简报） |

### 1.5 DR-021 做到哪了（2026-12-26）

| 项 | 结果 |
| --- | --- |
| 迁移 / 模型 | `backend/migrations/versions/0002_theme_classification.py`：`evidence` 加 `theme_classified_at`、`theme_audit JSONB` + 部分索引 `idx_evidence_unclassified`；新表 `theme_candidate`（`evidence_id` 唯一，status `pending/resolved/ignored`，`resolved_theme_id`，`snippet ≤60` 字）；`env.py` 的 `MANUAL_INDEXES` 加该部分索引；`alembic check` 无漂移 |
| 匹配纯函数 | `backend/app/pipeline/theme_match.py`：`normalize_text`（NFKC+casefold）、`compile_rules`（跳过停用主题/空词/非法正则并 warning）、`classify_text`、`build_audit`；仲裁 `priority DESC → 命中条数 DESC → theme_id ASC`；未命中 `theme_id=NULL` 进候选池，不建"其他"兜底 |
| 服务 | `backend/app/services/themes.py`：`seed_themes`（按 code 只插不覆盖）、`list_themes`、`classify_pending(limit=None, reclassify=False)`（每次现查 `theme` 表；命中时只把 `pending` 候选转 `resolved`，`ignored` 保持；未命中 upsert 候选；整批单事务，失败回滚并标 `task_run=failed`） |
| 配置 | `config/themes.seed.yaml`：**13 主题 / 255 关键词 / 21 正则**（12 个具体抱怨主题 + `generic_rant` 泛化差评与情绪宣泄，priority 20 低于全部具体主题；2026-12-26 D11 定稿）；运行期只读 DB；`theme_config.py` 只供 seed 读取 |
| CLI | `python -m app.cli themes seed\|list [--json]\|classify [--limit N] [--all]` |
| task_run | `classify_themes` / source=`theme_rules` / `added_count`=命中数 / `error_message` 记 scanned/matched/unmatched/candidates_added/candidates_resolved/reclassify |
| 测试 | `pytest` 106 passed（原 74 + 新增 32：`test_theme_match_units.py` 17 + `test_themes.py` 15；`test_migration.py` 补表/索引断言；种子测试断言 13 主题 + `generic_rant` 优先级低于所有具体主题）；ruff / format / mypy 全绿 |
| 真实冒烟 | 定稿 13 主题 `themes classify --all`（task_run #21，45.5s）：10500 条 `matched=5501 (52.4%)`、`unmatched=4999 (47.6%)`、`candidates_added=0`、`candidates_resolved=912`；分布 `pricing_vip 1247 / ads_wall 1011 / generic_rant 912 / feature_gap 677 / crash_perf 403 / ui_ux 338 / customer_service 248 / login_account 174 / data_loss 144 / privacy_security 132 / notification 113 / update_bug 88 / search_content 14`；**差评子集（`rating ≤ 3`，5847 条）命中 4188、未命中 1659 = 28.4% ≤ 30% ✅**；全量未命中 4999 条中 4–5 星/无评分 3340 条 |
| 关键坑 | ① 扩词后 `themes seed` 不覆盖已有 code：dev 库需先 `UPDATE evidence SET theme_id=NULL,...; DELETE FROM theme_candidate; DELETE FROM theme;` 再 `themes seed` + `themes classify --all`（或 DR-044 后台改词）；② 种子关键词不得与 `backend/app/**/*.py` 任何子串撞字（GWT-5 静态断言），改词后先跑 `pytest tests/test_theme_match_units.py`；③ 仓库内 `cli.py` / `test_migration.py` 索引里是 CRLF、其余文件 LF，编辑后按 `git ls-files --eol` 保持原行尾避免整文件 diff |
| 新登记 TD | TD-026（`--all` 无试跑对比→DR-044）、TD-027（正则无回溯超时→DR-044）、TD-028（关键词无语义边界→M2 收口抽检）、TD-029（seed 与 DB 漂移→DR-044）；**TD-030 已关闭**（D11 + task_run #21 实测差评子集未命中 28.4%） |
| 下一步 | **DR-022 簇生成**：设计简报 `docs/design-briefs/DR-022.md` 已合并（PR #21），待负责人确认 K1–K7 后编码（M2 口径见 `docs/spec.md` D11） |

### 1.4 DR-013 做到哪了（2026-12-24）

| 项 | 结果 |
| --- | --- |
| 清洗映射 | `backend/app/pipeline/normalize.py`：`clean_body`（折叠空白/去控制字符/截断 1000）、`make_summary_60`（去 emoji、≤60 字、59+…）、`hash_author`、`compute_dedup_hash`（design §3.2 公式）、`build_evidence_values`（坏 payload 返回 None 计 skipped） |
| 配置 | `config/evidence.yaml`：`body_max_chars=1000`、`summary_max_chars=60`、`embed_max_chars=300`、嵌入重试 2 次退避 1→10s；读取器 `backend/app/pipeline/config.py` |
| 嵌入客户端 | `backend/app/embedding.py`：`POST {BGE_M3_ENDPOINT}/embed`，批 ≤8（`.env` `BGE_M3_BATCH_SIZE`），超时 60s，重试 2 次（4xx 不重试），校验条数/1024 维/有限值；`EmbeddingError`；**零向量/随机向量绝不写** |
| 服务 | `backend/app/services/evidence.py`：`normalize_pending`（待办 = raw_review 无同 `(product_id, source_ref)` 的 evidence；`insert_evidence` `ON CONFLICT (dedup_hash)` 兜底）、`embed_pending`（待办 = `embedding IS NULL`；每批 commit；服务不可用即停 → degraded + `pending_embedding`） |
| CLI | `evidence normalize [--limit N]`、`evidence embed [--limit N]`、`evidence run [--limit N]`；embed degraded 退出码 1 |
| task_run | `normalize_evidence`（source=appstore_review，added_count=新建数，error_message 记 scanned/created/merged_duplicates/skipped）；`embed_pending`（source=embedding，added_count=补齐向量数，degraded 时 error_message={"pending_embedding": N}） |
| 测试 | `pytest` 74 passed（原 41 + 33）：纯函数 16 + HTTP mock 8 + 真库 9（GWT-1~5、幂等、limit、批大小、CLI） |
| 真实冒烟 | 容器内 `evidence normalize`：1000 条 raw_review → created 1000 / merged 0 / skipped 0；真实 bge-m3 嵌入正常（8 条约 12s，CPU 形态慢）；`BGE_M3_ENDPOINT` 指到不可用地址 → degraded、退出码 1、embedding 仍 NULL；恢复后再跑只补空向量 |
| 数据库现状（开发库） | `evidence` 1000 行；`max(length(summary_60))=60`；覆盖 2026-07-22 ~ 2026-12-22；向量已补齐约一半（后台任务逐批 commit，未补完的可随时 `evidence embed` 续跑） |
| 新登记 TD | TD-021（坏 payload / 合并重复行每次重扫）、TD-022（author_hash 无盐，M2 前评估）、TD-023（evidence.env 恒 live，随 DR-045 传回填标记）、TD-024（lang 固定 zh，M2 看英文占比） |

### 1.3 DR-012 做到哪了（2026-12-24）

| 项 | 结果 |
| --- | --- |
| 采集器 | `backend/app/collector/`：`ReviewSource` 协议 + `AppStoreReviewSource`（iTunes RSS 分页、超时 10s、重试 3 次指数退避、限速间隔），新渠道只需实现协议 |
| 服务 | `backend/app/services/products.py`（种子/列表/增停启）、`collection.py`（编排、cursor 断点续跑、`fail_streak` 熔断、task_run 状态映射） |
| 落库 | `backend/app/repositories/raw_review.py`：`ON CONFLICT DO NOTHING RETURNING id`，同日重跑 `added_count=0`；`pipeline/normalize.py` 业务日按 `Asia/Shanghai` 取 date |
| CLI | `python -m app.cli products seed\|list\|add\|disable\|enable`、`collect reviews [--track-id]`（退出码 0 成功/partial、1 degraded、2 已知异常） |
| 配置 | `config/products.seed.yaml`（47 款 / 13 品类）、`config/collector.yaml`（URL/UA/超时/重试/间隔/id）；compose 给 api/worker/scheduler 挂 `./config:/config:ro` |
| 测试 | `pytest` 41 passed（原 21 + 采集器 20）：解析容错、业务日边界、重试退避、GWT-1~5、停用/种子/增停启/CLI |
| 真实冒烟 | 容器内 seed 13/47；实采 6 款产品共 1000 条（喵喵记账 200、团团记账 150、鲨鱼/iCost/随手记 650）；同日重跑 `added_count=0` |
| 关键坑 | Apple 限流会返回 HTTP 200 + 空 feed → **第 1 页空按失败页（`FetchError`）**，产品 failed → 运行 degraded；第 2 页起空才是正常末页 |
| 新依赖 | `tzdata==2025.2`（Windows 无系统时区库）；新增技术债 TD-017~TD-020 |

### 1.2 DR-011 做到哪了（2026-12-23）

| 项 | 结果 |
| --- | --- |
| 迁移 | `backend/migrations/versions/0001_initial_schema.py`：19 张表 + `vector` / `pg_trgm` 扩展 + 5 个手工索引（hnsw / gin trgm / DESC） |
| 模型 | `backend/app/models/`（base / catalog / theme / metrics / tasks / users），`Base.metadata` 即 `target_metadata` |
| 真库升级 | 容器内 `alembic upgrade head` 成功，`alembic current` = `0001 (head)`，`public` 下 20 张表（19 + `alembic_version`） |
| 漂移检查 | `alembic check` → `No new upgrade operations detected.` |
| 本地测试 | `pytest` 21 passed（原 14 + 迁移 7），含 `dedup_hash` 二次写入返回 `created=False`、`snapshot` NULLS NOT DISTINCT、`downgrade base` 清表后可重升级 |
| 门禁 | ruff / ruff format / mypy 全绿；CI 的 backend job 新增 `pgvector/pgvector:pg16` service 供迁移测试用 |
| 顺带关掉 | TD-013：CI 改 `uv sync --frozen` + `npm ci`，Dockerfile 改 `uv sync --frozen` |

### 1.1 DR-001 实际跑通的东西（已并入 main）

| 项 | 结果 |
| --- | --- |
| 六服务 | `docker compose ps` 全部 `healthy`（postgres / redis / embeddings / api / worker / scheduler + frontend，共 7 个容器） |
| 后端探活 | `GET /healthz` → `200 {"status":"ok","db":"ok","redis":"ok","embedding":"ok"}` |
| 嵌入维度 | 容器内 `POST http://embeddings:80/embed` → `1 × 1024`（bge-m3，A3 决策对得上） |
| 前后端联通 | `GET http://127.0.0.1:3000/` 页面 SSR 显示"后端存活：ok"（frontend → `http://api:8000`） |
| 心跳 | worker / scheduler 的 `heartbeat_is_fresh()` 均 `True`，container healthcheck 用同一函数判断 |
| 后端本地门禁 | `ruff check` 通过、`ruff format --check` 通过、`mypy app` 通过、`pytest` 14 passed |
| 前端本地门禁 | `eslint .` 通过、`tsc --noEmit` 通过、`next build` 成功（15.5.29） |
| compose 契约测试 | 6 项断言全绿（服务齐、限额齐、healthcheck 齐、端口避让、嵌入镜像固定、api 等依赖健康） |

### 1.0 2026-12-23 状态（历史）

| 项 | 状态 |
| --- | --- |
| 当前阶段 | 阶段三（功能点循环） |
| 当前里程碑 | M1 数据底座（进行中）；M0 收口仍待做（不阻塞 M1 开发） |
| 当前功能点 | **DR-011 数据表与迁移**：已合并（PR #4，squash `a743c92`），main 推送 CI 绿；**未做独立审查**（TD-015） |
| 分支 | `main`（工作区干净） |
| 最近 CI | PR #4 四项全绿；main 推送 CI 绿（run 51372190495：密钥扫描 / 变更范围识别 / 前端门禁 / 后端门禁 全 success，后端 job 含 pgvector service） |
| 未提交改动 | 无 |
| 一期交付 | **未上线**（层 3 未启动，符合预期） |

## 2. 环境启动

```powershell
# 前置：Docker Desktop 已启动；另一套项目（campus-elf）容器必须已停止（内存不够）
cd E:\Practice_Project\Project_LLM\LLM-07-DemandRadar

docker compose up -d            # 首次会自动构建 api/worker/scheduler/frontend 镜像
docker compose ps               # 七个容器应全部 healthy
docker compose exec -T api alembic upgrade head              # 迁移到最新（DR-034 为 0003_intent_term）
docker compose exec -T api python -m app.cli search seed-terms  # DR-034 意图词表幂等灌库（已存在跳过，可重复执行）
curl http://127.0.0.1:8000/healthz
curl http://127.0.0.1:8083/health
```

| 服务 | 宿主地址 | 说明 |
| --- | --- | --- |
| 前台 | http://127.0.0.1:3000 | Next.js SSR |
| API | http://127.0.0.1:8000 | `/livez` `/healthz` `/api/docs` |
| 后台 | http://127.0.0.1:3000/admin | 尚未实现（DR-041） |
| 嵌入 | http://127.0.0.1:8083 | TEI，容器内 80 |
| 数据库 | 127.0.0.1:15432 → 容器 5432 | **占用 5432 的是另一套项目，本项目错开到 15432** |
| Redis | 127.0.0.1:16379 → 容器 6379 | 同上，6379 被占 |

`.env` 已经写全（30 个键）：4 个 LLM 键（项目负责人原有）+ 数据存储、嵌入、鉴权、运行参数、`HF_ENDPOINT`。管理员初始密码在 `.env` 的 `ADMIN_INIT_PASSWORD`（第 27 行附近），不在任何文档/聊天里留副本。

## 3. 门禁命令

```powershell
cd E:\Practice_Project\Project_LLM\LLM-07-DemandRadar\backend
uv sync --dev
uv run ruff check .; uv run ruff format --check .
uv run mypy app
uv run pytest -q
uv run alembic upgrade head; uv run alembic check   # M1 起生效

cd ..\frontend
npm install
npm run lint; npm run typecheck; npm run build
```

CI（`.github/workflows/ci.yml`）：`changes` 判范围 → `backend`（ruff/mypy/pytest/compose 校验）/ `frontend`（lint/typecheck/build）→ `secret-scan`（gitleaks，必跑）。同一 PR 新推送取消旧运行。

## 4. 文档地图

| 文件 | 作用 | 谁维护 |
| --- | --- | --- |
| `AGENTS.md`（根目录，必须在根） | 开发需求说明书，最高约束；AI 工具按约定只读根目录同名文件 | 项目负责人；修改需确认 |
| `docs/spec.md` | 功能点与验收标准、决策记录 | 随功能点更新 |
| `docs/milestone.md` | 开发顺序与收口条件 | 里程碑边界更新 |
| `docs/design.md` | 数据表、接口、参数、ADR | 随实现更新 |
| `docs/tech-debt.md` | 技术债台账 | 每个 PR 登记 |
| `docs/review-log.md` | 审查记录 | 每个 PR |
| `docs/product-candidates.md` | 首版采集产品清单（含勾选） | D9 定稿后归档不删 |
| `docs/design-briefs/` | 功能点设计简报 | 每个功能点开工前 |
| `config/products.seed.yaml` | 采集目录的**初始化种子**（47 款），只在首次装载/灾后重建时读；运行期以 `product` 表为准 | 清单变更时同步 |
| `benchmarks/` | 压测与吞吐报告 | 涉及性能的功能点 |

🟡 目录规则：**根目录只放"工具必须在根才能工作"的文件**（`AGENTS.md`、`.env`、`.env.example`、`.gitignore`、`docker-compose.yml`、`.nvmrc`、`.pre-commit-config.yaml`、`README.md` 与代码目录），**所有给人读的过程文档一律进 `docs/`**，`config/` 只放程序会读的配置。

## 5. 已知环境坑（全部实测过）

1. **内存**：WSL2 上限 12G，本项目硬限合计约 11.0G。`campus-elf` 一套同时在跑（约 7G 实测）会直接 OOM，开发前必须停掉那套。
2. **embeddings 吃内存**：ONNX float32 的 bge-m3 常驻 **3.23G**。给 2.5G 会反复被 OOM 杀掉并重启（实测 `RestartCount=7`，`docker inspect` 里 `OOMKilled` 却是 false，只有 `docker stats` 能看到 99.7% 打满——排查时别只看 `OOMKilled`）。
3. **embeddings 首次启动慢**：加载 2.3G 权重约 40–60s，`start_period` 已给 120s；`down` 后立刻 `up` 会经历"healthy → starting"的假抖动，等 1 分钟再看。
4. **TEI 参数**：`cpu-1.9.4` 不认 `--max-input-length`（直接 `unexpected argument` 退出）。可用参数只有 `--model-id / --revision / --port / --auto-truncate / --dtype / --max-batch-tokens / --max-client-batch-size`。抄参数前先 `docker run --rm <image> --help`。
5. **Docker Hub 直连不通**：本机 `docker pull node:22-alpine` 报 IPv6 dial timeout，Docker Hub 完全不可达。解法不改守护进程配置：`docker pull docker.m.daocloud.io/library/node:22-alpine` 然后 `docker tag ... node:22-alpine`。`python:3.13-slim`、`pgvector:pg16`、`redis:7-alpine`、TEI 镜像本机已有，无需重拉。
6. **模型缓存复用**：`demand-radar_hfcache` 卷已从 `campus-elf_tei_models` 拷入 `models--BAAI--bge-m3`，所以首次启动不联网下载。若删卷重建，`HF_ENDPOINT=https://hf-mirror.com` 已在 `.env` 里备用。
7. **端口**：5432 / 6379 被 `campus-elf` 占用 → 本项目 15432 / 16379；8081 被其 TEI 占用 → 本项目 8083；3000 / 8000 空闲。
8. **前端 SSR 不能打 127.0.0.1**：容器内 `127.0.0.1` 是 frontend 自己，服务端必须用 `API_INTERNAL_BASE=http://api:8000`；`NEXT_PUBLIC_API_BASE` 只给浏览器用。
9. **评论时间**：RSS 返回美西时间（`-07:00`），入库必须转 UTC+8 后取 `date`，否则"近 7 日"会错一天。
10. **RSS 延迟**：最新评论通常滞后 1–2 天，前台文案一律"数据截止 X 日"，不写"今天"。
11. **工具链**：Python 3.13.16、uv 0.11.17、Node 22.23.2、npm 10.9.8、git 2.32、gh 已登录 `huluqiwa`；**k6 未安装**（TD-005），psql 未装（用容器内的）。
12. **`alembic.ini` 不能有非 ASCII 字符**：configparser 在 Windows 下按系统 locale（GBK/CP936）读文件，ini 里有中文会在本地 `pytest` / `alembic` 时抛 `UnicodeDecodeError`。凡改 `alembic.ini` 只用英文。
13. **迁移入口**：`docker compose exec -T api alembic upgrade head`（镜像已重 build 才能看到新迁移）；本机 `pytest` 直接连 `127.0.0.1:{POSTGRES_HOST_PORT}` 的 `demand_radar_test`（测试自建自删），不碰业务的 `demand_radar`。
14. **手工索引**：hnsw / gin trgm / 带 `DESC` 的 4 个索引由迁移原生 SQL 创建并在 `migrations/env.py` 的 `include_object` 里排除比对；新增此类索引须同时加到该过滤列表 + `test_migration.py` 的断言。
15. **容器内跑 CLI 才能读配置**：`api`/`worker`/`scheduler` 已挂 `./config:/config:ro`；改动后要 `docker compose up -d`（不是只 build）让新挂载生效。宿主机直接跑 `python -m app.cli` 时靠 `find_config_file()` 回退到仓库 `config/`。
16. **iTunes RSS 非官方接口限流**：会返回 HTTP 200 + 约 865 字节空 feed（隔几分钟可能恢复）。所以第 1 页空 = 失败页，不是"0 条成功"。
17. **本机 `pytest` 需要 Docker 的 postgres 在跑**（测试库 `demand_radar_test` 由 conftest 自建自删），且 `backend` 是独立 PyPI 项目：`uv add` 要在 `backend/` 下执行。
18. **CPU 嵌入慢**：bge-m3 在本机 CPU 形态实测 **8 条约 12s**（批量 ≤8 限制下 1000 条约 20 分钟，长文本更慢）。日批量上来后按 design §2.1 观察是否切 GPU profile；手工冒烟建议用 `evidence embed --limit 8/16`。
19. **主题归类 10500 条约 62s**（单事务逐条 UPDATE/upsert，2026-12-26 实测）：`themes classify --limit 50` 可用于小批量冒烟；改词后需 `themes classify --all` 全量重算才能刷新已归类证据。
20. **改 `config/themes.seed.yaml` 不会自动更新已 seed 的库**：`themes seed` 只插不改；dev 库需要手动清 `evidence.theme_id` + `theme_candidate` + `theme` 后重新 seed/classify（或等 DR-044 后台改词）。改词先跑 `pytest tests/test_theme_match_units.py` 过 GWT-5 撞字检查。
21. **归簇增量与重建**：`clusters generate` 只处理未出现在 `cluster_evidence` 的证据；改完主题词重新 `themes classify --all` 后，旧草稿簇不会自动改主题/重建。需要重建时按顺序清 `cluster_evidence`/`cluster`（及其 `cluster_version`，当前未发布为空）再跑 `clusters generate`，并重跑 `clusters one-liners`。
22. **LLM 冒烟/测试会写 `logs/llm_calls.jsonl`**：容器内自动挂到 `/app/logs`（宿主 `./logs`）；主机 pytest 或脚本可用环境变量 `APP_RUNTIME_DIR` 指向临时目录，避免把测试假调用混进真实观测日志。

23. **M2 收口写库顺序**：合并簇 11 组 → `metrics compute` 刷新指标 → 写反证（仅 draft 可写）→ `publish --dry-run` 核对 → 正式发布。合并会清空 `one_liner`（TD-034），发布后不能再写反证（K3）；`metrics compute` 只 upsert 活跃簇，归档簇旧快照会留在 `snapshot` 表（TD-041）。
24. **宿主机跑 M2 CLI**：`.env` 的 `DATABASE_URL` 使用容器名 `postgres:5432`，宿主直接 `uv run python -m app.cli ...` 需在进程内派生 `@127.0.0.1:15432` 覆盖；不要在日志/回复打印连接串或密码。`docker compose` 的 api/worker/scheduler 是旧镜像构建，未 rebuild 前容器内没有 PR #30 新子命令。
25. **DR-031 压测与首页**：k6 二进制在本机 `benchmarks/.bin/`（已 gitignore，不进 git；Windows `k6.exe` 与 Linux amd64 各一份）；正式压测需在 compose 同网络容器里跑 Linux k6（`docker run --rm --network demand-radar_default ...`），宿主 Windows k6 经 Docker 端口转发约 120–150 rps 瓶颈。前端默认 4 workers（`FRONTEND_WORKERS`，1–16）、每 worker 页面 HTML 缓存 300s（`HOME_HTML_CACHE_TTL_MS`）、`compress:false`；修改前端代码/镜像后要 `docker compose build frontend && docker compose up -d frontend`。压测时 `campus-elf` 未停（带背景负载通过），严格基线可停掉后复测。
26. **DR-032 档案页**：① dev 库没有恰好覆盖 18 天的产品：product 1 覆盖 28 天（`coverage_lt_30d`），product 16 快照 `sample_sufficient=false`（`evidence_lt_30`）；18 天边界用真库集成测试验证；② `backend/app/**/*.py` 不能出现主题种子关键词字面量，状态句输出“差评”用 Unicode 转义常量；③ 档案页只有后端 Redis 300s 缓存，key `demandradar:public:profile:{product_id}`，证据下钻不缓存；改档案服务/路由后要重建 api 镜像，改前端后重建 frontend；④ `frontend/components/ProductEvidencePanel.tsx` 导出名是 `ThemeEvidencePanel`，不要按文件名导入；⑤ 前端 `Next` 的 `/product/[id]` 为 `force-dynamic`，构建不依赖后端。
27. **DR-033 需求卡页**：① `backend/app/**/*.py` 仍不得出现主题种子关键词字面量（“新版/新版本/差评/广告/会员…”共 254 个），文案写“最新发布快照”而非“最新版本快照”；② 需求卡详情只有后端 Redis 300s 缓存，key `demandradar:public:cluster:{cluster_id}`，证据接口不缓存；改服务/路由后重建 api 镜像，改前端后重建 frontend；本地冒烟若发现截止日/内容陈旧，先清对应 `demandradar:public:cluster:*` key（TD-050）；③ 首页 HTML 缓存用 `renderToStaticMarkup`，`HomePageView`/`ClusterCard` 内不能渲染 Next 客户端 `Link`，卡片链接用原生 `<a>`；④ 前端 `/cluster/[id]` 路由目录在 PowerShell 下用 `-LiteralPath` 访问；⑤ `data_cutoff` 为全局 `max(evidence.review_date)`（dev 2026-12-22），不是簇内证据最大日期。
28. **DR-034 搜索三分支**：① `backend/app/**/*.py` 新增静态检查：不得出现 `config/intent_terms.seed.yaml` 任意词条与 `prompts/conclusion.md` 完整 fallback/长片段文案（`test_search_units.py::{test_gwt5_no_intent_seed_terms_in_app_code,test_gwt7_no_conclusion_copy_in_app_code}`），改 app 内中文注释/字符串前先跑 `uv run pytest -q tests/test_search_units.py tests/test_theme_match_units.py`；② 品类别名不要恢复裸“扫描”，已用 `pdf工具`/`扫描文档`；③ 改意图词/模板/参数后：词表需 `search seed-terms`（只插不改，已存在跳过）或直接改 `intent_term`，配置/模板改动需重启 api 容器加载；前端改动需重建 frontend；④ 搜索不缓存响应，`TD-050` 无新增 key；纠错 `POST /api/search/corrections` 经 Next 代理转发（Hotfix A 后：代理先校验来源 / 内容类型 / 请求体上限，只原样转发放行头；后端两级计数闸——全站总闸默认 30 次/小时、按客户端闸默认关闭，阈值在 `config/search.yaml` 的 `correction_*`，请求体上限 `CORRECTION_MAX_BODY_BYTES` 在 `.env`），不存原始 IP；**一小时内反复跑 E2E 前先删 Redis 键 `demandradar:search:correction:global`**（全站总闸会被测试写满），测试数据按幂等键 `e2e-` 前缀清理；⑤ 档案旧缓存缺 `recent_theme_changes_7d` 会自动重查；旧缓存缺 `coverage_stale` / `coverage_short` 时按“无标记”返回，最长 300 秒后随缓存刷新；⑥ 一键 375/1280 无横向溢出可用 Chrome CDP 检查文档 `scrollWidth == innerWidth`（无需改代码）。
29. **Hotfix A 纠错防刷与横幅**：① 可信跳数 N 取的是 `x-forwarded-for` 倒数第 N 跳（跳数 1 = 最后一跳，即网关写入的真实地址），写真库测试时不同“客户端”要让最后一跳不同，否则会被判成同一个人；② 孤立代理项没法用 httpx 的 `json=` 发送（客户端编码就失败），要用 `json.dumps` 转义后的 ASCII `content=`；③ `backend/app` 里新增中文注释/字符串前先跑 `uv run pytest -q tests/test_search_units.py`（两条静态扫描：意图种子词条、模板长片段）；④ 改前端代理后要重建 frontend 镜像，E2E 跑的才是新代码；⑤ 档案横幅的“数据停滞 / 覆盖不足”判定是纯函数 `_coverage_flags`（停滞优先、两者互斥、未知边界不参与判定），改规则先改 `test_public_profile_units.py`；防刷计数闸在 `rate_limit.window_allows`（先 INCR 再 `EXPIRE … NX`，需要 Redis 7；每个时间窗只在第一次拒绝时记日志）。
30. **Hotfix C 性能与缓存**：① **连接释放顺序**：搜索接口算完响应后必须先把请求会话 `rollback` 还给连接池，再注册后台日志任务——否则后台任务写库时要新连接、请求会话又占着连接，高并发下会互相等待到连接池超时（首轮复测 53.7% 错误的根因）；任何“响应后后台写库”的改动都要守这个顺序。② **日志缓冲是进程内的**：8 个 API 进程各自缓冲、各自批量写；每批 ≤ `search_log_flush_batch`（200），满 `search_log_flush_interval_seconds`（1s）触发；lifespan 启动 `search_log_flush_loop` 定时落库（低流量不依赖下一次搜索），每次最多连续写 5 批（`search_log_flush_max_batches_per_tick`）；正常停机时取消任务并尽量写完剩余批次（写库中途被取消会把本批放回缓冲重写，极端可能重复少量日志）；异常退出最多丢约 1–2 秒日志（高负载锁占用时可积到 `search_log_max_buffer` 5000 条），满丢弃计 `_log_dropped`、写失败计 `_log_failed`（warning 里 `dropped_total` / `failed_total`），参数在 `config/search.yaml`（TD-074）。③ **参考表缓存 30s**（`config/search.yaml` 的 `reference_cache_ttl_seconds`，每 API 进程各自一份）：改词表或跑完 `metrics compute` 后最多 30s 才在全部 API 进程生效（TD-075）；测试里改库后要断言立即可见时，把该值设 0 或调 `reset_reference_cache()`（`conftest.py` 已自动重置）；单飞锁无超时（TD-076）。④ **前端页面缓存**：档案页/需求卡页用 `renderToStaticMarkup` 渲染并缓存，页面里不能再引入 Next 客户端组件/Link（`eslint` 仅对六个组件关闭 `no-html-link-for-pages`）；改页面后浏览器看不到变化时先等 TTL（默认 300s）或把 `PROFILE_HTML_CACHE_TTL_MS`/`CLUSTER_HTML_CACHE_TTL_MS` 设 0/重启前端；需求卡 `generateMetadata` 元数据缓存独立 30s（`CLUSTER_META_CACHE_TTL_MS`，同键单飞）；搜索页接口结果缓存 30s（`SEARCH_RESULT_CACHE_TTL_MS`）；降级页（含证据接口失败）只缓存降级 TTL（`PAGE_HTML_CACHE_DEGRADED_TTL_MS`，默认 5s）；页面缓存条数 `PAGE_HTML_CACHE_MAX_ENTRIES`（64）、SSR 数据缓存条数 `SSR_DATA_CACHE_MAX_ENTRIES`（256）；降级判定在 `frontend/lib/degraded.ts`。⑤ **本机 Docker 磁盘极慢**：单次事务提交约 10–40ms，检查点偶发 120–140s；压测/调试时 `search_log` 的 autovacuum 会放大尾延迟（对照实验已做、实验后已恢复默认）；本机压测数字仍受此影响，不代表生产上限。⑥ **联调排查**：`pg_stat_activity` 里大量 `idle in transaction` 往往是请求会话没释放；容器内无 ptrace 权限，py-spy 不可用，可在进程内起调试服务定时打印任务堆栈（调试后记得删文件并重建容器）。⑦ 压测前后清理：`DELETE FROM search_log WHERE id > <压测前 max id>`、`DELETE FROM feedback WHERE idempotency_key LIKE 'e2e-%'`、`redis-cli DEL demandradar:search:correction:global`；重建 api 容器才会回到干净镜像与 8 进程。⑧ 前端纯逻辑单测：`cd frontend && npm run test:unit`（Node 22.18+ 原生剥离 TS，直接导入 `lib/*.ts`；缓存 10 项 + 鉴权代理 6 项 + 客户端鉴权 5 项 + 缓存失效 2 项，共 23 项；CI 前端 job 已接入）。⑨ 覆盖率并发配置（TD-072）：`backend/pyproject.toml` 的 `[tool.coverage.run]` 有 `concurrency = ["greenlet", "thread"]`，删掉会让 SQLAlchemy 异步用例的 `await` 之后代码重新漏记；本地跑覆盖率需 greenlet 已装（SQLAlchemy 异步依赖自带）。

31. **DR-041 鉴权与登录**：① `backend/app/**/*.py` 不得出现主题种子关键词字面量：本轮已避开「账号」「权限」「授权」「密码错误」「注册失败」等（静态扫描 `test_theme_match_units.py::test_gwt5...` 会拦），新加中文注释/文案前先跑这两条静态扫描；② `config/auth.yaml` 修改后需重启 api；`.env` 的 `ACCESS_TOKEN_MINUTES`/`REFRESH_TOKEN_DAYS`/`COOKIE_SECURE`/`JWT_SECRET`/`ADMIN_EMAIL`/`ADMIN_INIT_PASSWORD` 已有，勿打印/入库；③ 新部署/清库后先跑 `docker compose exec -T api python -m app.cli users ensure-admin` 初始化管理员（幂等，不打印密码）；④ 认证代理 `/api/auth/[action]` 必须透传 Cookie 与多个 Set-Cookie（用 `headers.getSetCookie()` 逐条 append），204 响应要 `new NextResponse(null)`；改前端后重建 frontend；⑤ 审计日志 `logs/audit.jsonl`（挂载 ./logs:/app/logs，JSONL 仅追加，不含邮箱/密码/令牌）；本地 E2E 后可按 e2e/README 清理测试用户与审计测试文件；⑥ 测试里若用共享会话调用登录后，锁定分支会 `rollback` 导致 ORM 对象过期，断言用提前保存的 id/email；⑦ E2E 管理员壳用例需 `E2E_ADMIN_EMAIL`/`E2E_ADMIN_PASSWORD`（临时测试管理员，跑完删除）；全量 E2E 后清理 `e2e-%@example.com` 用户、`feedback e2e-`、`search_log` 增量与 Redis 纠错总闸键。

32. **DR-044 词表配置与试跑**：① 试跑严格只读业务表（查询后 `rollback`），但会追加 `logs/audit.jsonl` 的 `theme_dryrun`/`intent_term_dryrun` 审计事件，本地 E2E 后可删除该测试日志文件；② 主题试跑草稿须包含完整规则列表（前端把当前列表 + 当前编辑草稿一起提交），含非法规则会 422；③ 意图词保存后 `publish_reference_invalidation` 向 `demandradar:cache:invalidate` 发 `{scope:"reference"}`（1s 超时），API 8 进程与前端 4 worker 都订阅（`PUBSUB NUMSUB` 应为 12）；Redis 故障只 warning，最多 30s TTL 生效（TD-086）；④ 主题保存只影响下次 `classify_pending`，历史证据需另行重跑归类；⑤ `ADMIN_MAX_BODY_BYTES` 默认 1 MiB（`frontend/lib/auth-proxy.ts` 与 compose/.env.example），改小会导致大词表试跑 413；⑥ 改前端后重建 frontend 镜像再跑 E2E；E2E `admin-themes.spec.ts` 会恢复主题/意图词原值并删除普通测试账号，但会留下审计日志与 `updated_at` 变化，按 e2e/README 清理。

## 6. 未处置技术债

见 `docs/tech-debt.md`，共 **86 条**（TD-001~TD-086）。DR-044 关闭 TD-026/029/059/075，TD-027 保留已延后（静态校验已落地、运行期正则超时仍缺），新增 TD-086（参考缓存主动刷新依赖 Redis pub/sub，故障退化 30s TTL，去层 3 告警/复核）；DR-043 关闭 TD-044/045/047/050/056/073，新增 TD-085（缓存失效依赖 Redis pub/sub 与前端 redis 依赖，去层 3 复核）；DR-042 更新 TD-061（关注按钮写 general 反馈，已完成）、TD-083（前端自动刷新接线，已完成），新增 TD-084（后台待处理反馈只读，无处理动作，去 DR-045/DR-043）；DR-041 新增 TD-078（自注册无邮箱验证/来源限流，去 M4 收口评估）、TD-079（登出后 access 最长 2h 有效，去层 3 安全硬化）、TD-080（审计 JSONL 无轮转/保留自动化，含同步写与匿名 401 放大，去 DR-045/047 与层 3）、TD-081（过期/撤销 session 行不清理，去层 3 前）、TD-082（无后台踢下线/停用界面，去 DR-045）、TD-083（已完成）。DR-034 新增 TD-059（意图词表后台增删/试跑界面未做，去向 DR-044/M4）、TD-060（搜索日志 90 天匿名化未实现，去向 M4/层 3 前）、TD-061（“我要关注这类问题”仅提示登录后开放，去向 M4 登录/监控）、TD-062（在线向量召回可降级/未缓存/未单独压测调优，去向二期评估；接口性能项随 M3 收口关闭）；Hotfix A 新增 TD-063（全站总闸可被单人用满，去向层 3 告警）、TD-064（Redis 故障时防刷放行，去向层 3 告警）、TD-065（按客户端闸默认关闭及开启前提，去向层 3 网关接入）、TD-066（横幅标题写死“7 天”，去向 M4 配置管理）、TD-067（限流哈希复用 `jwt_secret`、计数键前缀写死，去向层 3 安全硬化）、TD-068（`API_FETCH_TIMEOUT_MS` 未透传，Hotfix C 已完成关闭）、TD-069（前端无单元测试基建，去向层 3 前评估）、TD-070（代理本地错误体无 `trace_id`，去向层 3 可观测）、TD-071（横幅措辞：2026-12-29 负责人决定改说法，已改并关闭）、TD-072（pytest-cov 对异步等待之后的代码漏记，M3 收口已完成：`pyproject.toml` 加 `concurrency = ["greenlet", "thread"]`）；Hotfix B 新增 TD-073（已发布簇的分数冻结到下次重新发布，去向 DR-043）；Hotfix C 新增 TD-074（搜索日志进程内缓冲 + 定时落库 + `synchronous_commit=off` 的丢失边界，去向层 3 可观测复核）、TD-075（参考表 30s 缓存每进程各自生效，去向 DR-044/M4）、TD-076（参考表重建锁无超时 / reset 仅测试，去向 M4 评估 stale-while-revalidate）；M3 收口新增 TD-077（原 30 条 Minor 逐条明细未落盘；负责人 2026-12-30 确认接受替代处置口径并关闭；M4 起独立审查逐条明细落盘为强制约定）；TD-005 已完成关闭（k6 装好并出压测报告）；TD-048 已完成关闭（`/search` 占位页已替换为搜索三分支页）；TD-010 标已完成（SQL+pg_trgm 必走 + 可降级向量，PR #44；M3 收口复核压测搜索接口 P95 73ms）；TD-069 已更新（Hotfix C 起前端缓存模块有 `node:test` 单测并接入 CI，其余前端纯函数仍只有端到端测试）；无未处置条目。技术债状态统计：已完成 29 / 已采纳 29 / 已延后 30 / 已拒绝 1。

## 7. 下一步

1. **M3 收口已完成（层 2，负责人确认）**：PR #51 合并 main `6ba7032`；确认记录 PR #52 合并 `cda1cdd`；DR-041 设计简报 PR #53 合并 `7deed03`。
2. **DR-041 鉴权登录已完成并合并**：PR #54 squash 合并 main `abec1f5`（main CI run 52769454585 success），feature 分支已删；独立审查首轮 0B/2M/11m + 复审 0B/0M/4m 全部修复，逐条明细见 `docs/review-log.md`；持久化文档回填 PR #55 合并 `613deae`。
3. **DR-042 收藏与反馈已完成并合并**：PR #57 squash 合并 main `e3fad1b`（main CI run 52810956392 success）；设计简报 PR #56；独立审查 0B/2M/6m → 复审 0B/0M/5m 全部修复；文档回填 PR #58 合并 `e6bade1`。
4. **DR-043 后台簇审核发布已完成并合并**：PR #60 squash 合并 main `a4a0a69`（feature 分支已删，main CI run 52949923706 success）；设计简报 PR #59 合并 `d091472`；本地门禁 446 passed / 关键包覆盖率 92% / 前端单测 22 / E2E 46；独立审查 0B/0M/7m 全部修复并落盘 `docs/review-log.md`。
5. **DR-044 主题词表配置与试跑已完成并合并**：PR #63 squash 合并 main `749c953`（main CI run 52993160695 success）；文档回填 PR #64 合并 `ee3bf4f`；本地门禁 459 passed / 关键包 90% / 前端单测 23 / E2E 49；独立审查 3 轮 0B/0M/2m 可合并。
6. **DR-045 任务监控与更新日志已完成并合并**：PR #66 squash 合并 main `bdfc521`（main CI run 53008774963 success）；设计简报 PR #65 合并 `ca0eb5c`；本地门禁 476 passed / 关键包 90% / 前端单测 24 / E2E 51；独立审查 3 轮 0B/0M/4m 可合并并落盘 `docs/review-log.md`；文档回填 PR #67 合并 `cf6bfd1`。
7. **DR-046 每日调度已完成并合并**：PR #69 squash 合并 main `d8f0a6a`（main CI run 53108537558 success）；设计简报 PR #68 合并 `7377dab`；本地门禁 516 passed / 关键包 90% / 前端单测 24 / E2E 50 passed+1 skipped；独立审查 4 轮 0B/0M/5m 可进 PR；下一步 DR-047 采集目录管理。
8. **M4 需跟踪的 M3 遗留**：TD-074/075/076（日志缓冲丢失边界、参考表缓存、锁超时）、TD-062/011（召回质量与重排序留二期）、TD-055/051（SEO 与 gzip 留层 3）；TD-050 已随 DR-043 关闭；M4 起独立审查逐条明细必须写入 `review-log.md`（TD-077 约定）。
9. **其他已知不阻塞 M4 的差距**：28 个已发布簇缺 `one_liner`（TD-034）、4362 个单条簇碎片化（TD-031）、归档快照 11 条残留（TD-041）、B3 通知接入尚未实现（TD-004）、切入角度不能后台编辑（TD-057）、同赛道参照无功能清单（TD-058）；发布入口/归档/重新发布/版本成员冻结已随 DR-043 关闭。
10. **未关闭外部输入**：B1（服务器规格）、B2（域名证书）层 3 前必须关闭；B3 已关闭（口径见 `docs/spec.md` D12）。**一期未上线**（层 3 未启动）。
