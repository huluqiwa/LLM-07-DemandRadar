# spec.md — 需求雷达 Demand Radar 功能规格

> 阶段二产物。`AGENTS.md` 为最高优先级约束，`design.md` 为实现细节，`milestone.md` 为开发顺序。
> 本文只回答一件事：**每个功能点怎么判定"做完了"**。验收标准一律用 Given/When/Then，可被自动化测试直接翻译。

---

## 1. 项目边界

🔴 一期做：首页榜单、竞品档案页、需求卡页、三分支搜索、每日采集流水线、登录与收藏、运营后台（簇审核发布 / 主题词表 / 任务监控 / 更新日志）。

🔴 一期不做（仅架构预留，不得出现在任何里程碑）：今日情报流、监控订阅与周报推送、导出与团队协作、内容创作者与商家视角、查场景与查功能的独立结果页、多渠道采集（小红书/抖音/知乎）、在线 LLM 解释。

---

## 2. 功能点清单

编号规则 `DR-0M0N`：M 为里程碑号，N 为该里程碑内序号。每个功能点对应一个分支 `feature/DR-0M0N-<slug>` 与一个 PR。

### M0 工程骨架

#### DR-001 仓库脚手架与配置校验

**目标**：建立可运行的最小骨架，让后续每个功能点都有地方落、有门禁可跑。

**范围**：`git init`、目录结构对齐 AGENTS.md §7、`.gitignore`（附录 B + 项目增补）、`.env.example` 键名清单、`docker-compose.yml`（六服务，含 embeddings，端口与内存限额见 design.md §2）、FastAPI 健康检查、Next.js 骨架、ruff/mypy/eslint/tsc 配置、CI 工作流（lint + test）、启动时配置校验。

**验收标准**

- GWT-1：`When` 执行 `docker compose up -d`，`Then` 六个服务全部进入 healthy，且 `curl :8000/healthz` 返回 `{"status":"ok","db":"ok","redis":"ok","embedding":"ok"}`。
- GWT-2：`When` 删除 `.env` 中的 `LLM_MODEL_FAST` 后启动 api，`Then` 进程以非零码退出，stderr 明确打印缺失键名，且不监听端口。
- GWT-3：`When` 提交包含 `.env` 或任何 `sk-` 前缀值的改动，`Then` pre-commit 或 CI 检查失败并指出文件与行号。
- GWT-4：`When` 执行 `curl :8083/health`，`Then` 返回 200，且 `POST :8083/embed {"inputs":["测试"]}` 返回 1×1024 维向量。
- GWT-5：`When` 在 main 上尝试 `git push`，`Then` 被分支保护拒绝（若平台不支持，登记 TD 并改为文档纪律）。

**依赖**：无。**风险标记**：无（低风险，可直接开发）。

---

### M1 数据底座

#### DR-011 数据表与迁移

**目标**：落地 design.md §3 全部表结构与索引，含 pgvector 与 pg_trgm 扩展。

**验收标准**

- GWT-1：`When` 在空库执行 `alembic upgrade head`，`Then` 一次成功，`alembic check` 无漂移。
- GWT-2：`When` 连续两次写入 `dedup_hash` 相同的 evidence，`Then` 第二次被唯一约束拒绝，且服务层返回"已存在"而非抛 500。
- GWT-3：`When` 执行 `alembic downgrade base`，`Then` 所有表被清除且不残留扩展之外的对象。
- GWT-4：`Then` `evidence` 上存在 `idx_evidence_emb`（hnsw）与 `idx_evidence_body_trgm`（gin），通过 `pg_indexes` 查询断言。

**依赖**：DR-001。**风险**：迁移回滚路径必须验证（发布门禁也要用）。

#### DR-012 App Store 采集器（含断点续跑）

**目标**：从 iTunes Search API 发现产品、从评论 RSS 拉取评论，落 `raw_review`，记录覆盖区间与游标。

**范围**：采集目录以数据库 `product` / `category` 表为**唯一运行时真相**，首次由 `config/products.seed.yaml`（47 款 / 13 品类，2026-12-15 定稿）初始化，此后运行期不再读取该文件；提供 CLI（`products add|disable|enable|list`），增删与停用产品**不需要改代码、不需要发版**；采集器只采 `collect_enabled=true` 的产品，不自行扩列表；每产品拉 `page=1..5`、`sortby=mostrecent`；超时 10s、重试 3 次、指数退避；UA 伪装；`task_state` 记录 `last_success_at` 与 `coverage_start/end`。

**验收标准**

- GWT-1：`When` 对一款产品首次采集，`Then` `raw_review` 写入其 RSS 返回的全部条目，且 `product.coverage_start/end` 等于实际首末评论日期（不是"30 天前"）。
- GWT-2：`When` 同一天重复采集，`Then` 新增条数为 0（按 `(product_id, source_ref)` 去重），不产生重复行。
- GWT-3：`When` 第 3 页请求连续失败 3 次，`Then` 该产品标记为"部分成功"，已拿到的前 2 页照常入库，`task_run` 记录失败页码，且不影响其他产品。
- GWT-4：`When` iTunes 接口返回非 200 或超时，`Then` 任务不中断，该产品沿用上次数据，`task_run.status='degraded'`。
- GWT-5：`When` 中断后重跑，`Then` 从 `task_state.cursor` 继续，不重复请求已成功页。

**依赖**：DR-011。**风险**：外部接口不稳定 → 必须有 mock 层与降级路径。

#### DR-013 清洗去重与证据入库（含嵌入）

**目标**：把 `raw_review` 变成可引用的 `evidence`，并完成向量化。

**范围**：日期归一（原始美西时间 → UTC+8 的 `review_date`）；`body` 截断至 1000 字；`summary_60` 生成（一期规则截断 + 去表情，不调模型）；`dedup_hash` 计算；批 ≤8 调 bge-m3；失败入待处理队列。

**验收标准**

- GWT-1：`Given` 一条 `published` 为 `2026-12-11T22:30:00-07:00` 的评论，`When` 入库，`Then` `review_date='2026-12-12'`（UTC+8），`published_raw` 保留原串。
- GWT-2：`When` 同一评论被两个不同页面返回，`Then` 只入库一条，`evidence` 计数为 1。
- GWT-3：`When` 嵌入服务不可用，`Then` 证据照常入库且 `embedding IS NULL`，任务标记"待嵌入 N 条"，不写零向量、不阻塞后续步骤。
- GWT-4：`When` 嵌入恢复后重跑 `embed_pending`，`Then` 只补齐空向量行，已有向量不重复计算。
- GWT-5：`Then` 任一条 `evidence.body` 长度超过展示上限时，前台只能读到 `summary_60`（≤60 字），原文不外泄。

**依赖**：DR-011、DR-012、DR-001（embeddings 服务）。**风险**：中（嵌入失败路径易被写成阻塞）。

---

### M2 语义与指标

#### DR-021 主题归类

**目标**：给每条证据打主题标签，规则优先，未命中进候选池。

**范围**：`theme` 表 + 关键词/正则/优先级 + 父级关系；匹配逻辑读数据库配置，不硬编码；未命中写入 `theme_candidate` 供运营补词。

**验收标准**

- GWT-1：`Given` 主题「开屏广告与会员墙」关键词含 `开屏|广告|弹窗|会员墙`，`When` 证据正文含"每次打开都要看 5 秒广告"，`Then` 归类到该主题。
- GWT-2：`When` 一条证据同时命中两个主题，`Then` 按 `priority` 取高者，且记录落选主题供审计。
- GWT-3：`When` 修改主题关键词并保存，`Then` 无需重启，下一次归类即生效。
- GWT-4：`When` 一条证据不命中任何主题，`Then` `theme_id` 为空并进入候选池，不默认归到"其他"以外的桶。
- GWT-5：`Then` 代码中不含任何主题关键词字面量（静态检查断言）。

**依赖**：DR-013。**风险**：规则覆盖率低会导致簇稀疏，需在 M2 收口时看命中率。

#### DR-022 需求簇生成与审核规则

**目标**：把同主题同品类的证据聚成簇，产出草稿态簇与一句话定义候选。

**范围**：余弦相似度 ≥0.85 **且** 同品类 **且** 同主题才允许合并（A7）；新建簇进 `draft`；一句话定义由模型生成候选、运营采纳；提供合并/拆分接口。

**验收标准**

- GWT-1：`Given` 两条证据相似度 0.9 但分属不同品类，`When` 归簇，`Then` 不合并，各自成簇或归入本品类已有簇。
- GWT-2：`Given` 两条证据相似度 0.9、同品类同主题，`When` 归簇，`Then` 合并到同一簇，`cluster_evidence` 两条记录。
- GWT-3：`When` 新建簇完成，`Then` `status='draft'`，且前台任何接口都查不到它（含搜索、榜单、档案页）。
- GWT-4：`When` 运营执行合并，`Then` 两条簇的证据合并、被合并簇 `status='archived'`，且原簇版本号递增。
- GWT-5：`When` 模型生成的一句话定义引用了不存在的证据 ID，`Then` 该候选被丢弃并重试 1 次，仍失败则留空待人工填写。

**依赖**：DR-021。**风险**：高（误合并不可逆），首月新建簇 100% 人工审核。

#### DR-023 指标计算与每日快照

**目标**：按 design.md §4 计算缺口分、信号强度、趋势、首页排序，并写 `snapshot`。

**验收标准**

- GWT-1：`Given` 产品 p 近 30 日差评 100 条、其中主题 t 占 20 条、最后一条距今 0 天，`When` 计算，`Then` `theme_share=0.2`、`volume=min(1, log10(21)/3)≈0.441`、`freshness=1`、`gap_score≈8.81`（允许 0.01 误差）。
- GWT-2：`Given` 某产品近 30 日证据 12 条，`When` 计算，`Then` 标记"样本区间不足"，该产品不参与首页排序。
- GWT-3：`Given` 某簇证据 10 条、涉及 3 款产品，`Then` `signal_level='A'`；证据 8 条、2 款产品 → `'B'`；证据 4 条 → `'C'`。
- GWT-4：`When` 同日重跑指标任务，`Then` `snapshot` 按 `(scope, scope_id, date)` upsert，不产生重复行。
- GWT-5：`Then` 所有指标值可由纯 SQL 复算，模型调用记录中不包含任何指标计算（断言无相关 prompt 调用）。

**依赖**：DR-011、DR-013。**风险**：中（口径一旦错，全站数字错）。

---

### M3 前台

#### DR-031 榜单首页

**目标**：站点落地页，Top 20 已发布簇 + 搜索框 + 数据截止日。

**验收标准**

- GWT-1：`When` 访问 `/`，`Then` 首屏出现 ≥1 张需求卡与"数据截止 YYYY-MM-DD"，无"今天/今日"字样。
- GWT-2：`When` 库中只有草稿簇，`Then` 首页显示空态文案并给出搜索框，不显示草稿、不报错。
- GWT-3：`When` 200 VU 并发访问首页 5 分钟，`Then` P95 ≤ 1.5s，错误率 ≤ 0.5%。
- GWT-4：`Then` 排序与 design.md §4.5 一致（gap_score desc → evidence_count desc → updated_at desc）。

**依赖**：DR-023。**风险**：低。

#### DR-032 竞品档案页

**目标**：按产品聚合的档案页，八块固定顺序。

**验收标准**

- GWT-1：`When` 访问 `/product/{id}`，`Then` 依次渲染头信息、一句话状态、主题堆叠条、原声 3 条、替代品流向、功能缺口、横向对照、覆盖区间声明。
- GWT-2：`Given` 某产品评论覆盖 18 天，`When` 打开档案页，`Then` 显示"评论覆盖 2026-11-25 至 2026-12-12"，且"近 30 日"相关数字旁标注"样本区间不足"。
- GWT-3：`When` 点击任一原声，`Then` 新窗口打开 App Store 原始评论页，URL 来自 `evidence.source_url`。
- GWT-4：`When` 点击主题堆叠条的某段，`Then` 下钻到该主题的证据列表，可按星级过滤。
- GWT-5：`Then` 页面任何位置的评论文本长度 ≤60 字（自动化断言渲染文本长度）。

**依赖**：DR-023、DR-013。**风险**：低。

#### DR-033 需求卡页

**目标**：单个需求簇的完整视图。

**验收标准**

