# M3 前台 · 里程碑收口验收记录（8.5）

> 记录时间：2026-12-30。范围：M3 全部功能点 DR-031 / DR-032 / DR-033 / DR-034，收口工具 PR #46，以及 M3 收口独立复审带出的 Hotfix A / B / C（PR #47 / #48 / #49）。
> 结论：M3 收口条件 5 项全部达标；复审归并的 5 个问题（D17-P1~P5）全部修复并有复审/压测证据；技术债 77 条全部有处置；M3 验收编号 GWT 均已核对。**负责人已于 2026-12-30 确认 M3 收口（同日确认接受 TD-077 替代处置口径并关闭 TD-077）**；本轮为层 2 里程碑收口，不部署、不上线（一期仍未上线）。本记录随 PR #51 合并 main `6ba7032`（main 推送 CI run 52726576714）。
> 如实披露：最初 M3 独立复审的 30 条 Minor 逐条明细未落盘（TD-077），无法逐条追溯；补救与处置口径见 §6（负责人 2026-12-30 已确认接受替代口径）。

## 1. 功能点完成情况

| 功能点 | PR / squash | main 推送 CI | 审查 |
| --- | --- | --- | --- |
| DR-031 榜单首页 | PR #35 → `b6b6041` | 绿（run 51928472502） | 自审 + M3 收口独立复审 + Hotfix C 性能修复 |
| DR-032 竞品档案页 | PR #38 → `df225b4` | 绿（run 51933220444） | 自审 + M3 收口独立复审 + Hotfix A / B / C |
| DR-033 需求卡页 | PR #41 → `cb4dbde` | 绿（run 51943771159） | 自审 + M3 收口独立复审 + Hotfix B / C |
| DR-034 搜索三分支 | PR #44 → `3fe1b18` | 绿（run 51972236381） | 自审 + M3 收口独立复审 + Hotfix A / C |
| M3 收口工具（Playwright E2E、k6 压测、关键包覆盖率门禁） | PR #46 → `f24d0d6` | 绿（run 51989867880） | 自审 |
| Hotfix A（D17-P1/P2：纠错防刷 + 档案横幅覆盖区间） | PR #47 → `efdb3bc` | 绿（run 52506767633） | 独立审查 3 轮，0 Blocker / 0 Major |
| Hotfix B（D17-P3/P4：替代候选排除停用/样本不足 + 指标任务只改草稿簇） | PR #48 → `8fc0d3a` | 绿（run 52567936144） | 独立审查 0 Blocker / 0 Major / 9 Minor（全部修复） |
| Hotfix C（D17-P5：压测性能修复） | PR #49 → `713a7ad` | 绿（run 52712051685） | 独立审查 2 轮：第 1 轮 0B/5M/4m → 修复；第 2 轮 0B/0M/8m → 全部处置 |

## 2. M3 收口条件逐项核对（milestone.md M3）

| # | 收口条件 | 实测证据 | 判定 |
| --- | --- | --- | --- |
| 1 | 三个页面 + 搜索全链路可点通，Playwright E2E 通过 | 最终镜像 `npm run e2e` **32 passed**（2026-12-30）：首页 1、搜索 6、档案页 4、需求卡页 2、纠错代理 7、版式桌面 6 + 移动 6；覆盖搜索→跳转档案页横幅→主题下钻→原声外链可点、三类意图与低分/长句无证据兜底（关注按钮+纠错入口）、空/超长/特殊字符、草稿 404、双尺寸无横向溢出 | ✅ 达标 |
| 2 | 200 VU 压测：首页 P95 ≤ 1.5s、错误率 ≤ 0.5% | 最终构建 200 VU × 5 分钟：首页 P95 **89 ms**、错误率 **0%**；其余场景同样达标：档案页 196 ms、需求卡页 193 ms、搜索页 433 ms、搜索接口 73 ms（错误率均 0%）；另 200 VU × 30s 带响应体内容断言首页/档案/需求卡/搜索页 checks 全部通过（无降级页），14 个阶段前后端错误日志 0 命中（`benchmarks/k6-m3.md §7`、`benchmarks/k6-m3-final-checks.txt`） | ✅ 达标（超出单页要求，五场景全过） |
| 3 | 首页/档案页/需求卡的 60 字断言全绿 | 后端公开接口只返回 `summary_60` 字段、绝不 SELECT `body`（`test_public_search.py` / `test_public_profile.py` / `test_public_cluster_detail.py` 字段白名单与不泄露正文断言；档案页另断言 `summary_60` ≤60 字）；前端统一 `EvidenceSummary` 组件按字符截断至 ≤60 字（`profile.spec.ts` GWT-1/GWT-5 的 `expectSummariesWithinLimit` 断言，多页采样最大 60 字，见 `docs/design-briefs/DR-032.md §10`）；`cluster.spec.ts` 复用同一组件但未单独断长度上限（如实记录） | ✅ 达标（60 字约束由唯一渲染组件 + 档案页/后端断言 + E2E 断言保障） |
| 4 | 无结果搜索返回兜底推荐（GWT-4） | 后端 `test_public_search.py` fallback 用例：`asdfgh` → `intent=verify_hypothesis (fallback)`、最接近 3 个簇、关注按钮与纠错入口、无“无法理解”/空白；E2E `search.spec.ts` GWT-4/GWT-5 通过 | ✅ 达标 |
| 5 | 移动端 375px 宽度下首屏不破版 | Playwright `mobile-375` 6 项版式用例全过（首页、搜索三类意图、搜索首屏、档案页/需求卡页），文档 `scrollWidth == innerWidth`；E2E `layout.spec.ts` 同时校验站点无“今天/今日”文案 | ✅ 达标 |

## 3. M3 验收编号 GWT 逐项核对

| 功能点 | GWT | 核对结论与证据 |
| --- | --- | --- |
| DR-031 | GWT-1 | 首页首屏出现 ≥1 张需求卡与“数据截止 YYYY-MM-DD”，无“今天/今日”：`home.spec.ts` GWT-1 通过；后端 `public_clusters` 测试覆盖 `data_cutoff=max(evidence.review_date)` |
| DR-031 | GWT-2 | 只有草稿簇时显示空态文案 + 搜索框、不显示草稿不报错：后端 `test_public_clusters.py` 的 `test_draft_only_database_returns_empty_200` 等空库/草稿过滤用例 + 前端 `HomePageView` 空态/降级分支（未单独写空态 E2E，如实记录；布局 E2E 覆盖首页降级/正常渲染无裸报错） |
| DR-031 | GWT-3 | 200 VU 并发 5 分钟 P95 ≤1.5s、错误率 ≤0.5%：最终复测首页 P95 89 ms、错误率 0%（`benchmarks/k6-m3.md §7.1`） |
| DR-031 | GWT-4 | 排序 `gap_score desc → evidence_count desc → updated_at desc`、只读 `published`、不返回正文、不调模型：`test_public_clusters.py` 排序/只读/字段白名单用例 |
| DR-032 | GWT-1 | 档案页八块按固定顺序渲染：`profile.spec.ts` GWT-1/GWT-2/GWT-5 通过（`profile-header`、主题堆叠条、原声、替代品、缺口、对照、覆盖声明） |
| DR-032 | GWT-2 | 覆盖区间声明与“样本区间不足”标注：`profile.spec.ts`（覆盖声明/样本不足）+ `test_public_profile.py` / `test_public_profile_units.py` 覆盖 18 天边界与快照不足双原因 |
| DR-032 | GWT-3 | 点击原声新窗口打开 App Store 来源页，URL 来自 `evidence.source_url`：`profile.spec.ts` GWT-3 通过 |
| DR-032 | GWT-4 | 点击主题堆叠条下钻主题证据并可按星级过滤：`profile.spec.ts` GWT-4 通过；后端证据分页/过滤/`unclassified` 用例 |
| DR-032 | GWT-5 | 页面任何位置评论文本 ≤60 字：`EvidenceSummary` 唯一截断组件 + 后端 `summary_60` 断言 + E2E 页面文本检查通过 |
| DR-033 | GWT-1 | 需求卡顶部四块（定义、缺口分、趋势箭头、信号 A/B/C）首屏可见：`cluster.spec.ts` GWT-1~3 通过；后端快照头部/兜底字段测试 |
| DR-033 | GWT-2 | 证据链按产品分组、按星级过滤、显示日期与星级：`cluster.spec.ts` GWT-1~3 + 后端 `public_cluster_detail` 分组/计数/分页测试 |
| DR-033 | GWT-3 | `counter_evidence` 为空时显示“暂无反证记录”且不隐藏区块：`cluster.spec.ts` + 后端 `test_public_cluster_detail.py` |
| DR-033 | GWT-4 | 访问草稿/不存在/非法 ID 返回 404、不泄露草稿内容：`cluster.spec.ts` GWT-4 通过；后端 404 统一错误体与非草稿过滤断言 |
| DR-034 | GWT-1 | 搜“喵喵记账”命中产品意图并跳转档案页，`?from=search` 顶部显示最近 7 天新增主题变化（覆盖不足/停滞按修订文案）：`search.spec.ts` GWT-1 通过；后端 `recent_theme_changes_7d` + 覆盖区间单测/真库测试 |
| DR-034 | GWT-2 | 搜“记账 广告”命中验证假设：首屏一句话结论 + 3 条最硬证据 + 竞品格局一句话：`search.spec.ts` GWT-2 通过；后端分支/证据排序/数字来源测试 |
| DR-034 | GWT-3 | 搜“记账”命中宽泛探索：品类概览 Top 3 簇 + 赛道判断：`search.spec.ts` GWT-3 通过；后端 explore 聚合测试 |
| DR-034 | GWT-4 | 搜“asdfgh”返回最接近 3 个簇 + 关注按钮，不返回“无法理解”或空白页：`search.spec.ts` GWT-4/GWT-5 通过；后端 fallback 用例 |
| DR-034 | GWT-5 | 三类得分均低于阈值时默认走验证假设并提供纠错入口，纠正写候选池：`search.spec.ts` GWT-4/GWT-5、`correction-proxy.spec.ts` 7 项（同源/类型/体长/编码/转发）、后端纠错幂等/限流/校验用例 |
| DR-034 | GWT-6 | 结论数字全部来自 SQL/已发布快照；构造缺数据时整句降级为“证据不足，请扩大搜索范围”：后端模板渲染/缺字段 fallback 单测与真库测试（`test_public_search.py`、`test_search_units.py`）；文案只来自 `prompts/conclusion.md` |
| DR-034 | GWT-7 | 静态断言 app 代码无意图种子词条/结论模板长片段；纠错代理入站校验：`test_search_units.py` 两条静态扫描、`.gitleaks.toml` 密钥扫描、`correction-proxy.spec.ts` 7 项通过 |