- GWT-1：`When` 访问 `/cluster/{id}`，`Then` 顶部四块（定义、缺口分、趋势箭头、信号强度 A/B/C）在首屏可见。
- GWT-2：`Then` 证据链支持按产品分组与按星级过滤，且每组至少显示日期与星级。
- GWT-3：`Given` 簇的 `counter_evidence` 为空，`When` 渲染，`Then` 该区块显示"暂无反证记录"，不隐藏区块。
- GWT-4：`When` 访问 `status='draft'` 的簇 ID，`Then` 返回 404，不泄露草稿内容。

**依赖**：DR-023。**风险**：低。

#### DR-034 搜索三分支

**目标**：一个搜索框分流三类意图，首屏给结论。

**范围**：意图识别走"词表 + 打分"（产品名库/别名、品类词表、评价性词表、长度规则），词表存库可后台改；三路召回并集；结论模板渲染。

**验收标准**

- GWT-1：`When` 搜索"喵喵记账"，`Then` `intent='product'` 并跳转竞品档案页，顶部提示"该产品最近 7 天新增主题变化"（该产品评论数据止于最近窗口之前时，提示改为说明数据止于哪天，见 D16 K4 修订）。
- GWT-2：`When` 搜索"记账 广告"，`Then` `intent='verify_hypothesis'`，首屏出现一句话结论 + 3 条最硬证据 + 竞品格局一句话。
- GWT-3：`When` 搜索"记账"，`Then` `intent='explore'`，返回品类概览（Top 3 簇 + 赛道判断）。
- GWT-4：`When` 搜索"asdfgh"，`Then` 返回最接近的 3 个簇 + "我要关注这类问题"按钮，**不得**返回"无法理解"或空白页。
- GWT-5：`Given` 某查询三类意图得分均低于阈值，`Then` 默认走 `verify_hypothesis`，并提供"这其实是某产品"的纠正入口，纠正写入候选池。
- GWT-6：`Then` 结论句中每个数字都能在 SQL 结果中找到对应字段；构造缺失场景时整句降级为"证据不足，请扩大搜索范围"。
- GWT-7：`Then` 代码中不含意图关键词字面量（静态检查断言），且 `prompts/conclusion.md` 外无结论文案硬编码。

**依赖**：DR-023、DR-013。**风险**：中（意图误判会直接毁体验）。

---

### M4 用户与运营

#### DR-041 鉴权与登录

**目标**：账号体系、JWT 双令牌、角色校验。

**风险标记**：🔴 高风险，编码前必须确认设计简报。

**验收标准**

- GWT-1：`When` 用错误密码连续登录 5 次，`Then` 第 6 次即使密码正确也返回 429/锁定提示，锁定 15 分钟，`app_user.locked_until` 有值。
- GWT-2：`When` 调用 `/api/auth/refresh`，`Then` 旧 refresh token 立即失效（轮换），旧 token 再用返回 401。
- GWT-3：`Given` 普通用户 token，`When` 调用 `/api/admin/clusters/1/publish`，`Then` 返回 403，且审计日志有记录。
- GWT-4：`Then` 数据库 `app_user.password_hash` 为 bcrypt（cost≥12），全库无明文密码；访问日志不含 token 明文。
- GWT-5：`When` 用户登出，`Then` `user_session` 对应行被撤销，refresh 立即失效。

**依赖**：DR-001。**风险**：高。

**实现结果（2026-12-30，K1–K8 已按推荐确认；PR #54 已合并 main `abec1f5`，main CI run 52769454585 success）**：
- 接口：`POST /api/auth/register`、`POST /api/auth/login`、`POST /api/auth/refresh`、`POST /api/auth/logout`、`GET /api/auth/me`；`/api/admin/*` 由中间件统一拦截（游客 401；非管理员/停用 403 + `logs/audit.jsonl` 审计 `admin_access_denied`），角色与启用状态每请求查库，不采信令牌里的角色声明。
- 令牌与 Cookie：access 为 HS256 JWT（`JWT_SECRET`，2h，`dr_access` Path=/）；refresh 为不透明随机串（DB 只存 SHA-256，`dr_refresh` Path=/api/auth 7d）；HttpOnly、SameSite=Lax、Secure=COOKIE_SECURE；刷新每次轮换（旧行立即 `revoked_at`），旧令牌重放 401，并发只成功一次。
- 锁定与密码：连续 5 次错误置 `locked_until=now+15min`（第 5 次仍 401，第 6 次起即使正确也 429 + `Retry-After`），到期自动解锁清零；bcrypt cost 12；密码 8–72 字节；邮箱 trim+lowercase+格式校验；未知邮箱/错误密码同一 401，停用用户凭据正确 403。
- 管理员与审计：新增 CLI `python -m app.cli users ensure-admin`（复用 `resolve_operator_admin` 与 `.env` 初始管理员配置，幂等，不打印密码）；审计写 `logs/audit.jsonl`（JSON Lines 仅追加，字段不含邮箱明文/密码/令牌/Cookie）。
- 前端：认证请求经 Next 同源代理 `/api/auth/[action]`（来源/JSON/体积上限 `AUTH_MAX_BODY_BYTES` 默认 4096/严格 UTF-8）；新增 `/login`、`/register`、最小 `/admin` 壳（未登录跳 `/login?next=/admin`、普通用户 403 文案、管理员显示“后台功能建设中”+ 退出）；公开页面渲染与缓存不改（登录入口与收藏按钮随 DR-042）。
- 验证：后端全量 **418 passed**（新增 `test_auth_units.py` 9 项 + `test_auth.py` 17 项 + `test_config.py` 1 项）、关键包覆盖率 93%；前端 `test:unit` 16 项（新增 `auth-proxy.test.mjs` 6 项）；Playwright E2E **38 passed**（含 `auth.spec.ts` 6 项，新增连续 5 次错误锁定倒计时与代理本地拒绝 trace_id 断言；管理员壳用例用临时测试管理员验证后清理）；ruff/format/mypy 通过；`/api/admin` 越权 403 与审计、已删除用户 401、路径变体拦截、Cookie HttpOnly 与 Secure 开关、登录锁定/刷新轮换均由真库/浏览器测试覆盖。独立审查首轮 0 Blocker / 2 Major / 11 Minor 修复后复审 0 Blocker / 0 Major / 4 Minor 已全部修复：M1 邮箱大小写归一（注册/登录/CLI）、M2 启动加载 `config/auth.yaml` 与 JWT_SECRET/TTL 启动校验、代理空 body refresh/logout、guard 503/no-store/密钥不泄露/JWT 超长 sub 测试与文档补全等。
- 新增 TD-078（自注册无邮箱验证/来源限流）、TD-079（登出后 access 最长 2h 有效）、TD-080（审计 JSONL 无轮转/保留自动化，含同步写入与匿名 401 放大说明）、TD-081（过期/撤销 session 行不清理）、TD-082（无后台踢下线/停用界面，服务层已留 `revoke_user_sessions`）、TD-083（前端自动刷新未接线，DR-042 接入）；独立审查与复审问题已全部修复；PR #54 已合并 main `abec1f5`（squash），feature 分支已删，main 推送 CI run 52769454585 success。

#### DR-042 收藏与反馈

**验收标准**

- GWT-1：`When` 同一用户对同一簇连续提交两次收藏（相同 `Idempotency-Key`），`Then` 只产生一行，两次都返回 200 且内容一致。
- GWT-2：`When` 游客点击收藏，`Then` 返回 401 并引导登录，前端不静默失败。
- GWT-3：`When` 提交反馈，`Then` 写入 `feedback`（状态 pending），48 小时内可在后台列表看到。
- GWT-4：`When` 用户删除账号，`Then` 7 日内 `favorite`/`feedback` 清除，`user_session` 撤销，并生成删除记录（日志一行，含时间与条目数，不含个人标识）。

**依赖**：DR-041、DR-033。**风险**：中（写接口幂等容易被漏）。

**实现结果（2026-12-31，K1–K6 已按推荐确认；PR #57 已合并 main `e3fad1b`，main CI run 52810956392 success）**：
- 收藏：`POST /api/favorites`（登录、必填 `Idempotency-Key`、仅已发布簇、唯一键 `(user_id, cluster_id)` 幂等，新建/重放都 200 且同体）、`DELETE /api/favorites/{cluster_id}`（自然幂等 204）、`GET /api/favorites`（当前用户已发布收藏 `cluster_ids`）；未登录统一 401，草稿/归档簇 404。
- 反馈：`POST /api/feedback`（登录、`target_type ∈ cluster/product/general`、内容 1–500 字、目标可达性校验；幂等键按 `user:{user_id}:{key}` 隔离；新建 201/重放 200/同键不同内容 409）；`GET /api/admin/feedback` 只读 pending 列表（默认 20、最大 100，不含用户标识/邮箱）；`/admin` 页新增“待处理反馈”区块。
- 删除用户：`DELETE /api/auth/account`（当前密码确认；普通用户单事务清除 favorite/feedback/user_session/watch 并删除 app_user，`search_log.user_id` 置空；提交后写 `logs/account_deletions.jsonl` 一行时间+条目数、无个人标识；清双 Cookie；管理员禁止自助删除 403；密码确认失败沿用登录失败计数/锁定 15 分钟并写 `account_delete_failure/account_delete_locked` 审计，成功写 `account_deleted` 审计）；新增 `/account` 页面与密码确认表单。
- 前端：公共页头/页脚/需求卡顶部用无用户态占位 + 客户端 Portal 注入 `AuthNav`/`FavoriteButton`/`FeedbackEntry`，不改变 HTML 缓存；同源代理 `/api/favorites`、`/api/favorites/[clusterId]`、`/api/feedback`、`/api/auth/account`；`authFetch` 401 单飞调用 `/api/auth/refresh` 重试一次（TD-083 客户端侧）；`proxy.ts` + `/api/auth/session-refresh` 让 `/admin`、`/account` SSR 在 access 过期/缺失且 refresh 有效时刷新回写 Cookie（含 `auth_refreshed=1` 防循环标记，TD-083 SSR 侧）；搜索兜底关注按钮登录后写 general 反馈（TD-061）。
- 配置/数据：新增 `config/feedback.yaml`（内容/幂等键/列表上限，`feedback_config.py` 启动校验）；`config/auth.yaml` 增 `account_deletion_log_path`；不新增迁移（仍 `0003 head`）。
- 验证：后端全量 **435 passed**（新增 `test_engagement_units.py` 9 项 + `test_engagement.py` 8 项）、关键包分支覆盖率 **93%**；ruff/format/mypy 通过；前端 lint/typecheck/`test:unit` **21 项**（新增 `auth-client.test.mjs` 5 项）/build 通过；Playwright E2E **44 passed**（新增 `engagement.spec.ts` 6 项：游客收藏引导登录、收藏/取消与 access 过期自动刷新、页脚反馈提交、关注按钮写反馈、`/account` 删除、`/admin` 待处理反馈与 SSR 自动续期）；`docker compose config --quiet` 通过。
- 新增/更新技术债：TD-061、TD-083 → 已完成；新增 TD-084（后台待处理反馈列表只读，无处理动作，去 DR-045/DR-043）；独立审查首轮 0B/2M/6m 修复后复审 0B/0M/5m 已全部修复；PR #57 已合并 main `e3fad1b`（squash），feature 分支已删，main 推送 CI run 52810956392 success。

#### DR-043 后台簇审核与发布

**风险标记**：🔴 高风险（状态机），编码前必须确认设计简报。

**验收标准**

- GWT-1：`Given` 簇内证据 4 条或产品 2 款，`When` 点击发布，`Then` 服务端返回 422 并说明"证据不足 5 条"或"覆盖产品不足 3 款"，簇仍为 draft。
- GWT-2：`Given` 门禁满足，`When` 发布，`Then` `status='published'`、`version+1`、写入 `cluster_version` 快照、记录发布人与时间、前台立即可见。
- GWT-3：`When` 发布后继续编辑草稿字段，`Then` 前台读数不变（仍读已发布快照），直到再次发布。
- GWT-4：`When` 归档已发布簇，`Then` 前台 404，但历史快照与证据保留（不被物理删除）。
- GWT-5：`Then` 状态机只允许 `draft→published→archived` 与 `published→draft`，其他转移返回 409。

**依赖**：DR-022、DR-041。**风险**：高。