## 4. 收口独立复审问题闭环（D17-P1~P5）

| 编号 | 问题 | 修复 / 复审 | 结果 |
| --- | --- | --- | --- |
| P1 | 纠错防刷可被伪造转发头绕过、无地址请求挤在一个桶 | Hotfix A（PR #47）：两级计数闸、可信跳数、`INCR`+`EXPIRE NX`、输入与代理入站校验 | 3 轮独立审查通过；`test_correction_guard_units.py` 28 项 + `test_public_search.py` 36 项；E2E 纠错代理 7 项 |
| P2 | 档案横幅不看产品评论覆盖区间，数据断了仍写“暂无新增” | Hotfix A（PR #47）：`coverage_stale` / `coverage_short` 判定与模板分段；前端“样本区间不足”标记；措辞按负责人定稿（TD-071 关闭） | 通过；单测/真库/E2E 断言覆盖 |
| P3 | 替代品流向与横向对照把停用/样本不足产品当候选 | Hotfix B（PR #48）：候选仅保留在架且样本充足；对照表逐行标注不可比原因并三层排序 | 独立审查 0B/0M/9m（全修）；新增 6 项真库测试 + E2E 逐行断言 |
| P4 | 指标任务每天改写已发布簇数字、与需求卡快照不一致 | Hotfix B（PR #48）：指标任务只重算草稿簇、只为草稿簇写快照；`recheck_metrics.sql` 只算草稿；已发布簇冻结至重新发布（TD-073） | 通过；哨兵列与分档只统计草稿簇断言 |
| P5 | 200 并发压测四场景不达标（连接池/占连接/单进程/逐请求 SSR） | Hotfix C（PR #49）：8 进程 + 连接池可配校验 + 参考表 30s 单飞 + 向量前/返回前释放连接 + 日志后台批量+定时落库 + 页面/元数据/结果缓存 + 降级 5s | 两轮独立审查（第 1 轮 5M/4m 全修；第 2 轮 0B/0M/8m 全处置）；最终复测五场景全达标、0 错误 |

## 5. 里程碑级验证（8.5.3，按「如涉及」）

| 验证项 | 是否涉及 | 结果 |
| --- | --- | --- |
| 后端全量测试 | 涉及 | `uv run pytest -q` **391 passed**；ruff check / ruff format --check / mypy app 全绿（2026-12-30 收口前复跑；含补充复审新增的 1 项 compose 测试与更新后的搜索兜底用例） |
| 关键包分支覆盖率门槛 | 涉及 | 本地全量 `uv run pytest -q --cov --cov-report=term-missing` **391 passed** 后 `coverage report --include="app/pipeline/*,app/services/*,app/repositories/*,app/routers/*,app/search_intent.py"` = **93%**（门槛 85% 只升不降；全量 app 覆盖率 90%）；本 PR 按 TD-072 在 `backend/pyproject.toml` 增加 `concurrency = ["greenlet", "thread"]` 修正异步代码漏记（旧口径 89%）；**本 PR（#51）CI 后端门禁已通过（run 52716764023，覆盖率门槛 85% 通过）**；PR #49 / main `713a7ad` 的 CI 运行时该配置尚未加入 |
| 前端全量 | 涉及 | `npm run lint`、`npm run typecheck`、`npm run test:cache`（10 项）、`npm run build` 全绿（最终镜像） |
| 全栈 E2E / 欠账复跑 | 涉及 | Playwright 全量 **32 passed**（最终镜像，2026-12-30；含新增“长句无主题兜底”用例）；覆盖桌面 + 移动 375px、双入口、纠错代理 7 项；详见 §2/§3 |
| 性能压测 | 涉及 | 200 VU × 5 分钟五场景全部达标（首页 89ms / 档案 196ms / 需求卡 193ms / 搜索页 433ms / 搜索接口 73ms，错误率 0%）；200 VU × 30s 带响应体内容断言无降级页；逐阶段后端/前端错误日志 0 命中（`benchmarks/k6-m3.md §7`、`benchmarks/k6-m3-final-checks.txt`、`benchmarks/k6-m3-rerun.tsv`）。说明：按 design §12，首屏以 k6 HTTP 响应时间为验收代理指标，未单独采集浏览器 LCP（层 3 staging 补采样） |
| AI 评估批次 | 不涉及 | M3 四个功能点在线链路不调用模型（结论由 SQL + 模板渲染），本里程碑未新增 LLM 调用点；M2 评估结果（格式 100% / 语义 90.48%）继续有效；二期/后续涉及模型时按 A4 重跑 |
| 迁移 head 无漂移 | 涉及 | `docker compose exec -T api alembic current` = `0003 (head)`；`alembic check` → `No new upgrade operations detected.`；M3 无新增迁移（0003 为 DR-034 意图词表） |
| 备份 / 回滚检查 | 不涉及 | M3 无数据库迁移、无数据结构变更；回滚为代码 `revert`；生产备份/恢复演练属层 3 发布门禁 |
| 安全扫描 | 涉及 | PR #46 / #47 / #48 / #49 的 CI 密钥扫描、变更范围识别、前端门禁、后端门禁全绿；`.gitleaks.toml` 精确白名单（测试夹具幂等键）负向对照通过；无 `.env` 入库 |
| 服务健康与真数据 | 涉及 | `docker compose ps` 7 个容器 healthy；dev 库 50 款产品、10500 条证据、4711 簇（draft 4670 / published 30 / archived 11）、`snapshot` 4762 行、`intent_term` 89 行；`data_cutoff=2026-12-22`；E2E 在真实容器/真库上运行 |
| 文档一致性 | 涉及 | `spec.md`（D14/D15/D16 修订、D17 闭环）、`design.md`（§4.6~4.8、§10、§12、ADR-15）、`tech-debt.md`（77 条）、`review-log.md`（M3 复审 + 三个 Hotfix 审查）、`handoff.md`、`README.md`、三份设计简报附记与 `benchmarks/k6-m3.md` 已同步；本记录为验收证据 |

## 6. 30 条 Minor 的处置口径与过程欠账（TD-077）

- **事实**：2026-12-27 的 M3 收口独立复审对四个 PR 给出 30 条 Minor（#35 10 条 / #38 10 条 / #41 8 条 / #44 12 条）。`review-log.md` 当时只保存了各 PR 数量与归类概述，**逐条明细没有落盘**，因此无法逐条对应“修复 commit / 登记 TD / 不修理由”。
- **已闭环部分**：复审归并出的 5 个问题（D17-P1~P5，覆盖 1 个 Blocker、4 个 Major 及其连带边界与文档问题）已由 Hotfix A/B/C 全部修复；每个 Hotfix 均有独立子 Agent 增量复审（A 3 轮 16+10+5=31 条次、B 1 轮 9 条次、C 2 轮 9+8=17 条次，共 57 条次发现；明细见 `docs/review-log.md`）。
- **补救措施**：2026-12-30 收口前对当前 M3 代码再做一次独立复审（结果见 §6.1）；原始 30 条明细缺口本身登记为 **TD-077**。
- **负责人决定（2026-12-30）**：**接受**“以 Hotfix A/B/C 的修复与复审 + 收口前补充独立复审 + 现有 TD 台账”作为 30 条 Minor 的处置口径（不再重做当前 M3 全量复审）；原始 30 条明细不再追溯，**TD-077 关闭**；M4 起独立审查必须把逐条明细写入 `review-log.md`（违反按 Major 处理）。