**实现结果（2026-12-31，K1–K6 已按推荐确认；PR #60 已合并 main `a4a0a69`，main CI run 52949923706 success）**：
- 双态与状态机：单 `cluster` 行作为工作副本、最新 `cluster_version.snapshot` 作为生产视图；发布/重新发布写 `version+1` 快照（新增 `evidence_ids` 冻结成员）；`published→draft` 下架回草稿、`published→archived` 归档终态、`published→published` 重新发布；非法转移 409 `invalid_transition`；编辑 published 工作字段不写快照不改前台。
- 后台接口：`GET /api/admin/clusters`（状态/搜索/分页/门禁缺口）、`GET /api/admin/clusters/{id}`（工作字段/成员摘要无正文/版本历史/发布人）、`PATCH /api/admin/clusters/{id}`、`POST .../publish|unpublish|archive|merge|split`；全部复用 `/api/admin/*` 中间件并取中间件查库后的管理员 id 写审计 JSONL，行锁防并发；`config/cluster.yaml` 增后台列表/字段上限；无新迁移。
- 前台读快照：首页榜单（`repositories/clusters.py`）、搜索簇结果（`repositories/public_search.py`）、需求卡详情/证据链（`public_cluster_detail.py`）全部改读最新已发布快照；新快照含 `evidence_ids`，旧快照缺键回退实时成员；缺快照的 published 簇不返回。
- 后台页面：`/admin/clusters` 列表（状态 Tab/搜索/门禁缺口）与 `/admin/clusters/[id]` 审核工作台（字段编辑、成员摘要勾选、版本历史、发布/重新发布/下架/归档/合并/拆分）；同源代理 `/api/admin/[...path]`；`/admin` 增加入口。
- 缓存失效：提交后删除 Redis 三类公共缓存 key（榜单/档案/需求卡前缀）并 PUBLISH 频道 `demandradar:cache:invalidate`；前端新增 `redis` 依赖与 `REDIS_URL`/`CACHE_INVALIDATE_CHANNEL` compose 透传，4 个 worker 订阅后清空本进程页面/首页/SSR 缓存；Redis 故障只 warning 退化为 TTL 300s（TD-085）。
- 验证：后端全量 **446 passed**（新增 `test_cluster_admin_units.py` 4 项 + `test_cluster_admin.py` 7 项），关键包分支覆盖率 **92%**；ruff/format/mypy 通过；前端 lint/typecheck/`test:unit` **22 项**（新增 `cache-invalidation.test.mjs` 1 项）/build 通过；Playwright E2E **46 passed**（新增 `admin-clusters.spec.ts` 2 项：门禁不足按钮置灰；发布→编辑前台不变→重新发布立即变化→下架→恢复；真实容器确认 4 worker 订阅失效频道）；`docker compose config --quiet` 通过；`alembic` 仍 `0003 head`。
- 技术债：TD-044/045/047/050/056/073 → 已完成；新增 TD-085（缓存失效依赖 Redis pub/sub 与前端 redis 依赖，层 3 复核）；独立审查 0 Blocker / 0 Major / 7 Minor 已全部修复；PR #60 已合并 main `a4a0a69`（squash），feature 分支已删，main 推送 CI run 52949923706 success。

#### DR-044 主题词表配置与试跑

**验收标准**

- GWT-1：`When` 在后台新增一条主题关键词，`Then` 保存后无需重启，下次归类生效。
- GWT-2：`When` 点击"用最近 1000 条证据试跑"，`Then` 返回命中数变化对比（改前/改后/新增命中/丢失命中），且**不写库**。
- GWT-3：`When` 试跑后未确认就离开，`Then` 分类结果保持原样。
- GWT-4：`Then` 词表变更记录操作人与时间（审计）。

**依赖**：DR-021、DR-041。**风险**：中（试跑误写库是常见事故）。

**实现结果（2026-12-31，K1–K6 已按推荐确认；实现分支 `feature/DR-044-vocab-admin`）**：
- 主题词表：复用 `theme` 表无新迁移；`services/vocab_admin.py` 提供列表/新建/编辑/试跑/导出；code 唯一且创建后不可改，软停用不物理删除，父级成环与深度上限（5）校验，关键词去重/数量（≤200）/长度（≤50）、正则编译 + 长度（≤200）/数量（≤20）+ 被量词修饰的分组/反向引用/无界量词数量静态拒绝，优先级 0–1000，全部写 `logs/audit.jsonl`（`theme_created/updated/dryrun`）；保存后下次 `classify_pending` 现查 DB 生效，不自动重跑历史归类（界面提示）。
- 主题试跑：`POST /api/admin/themes/dryrun` 取最近 1000 条证据（`review_date DESC, id DESC`），当前 DB 规则与草稿规则共用 `pipeline/theme_match.py` 纯函数，返回改前/改后命中数、新增命中/失配命中/改判计数与 ≤60 字摘要样例；严格 SELECT 后 `rollback`，不写任何业务表（审计只追加日志文件）；未保存离开无副作用。
- 意图词表：`GET/POST/PATCH /api/admin/intent-terms` + `/dryrun` + `/export`；支持评价词/品类别名（品类必填且存在）、权重 0.01–1.00、同类型词条唯一、软停用；对最近 1000 条 `search_log.query` 用 `search_intent.evaluate_intent` 试跑改前/改后分布、改判数与截断样例，零写入；审计 `intent_term_created/updated/dryrun`。
- 保存后生效：主题保存后下次归类直接生效；意图词保存后清本进程参考缓存（`public_search.invalidate_reference_cache` 代际保护，在途旧重建不回写）并向 Redis 频道 `demandradar:cache:invalidate` 发布 `{scope:"reference"}`，各 API 进程 lifespan 订阅任务收到后清缓存；前端各 worker 收到 `reference` 也清本地 SSR 搜索短缓存，下一次搜索立即按新词打分；Redis 故障只 warning 退化 30s TTL（TD-086）。
- 导出：`GET /api/admin/themes/export`、`GET /api/admin/intent-terms/export` 返回当前 DB 词表 JSON 并写审计 `vocab_exported`（关闭 TD-029）。
- 后台页面：`/admin/themes` 双 Tab（主题词表/意图词表）编辑表单、试跑结果面板、保存/导出、未命中候选池总数展示；`/admin` 增加入口；`/api/admin/[...path]` 白名单扩展 `themes`、`intent-terms`；`config/vocab_admin.yaml` 校验试跑条数/字段上限。
- 验证：后端新增 13 项（`test_vocab_admin_units.py` 8 + `test_vocab_admin.py` 5），全量 **459 passed**，关键包分支覆盖率 **90%**（本地实测，CI 门槛 85%）；ruff/format/mypy 与静态词表扫描通过；前端 lint/typecheck/`test:unit` **23 项**（新增 reference 失效处理 1 项）/build 通过；Playwright E2E **49 passed**（新增 `admin-themes.spec.ts` 3 项：主题编辑→试跑零写入→保存→导出→恢复；意图词编辑→试跑→保存→导出→恢复；普通用户访问 403；真容器确认 `PUBSUB NUMSUB`=12：8 API + 4 前端）；`alembic` 仍 `0003 head`。
- 技术债：TD-026/029/059/075 → 已完成；TD-027 保留已延后（静态校验已落地，运行期正则超时仍缺）；新增 TD-086（参考缓存主动刷新依赖 Redis pub/sub，故障退化 30s TTL）；独立审查第 3 轮 0 Blocker / 0 Major / 2 Minor 可合并（明细见 `docs/review-log.md`）；PR #63 已合并 main `749c953`（squash），main 推送 CI（run 52993160695）success。

#### DR-045 任务监控与更新日志

**验收标准**

- GWT-1：`When` 打开任务监控，`Then` 每个源显示最近执行时间、耗时、新增条数、状态与失败原因。
- GWT-2：`Given` 某源连续失败 3 次，`When` 第 3 次失败落库，`Then` 触发告警（一期落日志 + 看板标红，渠道待 B3 定）。
- GWT-3：`When` 点击"手动补跑指定日期"，`Then` 该批数据 `env='backfill'`，且不计入"本次新增"。
- GWT-4：`When` 查看更新日志，`Then` 显示数据截止日、各源新增、新建/发布簇数，且与页脚数字一致（同一数据源）。

**依赖**：DR-012、DR-045 依赖 DR-043。**风险**：低。

**实现结果（2027-01-01，K1–K6 已按推荐确认；实现分支 `feature/DR-045-task-monitor`）**：
- 迁移 `0004_tasks_monitor_update_log.py`（head）：`raw_review.env`、`task_run.env`/`target_date`（含 check 约束与部分唯一索引 `uq_task_run_backfill_running`）、监控索引 `idx_task_run_monitor`、`daily_update_log`、`notification_channel` 空表（D12 预留）。
- 任务监控：`config/tasks.yaml`（8 个受监控任务项、`alert_fail_streak=3`、最近运行/日志上限、`backfill_stale_minutes=60`）+ `tasks_config.py` 启动校验；`services/task_monitor.py` 实时聚合 `task_run/task_state`（最近执行/耗时/新增/状态/失败原因截断 500 字、覆盖区间），live 运行连续 failed/degraded 3 次（partial 中性、success 清零）触发 `alert=true` + warning 日志 `task_source_alert`（`services/notifications.py::dispatch_task_alert` 仅日志，D12 通道未实现）；`GET /api/admin/tasks`。
- 手动补跑：`POST /api/admin/tasks/{source}/rerun` 仅 `appstore_review`，日期严格 `YYYY-MM-DD` 且 ≤ 业务时区今天；异步 202（先落 running `task_run(env=backfill,target_date)`，`asyncio.create_task` 后台执行，重复 running 409 `backfill_in_progress`，stale 自动标 failed）；`collect_appstore_reviews` 支持 backfill 目标业务日过滤/更旧页停止，写 `raw_review(env=backfill)`；`normalize_backfill_raw_ids` 只归一化本批 raw 为 `evidence(env=backfill)`；不改 live `task_state` 游标/失败计数，不计入更新日志新增；审计 `task_rerun_requested`。
- 更新日志：`services/update_log.py::write_daily_update_log` 按业务时区当日边界确定性 SQL 统计 `data_cutoff=max(evidence.review_date)`、`source_added`（仅 `env='live'` 且 `ingested_at` 当日，排除 backfill；已配置采集源补 0；DR-046 起叠加 `suggest_term.fetched_date=业务日` 的联想词新增）、`new_clusters`（当日 `cluster.created_at`）、`published_clusters`（当日不同 `cluster_id` 发布数），`log_date` 唯一 upsert；`POST /api/admin/logs/generate` + CLI `logs generate` 写审计 `update_log_generated` 并调用 `invalidate_public_caches(reason="update_log")`；`GET /api/admin/logs` 后台列表；公开 `GET /api/update-log/latest` 返回 `{item|null}`。
- 前台与后台页面：`/admin/tasks`（任务监控表/补跑表单/更新日志表+立即生成/最近运行；`/admin` 入口；代理白名单扩展 `tasks|logs`）；首页/档案页/需求卡/搜索页页脚通过 `getLatestUpdateLogCached` 显示同一 `daily_update_log` 行的 `数据截止 + 各源新增 + 新建簇 + 发布簇`（无日志时只显示原数据截止，不编造数字）。
- 验证：后端全量 **476 passed**（新增 17 项：`test_tasks_units.py` 5 + `test_tasks_monitor.py` 10 + 迁移对象 2），关键包分支覆盖率 **90%**（CI 门槛 85%）；ruff/format/mypy 与静态词表/意图种子词扫描通过；前端 lint/typecheck/`test:unit` **24 项**/build 通过；Playwright E2E **51 passed**（新增 `admin-tasks.spec.ts` 2 项：监控/补跑拦截/生成日志与首页页脚同源；普通用户 403 并自删账号）；`alembic` 已升级 `0004 head`；真容器 `PUBSUB NUMSUB`=12。
- 告警口径补充：GWT-2 的告警在查询任务监控/看板（`GET /api/admin/tasks`）时按 live `task_run` 序列评估并写 warning 日志（同一最近失败运行（failed/degraded）id 进程内去重，`last_run_id` 为该失败运行 id），不是任务落库同步钩子；DR-046 每日调度可在任务收尾后调用同一评估；补跑失败/回滚不影响 live fail_streak。
- 技术债：TD-023 已完成（raw_review/task_run env 透传）；TD-004 更新为 DR-045 已预留通知表/接口；新增 TD-087（进程内补跑不持久，DR-046/层 3 迁队列）、TD-088（百度联想采集器缺失，DR-046 前确认范围）与 TD-089（监控有界 N+1/更新日志聚合无复合索引，数据量评估后优化）；独立审查 3 轮 0 Blocker / 0 Major / 4 Minor 可合并（明细见 `docs/review-log.md`）；PR #66 已合并 main `bdfc521`（squash），main 推送 CI（run 53008774963）success。

#### DR-046 每日调度

**验收标准**

- GWT-1：`When` 到达 03:00，`Then` `daily_collect` 启动，八步按序执行（见 design.md §9），全程写 `task_run`。
- GWT-2：`When` 第 4 步失败，`Then` 后续步骤不执行，已完成的步骤结果保留，次日可续跑。
- GWT-3：`Then` 单次全链路耗时 ≤ 40 分钟（首版实测写入 `benchmarks/`）。
- GWT-4：`When` scheduler 容器重启，`Then` 不重复触发当天已成功的任务（按 `task_run` 日期判重）。

**依赖**：DR-012、DR-013、DR-021、DR-022、DR-023、DR-045。**风险**：中。

**实现结果（2027-01-01，K1–K6 已按推荐确认；PR #69 已合并 main `d8f0a6a`，main CI run 53108537558 success）**：
- 调度拓扑：`scheduler.py` 按业务时区 `config/daily.yaml` 的 `run_time`（默认 03:00）每个 tick 检查，到点且业务日无 `daily_collect` 父 `task_run` 时创建 running 父任务（source=scheduler），不执行长任务；`worker.py` 轮询领取 running 父任务并执行八步，保留心跳与优雅退出；scheduler/worker 重启按父任务与父 JSON 步骤状态判重/续跑；worker 与 CLI 用父 JSON owner token + `claimed_at` 6h 租约、每步续租、行锁校验 owner（fencing），失败/结束释放，避免同一天被双执行。
- 八步：`refresh_products`（iTunes lookup 批量刷新评分/评分数/版本，lookup 缺字段保留旧值并降级，刷新 `added_count=0`）、`collect_reviews`（复用采集，today=业务日）、`collect_suggest`（新增百度联想公开接口采集器 source=`suggest_baidu`，品类名+主题关键词种子，写 `suggest_term`；独立 5s 客户端、连续失败熔断、端点 `{seed}` 校验）、`normalize_and_dedup`、`embed_pending`、`classify_themes`、`cluster_and_metrics`（归簇 + 指标两个子 task_run）、`write_daily_log`（复用 DR-045，写自己的子 task_run）；每步调用既有 service 并保留自己的 task_run；`failed` 停止后续，`partial/degraded` 继续且父任务最终 partial；步骤超时按 `step_timeout_seconds` 视为 failed，并把遗留 running 子任务标 failed；父任务 `error_message` JSON 记录步骤状态/耗时/子 task_run。
- 配置/兼容：新增 `config/daily.yaml` + `daily_config.py`（八步顺序、run_time、tick/poll、step 7200s/claim 21600s、批次上限校验，`_bootstrap` 加载）；`config/collector.yaml` 增加 `suggest` 段（端点/超时 5s/重试 2/间隔/种子与结果上限/熔断阈值）；`config/tasks.yaml` 增加 `daily_collect` 与 `suggest_baidu` 监控项；无新迁移。
- CLI：`daily run [--date] [--steps]` 与 `daily status [--date]` 复用同一编排 service；`--steps` 先校验步骤名，只跑子集时父任务保持 running 并释放租约，后续可续跑；不新增 HTTP 后台接口。
- 验证：新增 DR-046 测试 **40 项**（`test_daily_units.py` 8 + `test_daily_pipeline.py` 28 + `test_suggest_collector_units.py` 4，覆盖配置/联想解析/步骤拼接、八步编排、失败停止、续跑、scheduler 判重、并发 ensure、手动子集续跑、并发 failed 重跑 CAS、租约过期/所有权 fencing（执行中被接管后旧执行器保存失败）、同名并发任务不误清理、worker 领取执行、运行时长上限、联想 HTTP 编码/重试/异常、联想幂等/熔断/空响应、产品刷新字段保留/变化/整批失败、更新日志联想计数、CLI 与 status），后端全量 **516 passed**；关键包分支覆盖率 **90%**（全量 app 89%，CI 门槛 85%）；ruff/format/mypy 与静态词表/意图种子词扫描通过；前端 lint/typecheck/`test:unit` **24 项**/build 通过；Playwright E2E **50 passed / 1 skipped**（跳过为既有 `admin-clusters` 门禁满足夹具缺失，与本点无关；本点无新增页面）；`alembic` 仍 `0004 head`。
- 已知边界：40 分钟目标与 TD-025 实测 1–2 小时冲突，按 K6 保留为目标、M4 收口记录实测；scheduler/worker/CLI 的父任务创建用 PostgreSQL advisory lock 串行化，领取用 owner token + 每步续租 + 6h 租约（大于 2h 单步超时），写父 JSON 前行锁校验 owner（fencing），结束时释放；子任务用 `trace_id` 批次 token 精确清理；`get_daily_job` 仍扫描最近 1000 条父任务（TD-092），多副本/超长历史的表达式索引留层 3（TD-092）；外部联想接口稳定性/worker 长任务中断登记 TD-090；独立审查与 PR 信息待合并后回填。

---

#### DR-047 采集目录管理（后台）

**目标**：运营在后台完成"搜产品 → 看样本 → 加入/停用 → 改品类"，全程不改代码、不发版。回应用户的原始疑问：**品类与产品是业务数据，不是代码**。

**风险标记**：🟡 中（批量误加入会污染榜单与赛道判断）。

**范围**：后台页面按关键词调 iTunes Search 代理接口搜 App，展示候选的评分 / 评分数 / 近 30 日条数 / 覆盖区间；一键加入 `product` 表（默认 `collect_enabled=true`，并触发一次单产品补采）；停用/启用（软删除，不物理删除）；改品类归属；展示每个产品的采集状态与最近一次成功时间。CLI 与后台共用同一套 service，禁止各写一份。

**验收标准**

- GWT-1：`When` 在后台搜索"网盘"并加入一个新 App，`Then` 该产品进入目录，5 分钟内完成首次补采，前台档案页可访问。
- GWT-2：`Given` 某产品近 30 日评论 < 10 条，`When` 点击加入，`Then` 弹出"该产品评论稀疏，加入后档案页将显示样本区间不足"的提示，运营确认后仍可加入（提示不阻断）。
- GWT-3：`When` 停用某产品，`Then` 次日任务不再采集它，历史证据保留，档案页显示"已停止采集，数据止于 YYYY-MM-DD"。
- GWT-4：`When` 重复加入同一 `trackId`，`Then` 返回"已存在"并定位到该产品，不产生重复行。
- GWT-5：`Then` 每次目录变更写审计（操作人、时间、动作、变更前后值）。
- GWT-6：`Then` 后台加入/停用与 CLI 执行的是同一个 service 方法（同一入口，不允许两套逻辑）。

**依赖**：DR-011、DR-012、DR-041。**风险**：中。

**实现结果（2027-01-01，K1–K6 已按推荐确认；PR #72 已合并 main `0fbd2b5`，main CI run 53121480279 success）**：
- 数据：迁移 `0005` 给 `product` 增加 `last_collected_at`（仅成功补采更新）、`last_collect_status`（`never/pending/running/success/partial/failed` + CHECK）、`last_collect_error`；按 `raw_review(env=live)` 的 `max(fetched_at)` 回填已有产品，downgrade 删三列。
- 后端：新增 `config/catalog.yaml` + `catalog_config.py`（搜索条数/探针并发/超时/缓存/稀疏阈值/分页/备注别名上限）；`collector/appstore.py` 增加 iTunes Search 与单 track 探针；`services/catalog.py` 统一 search/add/update/start/backfill/list；`collection.collect_appstore_reviews(standalone=True)` 单产品补采不读写全局 `task_state` 游标；`evidence.normalize_raw_ids(env='live')` 定向归一化；API `/api/admin/catalog/search|categories|""|{id}|{id}/backfill`，后台任务先落 `catalog_backfill` task_run 再执行；CLI `products add|list|disable|enable|set-category` 全部走同一 service。
- 前端：新增 `/admin/catalog`（搜索候选、稀疏确认弹窗、目录表、启停/改品类/重试补采）、`/admin` 入口、代理白名单 `catalog`；停用只改 `collect_enabled`，档案页沿用既有“已停止采集，数据止于 …”展示。
- 验证：新增 DR-047 测试 20 项（`test_catalog.py` 12 + `test_catalog_units.py` 6 + 迁移 2），全量 **535 passed**；关键包分支覆盖率 **88%**（全量 app 88%，CI 门槛 85%）；ruff/format/mypy 与静态词表/意图种子词扫描通过；前端 lint/typecheck/`test:unit` 24/build 通过；Playwright E2E **52 passed / 1 skipped**（跳过为既有 `admin-clusters` 夹具缺失；新增 `admin-catalog.spec.ts` 2 项，外部搜索/收录用路由 mock，不污染 dev 库）；`alembic` head `0005`；E2E 测试用户/反馈/日志/缓存键已清理。
- 已知边界：候选近 30 日/覆盖来自评论第 1 页且 50 条封顶（TD-094）；补采为 API 进程内任务，重启中断靠 stale 重试（TD-093）；5 分钟口径只承诺档案页可访问/证据/覆盖，主题与缺口分等次日 03:00 日批；未做 200 VU 压测（后台低频）。

---

#### DR-048 需求探针（搜索意图信号，比赛演示补充）

**目标**：在“已有应用抱怨”之外补一层真实需求源：用三个需求模板向公开搜索联想接口取词，清洗成需求句，按来源覆盖/排名/出现天数排序，给产品经理一个可跳回现有证据的需求侧信号。**明确不是搜索量或市场规模**。

**风险标记**：🟡 中（把联想误当需求/搜索量；外部接口变动；公开联想噪声）。

**范围**：三模板「有没有一个 App / 小程序 / 网站可以」× 百度/360/搜狗/B 站四个公开免登录联想接口；原始结果写 `suggest_term`，清洗聚合到 `demand_probe`；`/demand` Top 20 + 首页入口/Top 3 预览 + 搜索兜底；并入每日 `collect_suggest` 步骤。不做：真实搜索量/付费指数、登录态渠道（抖音/小红书/知乎）、签名绕过、人工访谈、需求自动立项。

**验收标准**

- GWT-1：`When` 每日采集运行，`Then` 三模板 × 四源各取前 10 条，原始行写入 `suggest_term`（source/seed/term/position/fetched_date）。
- GWT-2：`Then` 原始联想去模板/去重/长度/黑名单过滤后合并为需求句，按来源覆盖数 → 最好排名 → 窗口内出现天数排序，生成 Top 20。
- GWT-3：`Then` `/demand` 展示需求句、来源标签与最好排名、窗口内出现天数、首末出现日期；首屏固定写“搜索意图覆盖，不是搜索量”。
- GWT-4：`Then` 每个需求句可一键跳到 `/search?q=...`；能近似命中已发布簇时显示“已有竞品抱怨 N 条”，否则“暂无竞品证据”，不空白/不裸错。
- GWT-5：`Then` 单源超时/结构异常只记 partial，四源全挂才 degraded；任务带 trace_id，失败可留痕/被超时清理；页面显示数据更新时间。
- GWT-6：`Then` 只访问公开免登录接口，不带 Cookie/登录态、不绕签名；不展示评论正文；模板/黑名单/阈值全部配置化。

**依赖**：DR-046、DR-047、DR-034。**风险**：中。