### 6.1 收口前补充独立复审（2026-12-30）

- **审查方式**：独立子 Agent 对当前 M3 代码（main `713a7ad` + 本分支改动）做收口前补充复审，核对 DR-031~034 GWT 证据、红线（草稿过滤/不返回 body/60 字/无今天今日/外链/375px）、Hotfix A/B/C 当前实现与文档一致性；明细见 `docs/review-log.md`“M3 收口前补充独立复审”。
- **结论**：代码主体达标，无红线级 Blocker；提出 **2 个代码/部署 Major（F1、F2）+ 1 个 CI 证据项（F3）+ 1 个负责人决策项（F4 TD-077）+ 文档/口径 Major（F5）与 Minor（F6–F8）**。
- **本分支已处理**：
  - **F1（Major，已修）**：所有“验证假设无证据兜底”（含高分命中评价词但窗口无聚合的“客服”、长句无主题等）统一返回关注按钮（`watch_cta_enabled=true`）、纠错入口（`correction_enabled=true`）与产品选项，不再只限低分兜底；后端测试更新并新增 E2E“客服”用例（E2E 31 → **32 passed**）。
  - **F2（Major，已修）**：`docker-compose.yml` 中 api / worker 对 embeddings 的依赖由 `service_healthy` 改为 `service_started`，嵌入服务启动失败不再拖垮整站（api/worker 照常启动，搜索跳过向量召回、入库走待嵌入队列）；`test_compose.py` 同步断言。
  - **F3（已处理并复核）**：覆盖率并发配置（`backend/pyproject.toml`）随本分支提交；本 PR（#51）CI 后端门禁已通过（run 52716764023），收口记录不再把 93% 归因于旧 CI（PR #49/main 运行时为 89%）。
  - **F4（负责人决策，已确认）**：TD-077 原始 30 条 Minor 明细缺失的处置口径已由负责人 2026-12-30 确认接受替代口径，TD-077 关闭（见 §6 前文）。
  - **F5（文档，已修）**：移除全部占位符、更正 57 条次计数、修正 60 字与首页空态证据表述、补 `review-log.md` 本轮审查条目、统一 design 旧句/分段数/`previous_count = 0` 口径与 README 文档入口。
  - **F6–F8（Minor）**：design §12 增“k6 HTTP 响应时间作首屏验收代理、未单采浏览器 LCP（层 3 补）”说明并在本记录 §8 列为差距；服务层 60 字二次截断/E2E 清理脚本/home 缓存空串解析等非阻断项记录为后续改进（不改 M3 收口结论）。

## 7. 技术债台账评审（77 条，TD-001~TD-077）

状态统计：**已完成 16 条 / 已采纳 34 条 / 已延后 26 条 / 已拒绝 1 条**；每条均有明确去向与复查时点，无“只记录不处置”条目。完整表格见 `docs/tech-debt.md`；M3 收口重点复核项如下：