**实现结果（2027-01-02，PR #78 已合并 main `3d0ef8c`，main CI run 53172135258 success）**：
- 数据：迁移 `0006` 新增 `demand_probe`（需求句/原始样例/来源排名/窗口天数/首末日期；唯一键 + CHECK + 排序索引），原始联想继续在 `suggest_term`。
- 后端：`config/demand_probe.yaml` + `demand_probe_config.py`；四源适配器（百度 GB18030 JSONP、360 JSON、搜狗 GB18030 JSONP 尾部参数、B 站 JSON；结构异常抛 FetchError；无 Cookie/登录态；原始词 200 字截断）；规则清洗（25+ 模板前缀、去标点/口语“的”、长度/中文/黑名单、命中计数日志）；`GET /api/demand-probes`（独立 COUNT、Cache-Control 300s、pg_trgm 关联已发布簇证据数）；`collect_suggest` 内调用，单源 partial/全挂 degraded，TaskRun 写 trace_id，异常先 rollback 再 failed。
- 前端：`/demand` 深色 Top 20、首页入口 + Top 3 预览、搜索空态/降级/无结果兜底、页脚四源标签、页面底部 WatchCta 反馈入口；首页预览使用原生 `<a>`，避免 `renderToStaticMarkup` 误用客户端 Link。
- 验证：后端全量 **557 passed**（新增 16 项 + 参数化扩展；单元/解析、真库采集聚合/失败/API、迁移、每日步骤），关键包分支覆盖率 **88%**；ruff/format/mypy 全绿；前端 lint/tsc/24 单测/build 通过；Playwright E2E **48 passed / 9 skipped**（新增 2 项；跳过为既有 admin 夹具）；迁移 head `0006`；真实四源采集成功（原始 94 条、清洗后 56–60 条需求句）。
- 已知边界：`source_count` 常为 1（语义同义合并二期，TD-095）；关联证据为 pg_trgm 近似且 O(探针×簇)（TD-096）；`demand_probe` 旧行无清理（TD-097）；公开联想无 SLA（TD-098）；未做 200 VU；未上线。

---

#### DR-049 监控词（站内命中）

**目标**：登录用户维护最多 5 个词；每日日批后查百度+360公开联想，命中写 `watch_hit`；`/account/watches` 站内查看；后台可禁用。

**验收**：GWT-1 5 词/每日写配额/重复幂等；GWT-2 PII/黑名单/后台禁用/审计；GWT-3 日批采集不写核心表、跨源命中首末日期/次数；GWT-4 列表/删除/错误态；GWT-5 单源/单词失败不阻断、主日批不失败；GWT-6 owner-only/账号删除级联/不公开；GWT-7 配置驱动。

**实现**：迁移 `0007`；`config/watch.yaml`；PR #80 已合并 main `e9328e8`；后端 583 passed / 关键包 88%；E2E 51+9 skipped；审查 0B/0M。

#### DR-050 实时联想（搜索旁路）

**目标**：搜索 fallback/空态时，登录用户点击后并行查四源公开联想，3s 总预算、Redis 缓存/限流/熔断；不阻塞搜索首屏、不写库。

**验收**：GWT-1 游客不请求/登录提示；GWT-2 单源失败跳过、全失败/空源 degraded 不 500；GWT-3 来源分组/未入库声明；GWT-4 10min 缓存；GWT-5 分钟/小时限流、429/403 熔断；GWT-6 PII/URL/黑名单/`{seed}` 编码/不写日志；GWT-7 配置驱动；代理 8s 超时留余量。

**实现**：`config/live_probe.yaml`；`GET /api/live-probe`；PR #81 已合并 main `e39aff7`；后端 600 passed / 关键包 88%；E2E 53+9 skipped；审查 0B/0M。

#### DR-051 异步评论补采（临时证据）

**目标**：实时联想后，登录用户可按词补采相关 App 的公开评论摘要；异步任务、只给发起人、7 天内可见，不自动公开/进指标。

**验收**：GWT-1 登录用户点击创建，游客 401；GWT-2 202+轮询 queued/running/success/partial/failed；GWT-3 iTunes 前 3 App ×1 页，最多 20 条 ≤60 字摘要+星级+日期+来源；GWT-4 只写临时表、owner-only、7 天可见、不写核心表；GWT-5 1 活跃/3 日/50 全局、429、空结果可解释；GWT-6 关键词 PII/黑名单/URL、公开免登录端点；GWT-7 配置化+stale 恢复。

**实现结果（2027-01-02，PR #82 已合并 main `9869f37`）**：迁移 `0008` + API/服务/前端面板；后端全量 **615 passed** / 关键包 88%；前端单测 24 / E2E 53 passed+9 skipped；独立审查首轮 0B/5M/10m → 修复后复审 0B/0M。已知边界：API 进程内后台任务（TD-099）、过期行不物理清理（文案“7 天后不再展示”，TD-100）、摘要 PII 未过滤（TD-101）、全局配额无 advisory lock/无幂等键（TD-102）；iTunes 搜索结果质量仅作临时参考；**未上线**。

#### DR-052 机会简报（决策增强）

**目标**：把已发布需求簇从“证据 + 指标”组织成 PM 可带进评审的决策页：先给“优先验证/持续观察/暂不投入”的判断与置信度，再给为什么现在、谁最痛、现有替代、竞品缺口、切入角度、反证与下一步验证；所有内容可追溯到证据或 SQL 指标。

**验收**：

- GWT-1：首屏先出现判断条 + 置信度 + 3 条以内理由，不把判断放折叠区。
- GWT-2：每条理由对应证据/指标；证据区 3–5 条，含产品/星级/日期/≤60 字摘要/可点回来源。
- GWT-3：展示趋势、以数据截止日为锚的同品类同主题在架产品最近 7 天新增证据、覆盖区间标记、发布版本日期；趋势/覆盖不足时明确写“样本不足/样本区间不足”，不编造。
- GWT-4：展示后台 `audience_tags`/`scene_tags`；为空时写“运营尚未标注人群/场景”，列入数据缺口。
- GWT-5：展示簇内 Top 产品主题占比/缺口分，以及最多 3 个替代候选；推断内容显著标注“不是真实迁移”。
- GWT-6：展示主题级切入角度 + 可执行验证动作，标注“方向提示/验证模板，不是结论”。
- GWT-7：展示反证；无记录时写“暂无反证记录”；固定样本偏差与方法论说明。
- GWT-8：草稿/归档/无最新快照 404；不返回 `evidence.body`；公开可读。
- GWT-9：首屏 P95 ≤1.5s；接口 P95 ≤500ms；Redis 300s，发布后失效。
- GWT-10：阈值、置信度口径、验证模板、静态风险文案全部在 `config/opportunity.yaml`。

**实现结果（2027-01-02，PR #85 已合并 main `cb1bfa9`，main CI run 53287385788 success）**：

- 后端：`config/opportunity.yaml` + `opportunity_config.py`；`repositories/public_cluster_detail.py` 增加同品类同主题 live 证据计数、覆盖边界与跨产品低星证据查询；`services/opportunity_brief.py` 纯规则判定/置信度 + 快照/证据/竞品快照组装 + Redis 300s 缓存；`GET /api/opportunities/{cluster_id}` 公开只读，草稿/归档/缺快照 404；`config/cache_invalidation` 复用需求卡前缀，发布后一起失效。
- 前端：`/opportunity/[id]` SSR + 页级 HTML 缓存；需求卡增加“生成机会简报”入口；首屏判断、数据缺口、证据清单、375px 无横向溢出。
- 验证：后端全量 **635 passed**（新增 20 项）；关键包 88%；前端 lint/tsc/24 单测/build；E2E 54 passed / 9 skipped（新增 `opportunity.spec.ts` 1 项）；迁移仍为 `0008`（无新表）。
- 已知边界：不新增采集源、不调 LLM、不做导出/分享；JTBD/迁移意图/功能请求待 DR-053；替代候选为同品类同主题推断；标签为空时只显示缺口；`why_now` 统计同品类同主题、在架产品的 live 证据（不并入发布快照冻结成员），避免发布后“最近新增”恒为 0；**未上线**。

#### DR-053 结构化需求标签（证据 → JTBD/替代/迁移/功能请求/支付意愿）

**目标**：从已发布簇冻结成员证据中离线抽取结构化标签，人工审核后回填机会简报；解决“谁最痛、为什么换、具体想要什么”只能靠运营手填的问题。

**验收**：

- GWT-1：规则+离线 LLM 抽取 7 类标签（jtbd/trigger/workaround/switching_intent/requested_feature/willingness_to_pay/segment），每条带 evidence_id、quote_60、confidence、method、pending。
- GWT-2：evidence_id 必须属于本批、quote 必须是摘要连续子串、类型/长度/字符合法；失败丢弃并计数。
- GWT-3：规则预筛先落库；显式 `--no-llm`/未配置模型时规则-only 返回 success 并写 `rules_only` 标记（不阻塞后续 LLM 补抽）；已配置模型但调用/校验失败时保留规则结果并返回 partial/degraded。
- GWT-4：后台 `/admin/tags` 可批准/拒绝/合并同义值；仅 approved 进公开简报。
- GWT-5：机会简报新增“结构化需求标签”，按类型聚合 value/evidence_count/evidence_ids；segment 补充谁最痛，workaround/switching_intent 补充现有替代；空时明确提示。
- GWT-6：pending/rejected 标签不公开；草稿簇不公开。
- GWT-7：输入前 PII 脱敏；只送 summary_60，不送 body；标签表不存正文。
- GWT-8：7 类标签为固定枚举（配置校验与 DB CHECK 一致）；批量、长度、规则/PII 正则、提示词路径、trace 路径配置化。
- GWT-9：`evals/evidence_tags.jsonl` 20 黄金 + 3 对抗；dry-run 结构校验；live 格式/引用 100%、语义 ≥85%。

**实现结果（2027-01-02，PR 待建）**：

- 数据：迁移 `0009` 新增 `evidence_tag`（7 类 CHECK、value/quote 长度 CHECK、唯一键、审核人/时间、FK CASCADE/SET NULL）与 `evidence_tag_processed`（已抽取标记，避免重复调模型；规则-only 写 `rules_only` 以便 `--limit` 推进，失败批不写）。
- 后端：`config/evidence_tags.yaml` + `evidence_tags_config.py`；`prompts/evidence_tags.md`；`services/evidence_tags.py` 规则预筛 + 离线 LLM 批处理 + 引用/quote 护栏 + 审核/合并/聚合 + `logs/evidence_tags_trace.jsonl` 观测（模型/提示词版本/耗时/拒绝数）；`GET/PATCH/POST /api/admin/evidence-tags*`；CLI `tags extract --limit N [--no-llm]`；机会简报 `structured_tags` 回填。
- 前端：`/admin/tags` 审核工作台（列表、批准/拒绝、合并）；机会简报“结构化需求标签”区与 segment 人群补充。
- 验证：后端全量 **664 passed**（新增 29 项）；关键包 88%；前端 lint/tsc/24 单测/build；E2E 55 passed / 9 skipped；迁移 head `0009`；eval dry-run 20 黄金 + 3 对抗。
- 已知边界：仅用 summary_60 抽取（TD-108）；同义合并靠人工（TD-109）；标签无时效衰减（TD-110）；不新增采集源、不调用在线 LLM；**未上线**。

#### DR-054 证据包导出/分享（Markdown/JSON/PDF + 只读分享链接）

**目标**：把机会简报导出为可粘贴进 PRD 的 Markdown/JSON 与可打印 PDF，并生成可过期、可撤销的只读分享链接；导出内容带证据 ID、来源链接、数据截止、置信度与方法论，不泄露评论正文。

**验收**：

- GWT-1：登录用户导出 Markdown，包含完整章节、证据 `[E{id}]`/来源链接/星级/日期/≤60 字摘要、结构化标签、数据截止与方法论，不含正文。
- GWT-2：导出 JSON 与公开机会简报同构并附 `export_meta`。
- GWT-3：点击“打印 / 存为 PDF”进入需登录的打印视图，打印时隐藏导航/操作按钮，保留结论、证据与来源。
- GWT-4：复制 Markdown 可粘贴到飞书/Notion。
- GWT-5：登录用户生成只读分享链接，未登录可打开同一简报，无导出/编辑操作、`noindex`。
- GWT-6：分享默认 30 天（配置 1–90 天），创建者可列表/撤销；过期/撤销/簇下架或归档访问 404；token 只存 SHA-256，不写应用日志且 uvicorn access log 中路径 token 脱敏为 `[redacted]`。
- GWT-7：导出/创建/撤销需登录；游客提示登录；不能撤销他人分享（管理员除外）。
- GWT-8：导出/分享创建/撤销写 `export_log`，分享创建/撤销写审计；不存导出内容、不返回 `evidence.body`。
- GWT-9：有效期、可选项、配额、token 字节数、文件名前缀、导出开关配置化；分享/打印路径为固定路由契约（`/share/opportunity/{token}`、`/opportunity/{id}/print`）；公开配置接口驱动前端默认有效期/选项/启用状态（配置读取失败显示不可用、不硬编码默认值；关闭时操作条隐藏按钮、打印页显示关闭态、API 返回 503，不裸 500）。

**实现结果（2027-01-03，PR #89 已合并 main `0bcb9d3`，main CI run 53350176274 success；独立审查第 3 轮 0B/0M/9m 已修/登记 TD-117）**：

- 数据：迁移 `0010` 新增 `export_share`（token_hash 唯一、cluster_id/created_by FK CASCADE、expires_at > created_at CHECK、索引 `(cluster_id, created_by)`/`(expires_at)`）；复用 `export_log` 记录 `markdown/json/pdf/share/share_revoke`。
- 后端：`config/export.yaml` + `export_config.py`（含 `share_option_days`）；`services/opportunity_export.py` 渲染 Markdown/JSON、分享创建/列表/撤销/公开读取；`routers/opportunity_export.py`（含公开 `GET /api/export/config`）、`routers/shared_opportunity.py`；`log_redaction.py` 对 `uvicorn.access` 分享路径 token 脱敏；PDF 走浏览器打印（不新增服务端依赖）。
- 前端：机会简报操作条（导出 Markdown/JSON、复制、打印链接、生成/撤销分享、有效期 7/30/90 天）；`/opportunity/[id]/print` 打印视图；`/share/opportunity/[token]` 只读分享页；Next 同源代理 `/api/opportunity-exports`、`/api/opportunity-shares`、`/api/opportunity-shares/[id]`。
- 验证：后端全量 **682 passed**（新增 18 项）；关键包 88%；前端 lint/tsc/24 单测/build；E2E 58 passed / 9 skipped；迁移 head `0010`；导出/分享/撤销/过期/越权与只读分享页均有真库与 E2E 覆盖。
- 已知边界：PDF 仅浏览器打印（TD-112）；分享链接无访问密码（TD-113）；过期分享行不自动清理（TD-114）；分享实时读取而非冻结快照（TD-115）；导出不可自定义勾选章节（TD-116）；公开分享路径网关访问日志脱敏待层 3 接入（TD-117）；**未上线**。

---

## 3. 决策记录

### 3.1 架构与选型（A1–A9，2026-12-15 确认）

见 `AGENTS.md` 附录 A.1，与本文不重复。要点：JWT 双令牌 / 模型配置全走 `.env` 且供应商中立 / 嵌入用本项目自建 bge-m3 容器 / 评估自建 JSON 集 / 留存 730 天 / 回填按实际覆盖区间 / 归簇 0.85 + 同品类同主题 / 无域名无 HTTPS / 不引 ES。

### 3.2 本轮补充决策（D1–D9，2026-12-15 确认）

| 编号 | 决策 | 影响面 |
| --- | --- | --- |
| D1 | 搜索意图**一期三类**（查竞品/验证假设/宽泛探索），查场景与查功能降级为关键词召回兜底 | DR-034、意图词表结构 |
| D2 | **在线不调 LLM**，结论走模板；`/api/search/explain` 留空位默认 404 | DR-034、ADR-01 |
| D3 | 首页榜单**做**，Top 20 已发布簇 + 搜索框 + 数据截止日 | DR-031、里程碑 M3 |
| D4 | 一期做**登录 + 收藏 + 反馈**，砍掉监控词（"监控这个词"改为"我要关注这类问题"写候选池） | DR-041、DR-042 |
| D5 | 缺口分公式按 design.md §4.2 首版写死，两周后用真实日志校准 | DR-023 |
| D6 | 嵌入服务**本项目 compose 自建**（8083），不复用其他项目容器 | DR-001、ADR-02 |
| D7 | 内存限额**不下调**（postgres 3G / redis 1G / app 4G），开发时停掉另一套项目容器 | DR-001 |
| D8 | 一期交付 = 本机 compose 全栈起来 + 冒烟通过 + 局域网 IP 可访问，**不算上线** | milestone M4 收口口径 |
| D9 | 首版产品清单由我出候选（13 品类 47 款），项目负责人勾选确认；清单**以数据库为运行时真相**，仅转写为 `config/products.seed.yaml` 作初始化种子，不在运行期读取 | DR-012 前置输入、DR-047 |

### 3.3 双时间口径（D10）

前台一律用**业务日**（`evidence.review_date`，UTC+8），文案写"数据截止 YYYY-MM-DD"，禁止"今日"；后台任务监控用**管道日**（`task_run`），文案写"本次新增 N 条"。两个数字不一致属正常，不得在页面上并列展示。

### 3.4 主题未命中率口径与泛化差评主题（D11，2026-12-26 负责人确认）

- **口径变更**：M2 收口门槛"主题未命中率 ≤ 30%"中的"未命中率"= **差评子集（`rating ≤ 3`）中 `theme_id IS NULL` 的占比**；全量未命中率仍须一并报告，不设硬门槛（好评/中性不计入抱怨主题口径）。
- **新增主题**：第 13 个主题 `generic_rant`（泛化差评与情绪宣泄，`priority=20`，低于全部具体主题，只有不命中具体主题的泛化差评才落到这里）。背景：DR-021 首轮词表（12 主题）全量命中 4589/10500=43.7%，未命中 5911 条中 5 星好评 3149 条且差评子集未命中率 43.1%，无法仅靠具体抱怨主题达成 M2 门槛。
- **实测（2026-12-26，dev 库 10500 条，task_run #21）**：13 主题 / 255 关键词 / 21 正则；`themes classify --all` 45.5s → 全量命中 5501（52.4%）、未命中 4999（47.6%，其中 4–5 星及无评分 3340 条）；差评子集 5847 条命中 4188（71.6%）、未命中 1659（28.4%）≤ 30% ✅。`generic_rant` 归类 912 条；候选池 `pending` 4999 / `resolved` 912。TD-030 关闭。
- **影响面**：DR-021（词表与实测）、DR-022（归簇时主题分布）、milestone M2 收口条件。

### 3.5 告警与通知渠道产品化（D12 / B3，2026-12-26 负责人确认）

- **决策**：告警/通知接收渠道做成**用户自定义接入的产品能力**（飞书机器人 / 邮件 / Webhook 等由使用者自行配置），不把负责人个人地址写死在代码或 `.env` 里；需求雷达面向产品经理，不只面向项目负责人。
- **M2 收口口径**：先用结构化日志 + 后台看板标红兜底，不阻塞 M2；用户自定义接入列为后续独立功能点，DR-045 任务监控预留通知配置接口与配置存储，具体通道清单另行设计确认。
- **状态**：B3 已关闭（口径已定，通知接入实现另行排期）；影响 TD-004 去向与 M2 收口报告。

### 3.6 M2 收口评审决定（D13，2026-12-26）

- M2 五项收口条件全部达标，验收证据见 `docs/milestone-M2-closure.md`；技术债 47 条（TD-001~TD-047）逐条评审并在 `docs/tech-debt.md` 留处置与复查时点。
- M2 收口只做里程碑验收，**不部署、不上线**；负责人已于 2026-12-26 确认 M2 收口，阶段三进入层 1 的 M3 首个功能点 DR-031 榜单首页（设计简报待确认 K1–K6 后编码）。

### 3.7 竞品档案页口径（D14，2026-12-26 负责人确认）

- **K1 数据来源**：档案页读 `snapshot(scope='product')` 最新快照 + `product` / `evidence` 明细，不实时重算指标、不新增表；数据截止日取 `max(evidence.review_date)`。
- **K2 替代品流向**：同品类、同目标主题、缺口分更低的候选 Top3，页面必须显著标注“替代候选（同品类同主题缺口推断，不是真实用户迁移数据）”。
  - **K2 修订（2026-12-29，Hotfix B，D17-P3）**：候选只从**在架且样本充足**的同品类产品里选（`is_active=false` 已停用、覆盖天数不足或快照样本不足的一律排除，不再把停用/样本不足产品当替代候选）；横向对照表保留全部同品类产品，但逐行标注不可比原因并排序：在架且样本充足（缺口分降序）→ 在架但样本不足（`sample_label="样本区间不足"`）→ 已停用（`is_active=false`、`inactive_label="已停用"`，即使样本充足也排最后）；停用行仍保留样本判定结果，前端优先展示停用原因。
- **K3 功能缺口**：产品快照中排除 `generic_rant` 且 `cnt_30d > 0` 的主题，按 `gap_score` 降序取 Top3，可点击进入主题下钻。
- **K4 样本不足**：评论覆盖天数 `< 30` 天或快照 `sample_sufficient=false`，任一满足即标“样本区间不足”，且不参与同品类横向排序（排序见 K2 修订：在架且样本充足在前、缺口分降序 → 在架但样本不足 → 已停用最后；不可比行与已停用行均不参与排名）。
- **K5 主题下钻**：同页 query 参数（`?theme=<id|unclassified>&rating=1-5&page=n`）SSR 渲染 + 独立证据 API；堆叠条补“未归类”残差段；支持星级过滤与分页。
- **K6 缓存与 60 字**：档案页只做后端 Redis 300s 单层缓存（不加前端 HTML 缓存）；后端只返回 `summary_60`，前端统一由 `EvidenceSummary` 组件按字符截断至 ≤60 字，后续需求卡页复用同一组件。
  - **K6 修订（2026-12-30，Hotfix C，D17-P5）**：档案页新增前端进程内页面级 HTML 缓存（默认 300s，`PROFILE_HTML_CACHE_TTL_MS` 可覆盖、0 关闭；`frontend/lib/page-html-cache.ts`）。缓存键含产品 id、`theme`、`rating`、`page` 与 `from=search` 标记（不同下钻/筛选/来源互不串页）；同一键并发请求只渲染一次（单飞），整页失败或下钻证据接口失败（显示“暂时加载失败”的降级页）都按降级页只缓存 5s（`PAGE_HTML_CACHE_DEGRADED_TTL_MS` 可调）；最多保留 64 条（`PAGE_HTML_CACHE_MAX_ENTRIES` 可调），超出按写入顺序淘汰最旧一条；页面内导航改用原生 `<a>`（服务端渲染后的 HTML 不再依赖 Next 路由脚本接管导航）。前端缓存与后端 Redis 缓存叠加后极端相位最多约 600s 陈旧（TD-050）。
- **验收结果**：DR-032 GWT-1~5 已实现并在真实容器 / 真库测试验证，证据见 `docs/design-briefs/DR-032.md §10` 与 `docs/review-log.md`；新增 TD-052~TD-055，TD-042 关闭；性能压测与 Playwright E2E 已在 M3 收口完成（见 `docs/milestone-M3-closure.md`）；一期未上线。

### 3.8 需求卡页口径（D15，2026-12-26 负责人确认）

- **K1 数据来源**：详情头部只读 `status='published'` 簇的最新 `cluster_version` 快照；证据链读实时 `cluster_evidence JOIN evidence JOIN product`；草稿/归档/不存在/缺最新版本快照统一 404 `需求簇不存在`；`data_cutoff` 取全局 `max(evidence.review_date)`。
  - **D15 修订（2026-12-29，Hotfix B，D17-P4）**：每日指标任务只改写**草稿簇**的指标列并只为草稿簇写簇级快照；已发布簇的数字在发布时冻结（`cluster` 列与 `cluster_version` 快照），每日任务不再改写——首页列表（读 `cluster` 列）与需求卡（读发布快照）由此读同一份冻结数字，不会再出现“列表分数每天变、详情还是发布时分数”的不一致；`scripts/recheck_metrics.sql` 的簇级复算同步只看草稿簇；`grade_counts`、`max_gap_score` 与 `MetricsSummary.cluster_snapshots` 也只统计/只计草稿簇。已发布簇在重新发布前分数不随新证据变化（重新发布能力见 DR-043，TD-073）。