| 编号 | 本轮处置 | 说明 / 去向 | 复查时点 |
| --- | --- | --- | --- |
| TD-003 | 已完成 | M1 实测覆盖区间 50/50 一致；DR-023 打 `sample_sufficient` 标记，DR-032 前台消费（样本不足徽标/不参与排序，TD-042 已完成） | — |
| TD-005 | 已完成（本轮更新） | k6 已在 M3 收口前安装并完成五场景压测（`benchmarks/k6-m3.md`），不再阻塞 | — |
| TD-010 | 已完成（本轮补复核） | DR-034 已落 SQL + `pg_trgm` 必走、可降级向量；最终压测搜索接口 P95 73ms、0 错误；按 A9 暂不装 `zhparser`，召回质量并入 TD-062 去二期 | 二期启动 |
| TD-017 | 已延后（本轮补复核） | 原声外链到应用评论页已由 E2E `profile.spec.ts` GWT-3 验证可点回来源；单条直达无稳定接口，留二期 | 二期启动 |
| TD-025 | 已延后（本轮补复核） | CPU 嵌入吞吐不阻塞 M3 在线链路；维持 1–2 小时夜跑窗口，GPU/参数调优留二期/层 3 | 层 3 发布前 |
| TD-042 | 已完成 | DR-032 已消费 `sample_sufficient` 与覆盖天数：徽标/原因/横向对照排在充足产品之后且不参与排名 | — |
| TD-062 | 已采纳（接口性能项随 M3 收口关闭） | 最终压测搜索接口 P95 73ms、无 500；查询嵌入缓存、跳过率统计与召回质量评估留二期 | 二期启动 |
| TD-072 | 已完成（本轮更新） | `backend/pyproject.toml` 覆盖率配置增加 `concurrency = ["greenlet", "thread"]`；同一子集漏记行 165→163、分支 26→25，全量 391 passed 后本地关键包分支覆盖率由 89% → **93%**（全量 app 88% → 90%）；该配置由本分支 PR CI 复核；CI 门槛维持 85% | — |
| TD-077 | 已完成（本轮新增并关闭） | 原始 30 条 Minor 明细未落盘的过程欠账；负责人 2026-12-30 确认接受替代处置口径（Hotfix A/B/C 57 条次复审 + 收口前补充独立复审 + 台账）；M4 起独立审查逐条明细写入 review-log 为强制约定（§6） | 已关闭 |

其余未关闭条目均已明确去向（M4：DR-041/DR-043/DR-044/DR-045/DR-046/DR-047 或 DR-043 发布失效钩子；层 3：HTTPS/分支保护/告警/可观测/gzip/SEO；二期：召回重排、GPU 嵌入、语义过滤、功能库等），不存在无去向的悬空项；按 AGENTS 8.5.2 均属“已采纳/已延后/已拒绝”，可进入下一里程碑跟踪。

## 8. 已知差距（不阻塞 M3 收口，如实登记）

1. **未上线**：层 3 未启动；无域名/HTTPS（B1/B2/TD-001/TD-009），生产部署与备份恢复演练未做。
2. **缓存发布后最长约 10 分钟陈旧**：首页/档案页/需求卡两层缓存叠加（TD-050），DR-043 做发布失效钩子；搜索页结果缓存最长 30s。
3. **搜索日志异常退出可能丢约 1–2 秒条目**（TD-074）；参考表 30s 每进程缓存（TD-075）与重建锁无超时（TD-076），去向 M4/层 3。
4. **向量补充召回未缓存/跳过率未统计/召回质量未评估**（TD-062）；按 A9 暂不装 `zhparser`（TD-010）。
5. **SEO 未做 / gzip 关闭 / 端口无 HTTPS**：TD-055 / TD-051 / TD-001，层 3 前处理。
6. **原始 30 条 Minor 明细缺失**（TD-077）：负责人 2026-12-30 已确认接受以 Hotfix A/B/C 复审 + 收口前补充独立复审 + 台账作为替代处置口径并关闭 TD-077；从 M4 起独立审查逐条明细必须落盘 `review-log.md`。
7. **本机环境测得的性能数据**：Docker Desktop（WSL2）慢盘环境，不代表生产服务器容量上限；层 3 在 staging/生产复测。首屏以 k6 HTTP 响应时间作代理，未单独采集浏览器 LCP（层 3 补）。
8. **服务层 60 字二次截断 / E2E 草稿与空态覆盖 / 测试数据清理脚本**：补充复审 Minor（F7）：公开接口返回的 `summary_60` 未在服务层再次截断（依赖入库清洗 ≤60 字，前端 EvidenceSummary 兜底）；首页空态与需求卡 60 字无单独 E2E/后端长度断言（已有接口测试与档案页断言）；E2E 写出的 `feedback`/`search_log` 仍靠手工 SQL 清理（handoff 已留命令）。均在后续 M4/层 3 维护项中处理，不阻断 M3。

## 9. 结论

**M3 收口条件 5 项全部达标**：三个页面 + 搜索全链路 E2E 32 项通过、200 VU 五场景压测全部达标（首页 P95 89ms、错误率 0%）、60 字断言全绿、无结果兜底推荐可用、375px 不破版；DR-031~034 共 20 条 GWT 全部核对；收口复审 5 个归并问题全部闭环；技术债 77 条全部有处置；文档一致。**负责人已于 2026-12-30 确认 M3 收口，并确认 TD-077 替代处置口径（TD-077 关闭）；下一步进入 M4，先做 DR-041 鉴权（设计简报先行并等负责人确认 K 项）；一期仍未上线，层 3 发布前需关闭 B1/B2 并补安全/备份演练。**