- **K2 缺失字段兜底**：顶部四块永不隐藏；`one_liner` 空显示“一句话定义待补充”；`trend` 空显示 `—` 与“趋势样本不足”；反证为空显示“暂无反证记录”且保留区块；`gap_grade`/`signal_label`/`trend_label` 由后端确定性映射（缺口分档复用 `pipeline.metrics.assign_gap_grade`）。
- **K3 证据链接口**：`GET /api/clusters/{id}/evidence?rating=1-5&page=&size=`；默认 `size=20`、上限 50（超限 422）；按产品分组、组内 `review_date DESC → id DESC`、组间按筛选后产品总数降序 → `product_id ASC`；仅返回 `summary_60` 与 `id/rating/review_date/source_url`，绝不返回 `evidence.body`；`rating_counts` 固定含 `all` 与 `1`..`5` 且基于全簇成员统计、不受 `rating` 影响；排除 `summary_60` 为空的成员。
- **K4 可切入角度**：`config/cluster_angles.yaml` 配置 13 个主题 + `default`（各 1–2 条方向提示）；主题 code 已配置取对应列表，主题为空/None 取 `default`，主题 code 存在但未配置返回 `[]`；页面固定标注“方向提示（配置模板，不是结论）”；配置不合法启动即失败。
- **K5 同赛道参照产品**：同品类、启用、非本簇成员、快照样本充足且覆盖 ≥30 天、同主题缺口分低于本簇缺口分的候选，按 `gap_score ASC NULLS FIRST → product_id ASC` 取最多 3 个；快照缺该主题条目按 `gap_score=null` + “近 30 日无该主题负面记录”展示；`generic_rant`/簇主题为空/本簇缺口为空直接返回 `[]`；页面固定声明“参照候选（同品类同主题缺口推断，不代表已上线同类功能）”。
- **K6 缓存**：详情后端 Redis 300s 单层缓存（`demandradar:public:cluster:{id}`），Redis 超时/连接失败/坏 JSON 降级直查 DB；证据接口不缓存；前端详情不设页面级 HTML 缓存；发布后无主动失效见 TD-050。
  - **K6 修订（2026-12-30，Hotfix C，D17-P5）**：前端新增两层进程内缓存：① 簇详情元数据缓存 30s（键 `cluster-detail:{id}`，只缓存成功结果，`generateMetadata` 与页面共用；`CLUSTER_META_CACHE_TTL_MS` 可调、0 关闭，同键并发单飞）；② 页面级 HTML 缓存（默认 300s，`CLUSTER_HTML_CACHE_TTL_MS` 可覆盖、0 关闭），缓存键含簇 id、`rating`、`page`，单飞重建、整页失败或证据接口失败（降级页）只缓存 5s（`PAGE_HTML_CACHE_DEGRADED_TTL_MS` 可调）、最多 64 条（`PAGE_HTML_CACHE_MAX_ENTRIES` 可调）。页面内导航改用原生 `<a>`；证据接口仍不缓存。前端缓存与后端 Redis 缓存叠加后极端相位最多约 600s 陈旧（TD-050）。
- **验收结果**：DR-033 GWT-1~4 已实现并在真库测试与真实容器验证，证据见 `docs/design-briefs/DR-033.md §11` 与 `docs/review-log.md`；后端全量 279 passed、前端 lint/typecheck/build 全绿；新增 TD-056~TD-058，关闭 TD-049，扩展 TD-050/TD-045/TD-055；性能压测与 Playwright E2E 已在 M3 收口完成（见 `docs/milestone-M3-closure.md`）；一期未上线。

### 3.9 搜索三分支口径（D16，2026-12-26 负责人确认 K1–K6）

- **K1 意图词表**：词表进数据库 `intent_term`（评价词 + 品类别名 + 权重/启停，唯一约束 `(term_type, term)`，`category` 必填 `category_id`）并由 `config/intent_terms.seed.yaml`（初始 60 个评价词 + 29 条品类别名）经幂等 CLI `python -m app.cli search seed-terms` 灌库；代码只做归一化 + 打分排序，禁止硬编码意图词/名单。后台增删与试跑界面留 DR-044 / M4（TD-059）。
- **K2 结论生成**：在线链路不调用大模型；`prompts/conclusion.md` 分段模板 + 占位符白名单（9 个分段；Hotfix A 后为 12 个，新增数据停滞与覆盖不足（有/无新增项）三个提示分段）启动时校验，渲染只做占位符替换与缺字段 fallback。数字全部来自 SQL 聚合/已发布快照，中文展示文案不写进 app 代码（静态扫描测试兜底）。
- **K3 召回与排序**：SQL 结构化过滤（已发布、`rating≤3`、同一数据截止日往前 30 天、主题映射）与 `pg_trgm` 三元组召回**必走**；向量仅作为候选不足 3 条时的补充召回，超时 500ms 或服务不可用直接跳过、不重试；排序用规则（硬匹配/评分/日期等），不引入模型重排序；查询嵌入未做缓存与专项调优（TD-062）。
- **K4 档案页联动**：仅当从搜索跳转（`/product/{id}?from=search`）时，档案页顶部显示“最近 7 天新增主题变化”横幅（当前 7 天 vs 上一 7 天，按数据截止日回溯，新增数为 0 的主题不列）；直接访问档案页不显示；API 始终返回 `recent_theme_changes_7d`，旧缓存缺该字段时重查。
  - **K4 修订（2026-12-27，Hotfix A，D17-P2；依据 A.2 第 5 条）**：横幅以该产品评论覆盖区间为前提，判定按以下优先级（① 优先于 ②，两者互斥）。① **数据停滞**：覆盖终点早于最近窗口起点 → `coverage_stale=true`，不列新增项，文案说明“数据止于哪天、无法判断”，**不得**写“暂无新增主题变化”；② **覆盖不足**：未停滞，但覆盖起点晚于上一窗口起点，或覆盖终点早于最近窗口终点 → `coverage_short=true`，前端在横幅标题旁显示“样本区间不足”标记；文案按有无新增项分别取 `[recent_theme_changes_short_items]`（“最近 N 天新增主题变化：…（该产品评论仅覆盖 X 至 Y，天数不足，以上变化仅供参考）”）或 `[recent_theme_changes_short_empty]`（“该产品评论仅覆盖 X 至 Y，天数不足，暂无法判断最近 N 天是否有新增主题变化”，不再说“暂无新增”）；覆盖边界不完整时退回标准文案，只保留标记；③ 覆盖边界未知的那一侧不参与判定（例如起点未知、终点落在最近窗口内，仍判“覆盖不足”），两侧都未知则不标记。判定规则是纯函数，文案全部来自 `prompts/conclusion.md` 新增的 `[recent_theme_changes_stale]`、`[recent_theme_changes_short_items]`、`[recent_theme_changes_short_empty]` 三个分段；接口没给出文案时前端显示中性兜底，不替接口断言“没有变化”；旧缓存缺少这两个字段时按“无标记”返回（最长 300 秒后随缓存刷新）。
- **K5 关注按钮**：搜索兜底页展示“我要关注这类问题”按钮，点击仅提示“关注功能将在登录上线后开放”，不写 `watch`、不要求登录（TD-061）。
- **K6 游客纠错**：兜底页提供“这其实是某产品”下拉 + 提交，游客可写作为权限矩阵的唯一游客写例外：`POST /api/search/corrections` 写 `feedback`（target_type=`search`）候选池，字段白名单 + 长度限制 + 产品存在性校验 + 幂等键唯一；限流用 `ip_hash`（HMAC，5 次/10 分钟），Redis 故障时放行优先可用性；不存原始 IP。普通反馈/收藏仍需登录（A1/D4）。
  - **K6 修订（2026-12-27，Hotfix A，D17-P1，替代上面一句的限流口径）**：防刷改为**两级计数闸**。① **全站总闸始终生效**（默认 30 次/小时）：无论请求来自哪里都共用，兜住候选池被刷的上限；② **按客户端闸默认关闭**（默认 5 次/10 分钟）：当前部署没有反向代理，拿不到可信的客户端地址，开启会让所有人共用一个桶；层 3 接入会改写 `x-forwarded-for` 的网关后再开启（前提：API 与前台只能经该网关访问），并把 `correction_trusted_proxy_hops` 设为可信跳数，服务只取该跳数对应的那一跳，请求方自填的转发头一律不采信。
    - **判断顺序**：幂等键判重（重放不消耗额度）→ 开启时先判按客户端闸、再判全站总闸（被按客户端闸拒绝的请求不占用全站额度，避免一个人抽干全站额度）→ 产品查询。每个时间窗内第一次被某道闸拒绝时，记录一条只含闸门名、不含地址的告警日志（`rate limit window blocked: gate=client` / `gate=global`），同一窗口内不重复记录。
    - **计数闸语义**：先 `INCR` 再 `EXPIRE … NX`（只在键还没有过期时间时设置，需要 Redis 7 及以上），不续期；每次请求都会补上缺失的过期时间（上次设置失败、或进程在两条命令之间中断，都会在下一次请求时自愈，不会留下永不过期的计数器）；Redis 故障放行并记告警（TD-064）。
    - **配套收紧**：幂等键只在 `target_type='search'` 内判重，被其他类型反馈占用时返回 422（不再串号或 500）；`product_id` 限定 bigint 正数；查询词与幂等键都拒绝控制字符、孤立代理项、双向控制符与 Unicode 标签字符（返回 422，不再落到数据库层报 500）；候选池记录内容截断到 500 字。
    - **Next 同源代理转发前校验**：来源必须同源（带 `sec-fetch-site` 时只接受 `same-origin` / `none`；带 `Origin` 时主机必须与访问主机一致，忽略大小写；两者都不带的请求不是浏览器发出，交给后两项检查）否则 403；内容类型必须 JSON 否则 415；请求体超过上限返回 413（边读边拦，不整体读入内存；读取中断或请求体不是合法 UTF-8 按 400）。代理只原样转发放行头，不读取 `x-real-ip`、不伪造占位地址。
    - **配置位置**：防刷阈值在 `config/search.yaml`（`correction_*`）；请求体上限属于前端进程的传输层限制，用环境变量 `CORRECTION_MAX_BODY_BYTES`（`.env` 经 `docker-compose.yml` 透传，默认 2048 字节）。
    - **已接受的取舍**：全站总闸不区分来源，有人恶意刷满 30 次后一小时内其他访客的纠错也会被拒（TD-063）。
  - **性能修订（2026-12-30，Hotfix C，D17-P5）**：① 意图参考表（产品名/别名、品类、评价词、主题关键词、数据截止日）在 API 进程内缓存（`config/search.yaml` 的 `reference_cache_ttl_seconds`，默认 30s，0 关闭；全进程单飞重新加载，换词/改截止日最长延迟 30s 生效，TD-075）；② 向量补充召回前先释放数据库连接（回滚当前只读事务），等嵌入 Embedding 时不占连接池；③ 搜索接口返回前先结算并释放请求的连接，搜索日志改为响应后由后台任务写入：进程内缓冲（上限 `search_log_max_buffer` 默认 5000 条，满则丢弃并计数、记 warning），满 `search_log_flush_batch`（默认 200）条或距上次落库 ≥ `search_log_flush_interval_seconds`（默认 1s）时在后台合并成一次事务写入（每批 ≤ 200 条，`SET LOCAL synchronous_commit = off`；落库进行中其它请求不排队等锁）；应用启动的后台定时任务每隔该间隔把剩余缓冲落库（每次最多连续写 `search_log_flush_max_batches_per_tick` 默认 5 批，低流量下不依赖下一次搜索），停机时取消任务并尽量写完剩余批次（写库中途被取消会把本批放回缓冲重写，极端情况下可能重复少量日志）；写入失败整批丢弃并计入失败条数（warning 记 `failed_total`），进程异常退出时缓冲中日志可能丢失（TD-074）；④ 前端搜索页对接口结果做进程内 30s 缓存（`SEARCH_RESULT_CACHE_TTL_MS` 可覆盖、0 关闭，只缓存成功结果，键为查询词，同键并发单飞）；搜索接口本身不缓存响应；⑤ API 默认 8 个 uvicorn 进程（`API_WORKERS`），每进程连接池 `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` / `DB_POOL_TIMEOUT_SECONDS`（默认 8 / 8 / 5，取值在读取配置时校验），PostgreSQL `max_connections` 默认 200（`POSTGRES_MAX_CONNECTIONS`）；⑥ 改配置需重启对应进程生效；前端页面缓存/结果缓存最多条数与降级时长由 `PAGE_HTML_CACHE_MAX_ENTRIES` / `PAGE_HTML_CACHE_DEGRADED_TTL_MS` / `SSR_DATA_CACHE_MAX_ENTRIES` 配置。
- **GWT 验收结果**：GWT-1~7 已实现并在真库测试（`test_search_units.py` 25 项 + `test_public_search.py` 20 项，全量 **324 passed**）、dev 真容器 API/SSR 冒烟与 Chrome CDP 375/1280 无横向溢出检查验证；证据见 `docs/design-briefs/DR-034.md §15` 与 `docs/review-log.md`。PR #44 squash 合并 main `3fe1b18`，main 推送 CI（run `51972236381`）success。
- **已知边界**：① dev 产品 `aliases` 为空，当前“查竞品”实测命中的是产品名本身（H6 保留：别名数据录入后走同一匹配路径）；② 未单独跑搜索 k6 压测、③ Playwright 全链路 E2E 与纠错表单真实浏览器提交：均已在 M3 收口完成（k6 五场景达标、E2E 32 项通过、纠错 7 项代理测试，见 `docs/milestone-M3-closure.md`）；④ 新增 TD-059~TD-062，关闭 TD-048，TD-010 更新为已完成；一期未上线。

### 3.10 M3 收口独立复审问题处置（D17，2026-12-27 负责人批准“5 个问题按建议修掉”）

M3 收口对 PR #35 / #38 / #41 / #44 做了独立复审，合计 1 Blocker / 4 Major / 30 Minor（明细见 `docs/review-log.md`）。负责人批准按建议修复，拆成三个 hotfix PR，逐个走层 1 门禁（TDD + 独立复审 + PR CI）：

| 编号 | 问题（白话） | 修法 | 落点 |
|-|-|-|-|
| P1 | 纠错防刷能被绕过：服务采信请求方自填的转发头第一跳，换个假地址就是一份新额度；不带地址的人全部挤在“unknown”一个桶里 | 两级计数闸（全站总闸始终生效 + 按客户端闸默认关闭）；可信跳数决定是否采信转发头与采信哪一跳；计数键创建即带过期时间 | Hotfix A → D16 K6 修订 |
| P2 | 横幅“最近 7 天新增主题变化”不看该产品评论覆盖到哪天，数据早就断了仍写“暂无新增” | 以覆盖区间为前提：数据止于窗口前标记 `coverage_stale` 并说明止于哪天；窗口没被包住标记 `coverage_short` 并附“仅供参考”，前端显示“样本区间不足” | Hotfix A → D16 K4 修订 |
| P3 | “替代品流向”和“横向对照表”会把已下架、样本不足的产品当成候选 | 候选排除停用与样本不足的产品；对照表逐行标注不可比原因 | Hotfix B（已合并 main `8fc0d3a`，PR #48）→ D14 K2 修订 |
| P4 | 指标任务每天改写已发布簇的数字，而需求卡读的是发布时冻结的快照，两处可能对不上 | 指标任务只改写草稿簇；已发布簇的数字只在发布时进入快照 | Hotfix B（已合并 main `8fc0d3a`，PR #48）→ D15 修订 |
| P5 | 200 并发压测不达标（档案页、需求卡、搜索首屏、搜索接口均超阈值）：数据库连接池太小、等向量时占着连接、接口单进程、前端每次请求都现算页面 | 连接池可配置、等向量时释放连接、参考表进程内缓存、搜索日志后台写、接口多进程、档案/需求卡/搜索页加可配置页面缓存；修完重跑压测 | Hotfix C（已合并 main `713a7ad`，PR #49）→ D14 K6 / D15 K6 / D16 性能修订 |

**Hotfix A 的默认取值与取舍（阈值均为配置项，负责人可改；未经进一步确认前按此实现）**：全站总闸 30 次/小时；按客户端闸 5 次/10 分钟（默认关闭，可信跳数 0）；代理请求体上限 2048 字节；候选池记录内容上限 500 字；横幅“数据停滞” = 覆盖终点早于最近窗口起点，“覆盖不足” = 未停滞但覆盖起点晚于上一窗口起点或覆盖终点早于最近窗口终点，边界未知的那一侧不参与判定。**措辞定稿（2026-12-29 负责人确认，TD-071 已完成）**：覆盖不足时不再出现“暂无新增…仅供参考”的搭配——有新增项写“（该产品评论仅覆盖 X 至 Y，天数不足，以上变化仅供参考）”，无新增项写“该产品评论仅覆盖 X 至 Y，天数不足，暂无法判断最近 N 天是否有新增主题变化”。

**Hotfix B 实现（2026-12-29，分支 `hotfix/DR-032-profile-consistency`）**：P3 / P4 已按上表落地（独立审查 0 Blocker / 0 Major / 9 Minor，明细见 `docs/review-log.md`“Hotfix B 独立审查”）；PR #48 squash 合并 main `8fc0d3a`，main 推送 CI（run `52567936144`）success。新增 TD-073：已发布簇的分数冻结到下次发布（重新发布能力归 DR-043）。

**Hotfix C 实现（2026-12-30，分支 `hotfix/D17-performance`）**：P5 已按上表落地（D14 K6 修订、D15 K6 修订、D16 性能修订）；独立审查两轮（第 1 轮 0 Blocker / 5 Major / 4 Minor，第 2 轮 0 Blocker / 0 Major / 8 Minor，明细见 `docs/review-log.md`“Hotfix C 独立审查”）；后端新增 15 项测试（全量 390 passed，关键包分支覆盖率 89%），前端 `test:cache` 10 项与 Playwright E2E 31 passed；最终镜像上五场景 200 VU × 5 分钟复测全部达标、错误率 0%，并带响应体断言页面未降级（数字与证据见 `benchmarks/k6-m3.md §7`、`benchmarks/k6-m3-final-checks.txt`、`benchmarks/k6-m3-rerun.tsv`）；新增 TD-074（搜索日志进程内缓冲、定时落库与 `synchronous_commit=off` 的丢失边界）、TD-075（意图参考表 30s 进程内缓存）、TD-076（参考表单飞锁无超时 / reset 仅测试），TD-068 已完成、TD-069 更新；**PR #49 已合并 main `713a7ad`（squash），main 推送 CI（run 52712051685）success**；M3 收口验收记录见 `docs/milestone-M3-closure.md`；收口前补充复审 F1/F2 修复、覆盖率并发配置与验收记录随 PR #51 合并 main `6ba7032`（main 推送 CI run 52726576714 success）；**负责人 2026-12-30 确认 M3 收口，并确认接受 TD-077 替代处置口径（TD-077 关闭；M4 起独立审查逐条明细写入 `review-log.md`）**。

### 3.11 DR-041 鉴权口径（D18，2026-12-30 负责人确认“都按推荐来”）

- **K1 普通用户来源**：开放自注册 `POST /api/auth/register`（邮箱 + 密码 8–72 字节，role 固定 `user`，注册成功自动登录；唯一邮箱；一期无邮箱验证，登记 TD-078）。
- **K2 登录态接口与页面**：新增 `GET /api/auth/me`；新增 `/login`、`/register`、最小 `/admin` 壳（未登录跳 `/login?next=/admin`、普通用户 403 文案、管理员“后台功能建设中”+ 退出）；公开页面（首页/档案/需求卡/搜索）本期不改渲染与页头，登录入口与收藏按钮随 DR-042。
- **K3 Cookie 方案**：`dr_access`（Path=/，2h）+ `dr_refresh`（Path=/api/auth，7d），HttpOnly、SameSite=Lax、Secure=COOKIE_SECURE；认证请求经 Next 同源代理 `/api/auth/[action]`（来源/JSON/体积上限 `AUTH_MAX_BODY_BYTES` 默认 4096/严格 UTF-8 校验）。
- **K4 管理员初始化**：新增 CLI `python -m app.cli users ensure-admin`（复用 `resolve_operator_admin` 与 `.env` 的 `ADMIN_EMAIL`/`ADMIN_INIT_PASSWORD`，幂等；不在 API 启动自动创建；不打印密码）。
- **K5 审计日志**：`logs/audit.jsonl`（JSON Lines 仅追加；字段 `ts/event/result/user_id/role/method/path/reason/trace_id`；不含邮箱明文/密码/令牌/Cookie）；事件含 login_success/login_failure/login_locked/refresh_success/refresh_rejected/logout/register_success/admin_access_denied/account_delete_failure/account_delete_locked/account_deleted（缺 refresh Cookie 的刷新请求不写 refresh_rejected）；DR-045/DR-047 再评估 DB 审计表。
- **K6 锁定与刷新**：连续 5 次错误置 `locked_until=now+15min`（第 5 次 401，第 6 次起即使正确也 429 + `Retry-After`）；到期自动解锁清零；成功登录清零；刷新每次轮换（旧 session 立即 `revoked_at`，新 session 7 天滑动），旧令牌重放 401；不做全量会话撤销（服务层留 `revoke_user_sessions` 供后续复用）。
- **K7 访问令牌**：HS256 JWT（claims `sub/role/typ/iat/exp/jti`），refresh 为不透明随机串存 SHA-256；登出只撤销 refresh，access 最长 2h 仍有效（TD-079）；`/api/admin/*` 中间件每请求按 `sub` 查库校验 `is_active` 与 `role`（停用/降级即时拦截）。
- **K8 邮箱与密码规则**：邮箱 `strip().lower()`、格式校验、≤254 字节；密码 8–72 字节、拒绝控制字符/纯空白；bcrypt cost 12；未知邮箱/错误密码同一 401 文案；停用用户凭据正确 403 `account_disabled`。

### 3.12 DR-048 需求探针口径（D19，2027-01-02 负责人“按你推荐来”确认）

- **D19-1 数据源**：三模板 × 百度/360/搜狗/B 站公开免登录联想；不接抖音/微博/知乎登录态，不绕签名，不买搜索量。
- **D19-2 信号口径**：页面固定写“搜索意图覆盖，不是搜索量/市场规模”；只展示来源覆盖数/最好排名/窗口内出现天数/首末日期，不展示百分比/搜索量；`source_count=1` 只代表单源命中。
- **D19-3 清洗与排序**：规则清洗（可配置前缀/黑名单/长度/中文），`source_count → best_rank → days_seen → last_seen`；语义同义合并留二期（TD-095），禁止模型算指标。
- **D19-4 数据模型**：`demand_probe` 聚合表 + 原始 `suggest_term`；`first_seen` 跨窗口保留、`last_seen` 前进；旧行清理留 TD-097。
- **D19-5 页面与入口**：`/demand` Top 20、首页入口 + Top 3 预览、搜索空态/降级/无结果兜底；关注入口页面底部一次（复用反馈候选池），非每卡。
- **D19-6 每日接入**：并入 `collect_suggest`，不新增第 9 步；单源 partial/四源全挂 degraded；TaskRun trace_id + 异常 rollback；更新日志四源标签同源。
- **D19-7 关联证据**：pg_trgm 标题/一句话近似匹配已发布簇，作为“已有竞品抱怨 N 条”的展示入口，不参与指标；性能/语义边界见 TD-096。

---

## 4. 待确认假设（开发中发现即登记，不静默采用）

| 编号 | 假设 | 若不成立的影响 |
| --- | --- | --- |
| H1 | iTunes Search API 与评论 RSS 在开发期内保持现有结构与限流策略 | 采集器需改造，DR-012 返工 |
| H2 | 百度 `sugrec` 接口继续免鉴权可用 | 联想词维度缺失，不影响主链路 |
| H3 | bge-m3 CPU 形态单机吞吐可支撑日批 1 万条 | 需切 GPU profile，DR-013 延期 |
| H4 | 47 款产品的评论覆盖区间差异不影响"同品类横比"结论 | 竞品档案页需加更严格的样本提示，甚至缩减产品数 |
| H5 | 单机 10.25G 内存限额在 WSL 12G 下不触发 OOM | 需回调限额，DR-001 的 compose 与 design.md §2 同步改 |
| H6 | 产品的 `aliases` 字段足以支撑"查竞品"意图命中 | 需补别名库或引入模糊匹配，DR-034 调整 |
| H7 | DR-031 首页在 GWT-3 实测后追加了“前端每 worker 300s HTML 缓存 + 默认 4 workers + 关闭逐请求 gzip”（K2 仅明确页面级缓存预案）；两层缓存极端相位最多约 600s 陈旧（TD-050） | 若负责人不认可多 worker/关闭 gzip：回退后 200 VU×5m 在当前机器上 GWT-3 不达标（需另行调优或降并发目标）；若要求发布后 ≤300s 可见，DR-043 需同时实现两层缓存失效；已在设计简报 §9 与完成汇报披露 |

---

## 5. 验收红线（每个 PR 都要过）

1. 草稿态簇不出现在前台任何接口的返回里。
2. `env='backfill'` 的数据不计入"本次新增"。
3. 任何展示位置的评论文本 ≤60 字，且能点回来源。
4. 搜索无结果时返回兜底推荐，不返回空页或"无法理解"。
5. 指标数字只能来自 SQL，模型调用日志中不得出现指标计算。
6. `.env` 与任何密钥不入库、不入日志。