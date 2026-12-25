# 设计简报 · M2 收口审核工具（最小发布 + 反证填写）

> 状态：待负责人确认（2026-12-26）。本功能点属高风险（簇发布状态机），确认前不写代码。
> 边界说明：本点只做 **M2 收口所需的最小命令行工具**，不是完整 DR-043 后台审核发布；正式后台页面、鉴权与 HTTP 接口仍留给 M4 DR-043。

## 1. 目标与验收

### 1.1 背景

M2 收口要求「至少 30 个已发布簇（人工审核过）」与「至少 10 个簇有反证内容」。当前 dev 库：

- `cluster` 4711 行，全部 `draft`，`published` 0；
- 满足发布门槛（证据 ≥5 条且覆盖产品 ≥3 款）的簇 19 个；
- `counter_evidence` 字段已存在（见 design §3.2 DDL）但全部为空，CLI 无填写入口；
- `app_user` 0 行（尚未做 DR-041 鉴权初始化）；
- `cluster_version` 存在且为空，表结构可直接用。

负责人已确认：
- 合并清单 11 组（把达标簇 19 → 30）；
- 12 条反证草稿文字（门槛 ≥10）；
- 补一个「最小发布命令」，只发布确认过的簇，必须记录发布人与时间，发布前再校验达标条件。

### 1.2 本点范围

1. 新增 CLI `clusters set-counter-evidence <cluster_id> --text "..."`：填写/更新草稿簇的反证。
2. 新增 CLI `clusters publish <cluster_id> [<cluster_id> ...] [--dry-run] [--json]`：只接受显式列出的簇 ID，批量校验全通过才一次性发布，写 `cluster_version` 快照与发布人/时间。
3. 复用现有表（`cluster`、`cluster_version`、`app_user`、`task_run`），**不新增表、不新增迁移**。
4. 后续人工执行：按已确认的 11 组合并 → 重算簇指标 → 写入 12 条反证 → 发布 30 个簇 → 验证。

### 1.3 验收标准（可判定）

- **AC-1（发布门禁）**：`Given` 簇证据 4 条或覆盖产品 2 款（或更少），`When` 执行 publish，`Then` 退出码 2、中文错误指明缺什么（如"证据不足 5 条（当前 4 条）"），簇保持 `draft`，不写 `cluster_version`，不写 `published_at/published_by`。
- **AC-2（发布成功）**：`Given` 簇为 `draft` 且证据 ≥5、产品 ≥3，`When` publish，`Then` 同事务内：`status='published'`、`version=旧版本+1`、`published_at` 与 `published_by` 写入、`updated_at` 更新、插入 1 行 `cluster_version`（同版本号；snapshot 含整行关键字段与 `counter_evidence`）；`list_published_clusters` 立即能查到该簇。
- **AC-3（批量原子性）**：`Given` 传入多个 ID，其中一个不满足门禁或状态非法，`When` 执行 publish，`Then` 所有簇都不变更（整批回滚），返回失败列表与原因；全合法时全部成功。
- **AC-4（最小状态机）**：本工具只允许 `draft → published`。对 `published`、`archived` 或不存在 ID 执行 publish 一律退出码 2 且不改库。`published → draft`、归档等其余转移不实现，留 DR-043。
- **AC-5（反证填写）**：`set-counter-evidence` 仅允许 `draft` 簇；文本去首尾空白后非空、长度 ≤200 字符、不含控制字符；同值重复写幂等；写入成功记 1 条 `task_run`（`cluster_counter_evidence`，记录 cluster_id、操作人邮箱与文本哈希，不重复存全文）。对 `published`/`archived` 簇填写退出码 2 并提示留给 DR-043 重新发布流程。
- **AC-6（操作人）**：操作人固定取 `.env` 的 `ADMIN_EMAIL`，必须是 `app_user` 中启用状态的 `admin`；若库中尚无该账号，用 `.env` 的 `ADMIN_INIT_PASSWORD` 以 bcrypt cost 12 创建一次；邮箱或初始密码缺失时命令退出码 1 并明确提示缺哪个键。不得把密码写入日志、错误信息或 Git。
- **AC-7（dry-run）**：`publish --dry-run` 只做全部门禁与状态校验，输出每个 ID 的通过/失败原因，不写库、不建管理员账号。
- **AC-8（真实数据执行，收尾时验收）**：11 组合并后达标簇 =30；写入 12 条反证后其中 ≥10 条非空；发布后 `status='published'` =30、`cluster_version` 30 行且发布人/时间齐全；`list_published_clusters` 返回 30 条；无其余簇被误发布。

### 1.4 不在本点范围

- 不做 HTTP 接口、JWT 登录、后台页面（DR-041 / DR-043）。
- 不实现发布后重新编辑再发布、撤回草稿、归档（DR-043）。
- 不改 `list_published_clusters` 读取逻辑（仍读 `cluster` 表；GWT-3 双态读快照留 DR-043/前台功能）。
- 不改合并/拆分、不改指标算法、不调用模型。

## 2. 当前数据与已确认清单

### 2.1 合并清单（11 组，目标 19 + 11 = 30 个达标簇）

格式：`A ← B` 表示保留 A、把 B 并入 A（`clusters merge B A`）。

| 组 | 合并 | 品类 · 主题 | 合并后证据/产品 |
| --- | --- | --- | --- |
| 1 | 18 ← 53 | 记账 · ads_wall | 8 / 3 |
| 2 | 94 ← 12 | 记账 · ads_wall | 7 / 3 |
| 3 | 88 ← 41 | 记账 · ads_wall | 6 / 3 |
| 4 | 1947 ← 2009 | 健身 · ads_wall | 16 / 3 |
| 5 | 2022 ← 1895 | 健身 · ads_wall | 15 / 3 |
| 6 | 2045 ← 1917 | 健身 · ads_wall | 7 / 3 |
| 7 | 2073 ← 1978 | 健身 · ads_wall | 7 / 4 |
| 8 | 3332 ← 3471 | 招聘 · generic_rant | 7 / 4 |
| 9 | 3357 ← 3316 | 招聘 · generic_rant | 10 / 3 |
| 10 | 4081 ← 3880 | 租房 · generic_rant | 18 / 4 |
| 11 | 4213 ← 3971 | 租房 · generic_rant | 6 / 3 |

注：合并会清空涉及簇的 `one_liner`；合并完成后必须重跑 `metrics compute` 刷新簇统计与分数（命令顺序见 §4.4）。

### 2.2 反证草稿（12 条，负责人已确认文字）

按目标簇 ID 写入（其中 18 为合并后保留簇）：

| 簇 | 草稿 |
| --- | --- |
| 32 | 有用户说“没有广告”（证据 316），也有用户说“广告有点烦，不过都能理解”（337）。 |
| 9 | 有用户说“实用，就是广告多”（23）；买了会员后表示“希望以后别弹广告”（257）。 |
| 17 | 有用户说“广告有点多，其他都很好”（9634）。 |
| 1 | 有用户说“挺好的，就是广告太多”（300），仍给了 5 星。 |
| 1946 | 同批健身产品里，薄荷健康、悦动圈、Keep 分别有 53、13、8 条高星评价。 |
| 2502 | 同批二手平台有“很好的交易平台”（5998）、“服务特别好”（6083）等高星好评。 |
| 2518 | 有用户说转转“上门回收服务没得说，点赞”（6059），更像个别交易纠纷。 |
| 3299 | 同批招聘产品有“这个平台方便好用，信息发布广而快”（7804）、“方便实用不踩坑”（9722）。 |
| 2760 | 同批网盘有“很多功能都挺不错的”（7301）、“很方便呀 页面简洁”（7555）。 |
| 3867 | 同批租房产品有“方便实用”（8752）、“找房间很方便”（9016）。 |
| 639 | 同批笔记产品有“很好用，非常推荐的软件”（1759）、“使用感不错”（1505）。 |
| 18（合并后） | 有用户说“虽然有广告，但是也能接受”（9671）。 |

## 3. 候选方案

### 3.1 发布能力放在哪

| 方案 | 做法 | 优点 | 缺点/成本 | 风险 | 结论 |
| --- | --- | --- | --- | --- | --- |
| A 最小 CLI 服务（推荐） | 在 `services/cluster_review.py` 实现发布/反证服务，`cli.py` 加命令；复用现有表与 `cluster_version` | 改动小、可测试、逻辑留给 DR-043 复用；无鉴权/前端依赖 | 仅命令行，无页面 | 中（状态机与操作人需严格校验） | 采用 |
| B 直接做后台 HTTP + JWT | 实现 DR-041/DR-043 全套接口与页面 | 一步到位 | 远超 M2 收口，工期大，依赖未做 | 高 | 不采用（留 M4） |
| C 一次性 SQL/脚本 | 手写 SQL 改状态并插快照 | 最快 | 无门禁校验、无测试、审计弱、易误操作 | 极高 | 拒绝 |

### 3.2 操作人如何记录（`published_by` 外键指向 `app_user`）

| 方案 | 做法 | 优点 | 缺点/成本 | 结论 |
| --- | --- | --- | --- | --- |
| A 从 `.env` 引导管理员（推荐） | 取 `ADMIN_EMAIL`；若 `app_user` 无该启用管理员，用 `ADMIN_INIT_PASSWORD` bcrypt cost 12 建一次；记录其 id | 真正满足"记录发布人"外键；DR-041 可直接复用；当前库 0 用户也能继续 | 需在 backend 依赖加 `bcrypt`（DR-041 本来也要用）；初始化写一次库 | 采用 |
| B 文本操作人 + `published_by=NULL` | 只用 `--operator` 字符串写进 snapshot 和日志 | 不加依赖 | 外键为空，后续要迁移数据；不符合表设计意图 | 不采用 |

说明：初始管理员创建只发生在服务层，不提供登录/JWT/改密接口，不做找回密码；不会把密码打印或入库明文。

### 3.3 发布批量方式

| 方案 | 做法 | 优点 | 缺点 | 结论 |
| --- | --- | --- | --- | --- |
| A 显式 ID 列表 + 整批事务（推荐） | `clusters publish <id...>` 一次传入确认过的 30 个 ID；任一失败全回滚；支持 `--dry-run` | "只发布确认过的簇"；避免半成功；一条命令可复核 | 需一次传齐 ID | 采用 |
| B 只支持单簇逐条发布 | 逐条命令 | 简单 | 30 次操作易漏；失败中途留下部分发布 | 不采用 |
| C 按状态/分档批量选 | `--all-eligible` 自动选 | 省输入 | 可能发布未人工确认的簇，违背要求 | 拒绝 |

## 4. 口径与实现设计

### 4.1 配置（`config/cluster.yaml` + `pipeline/cluster_config.py`）

新增键（不放代码硬编码）：

```yaml
# M2 收口最小审核工具
publish_min_evidence: 5
publish_min_products: 3
publish_batch_max: 100
counter_evidence_max_chars: 200
```

### 4.2 操作人解析（`resolve_operator_admin`）

1. 读 `settings.admin_email`、`settings.admin_init_password`；任一为空 → `RuntimeError`（提示键名，不提示值）。
2. 查 `app_user`：`email = admin_email` 且 `role='admin'` 且 `is_active=true`。
3. 不存在同邮箱 → 用 `bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12))` 创建管理员（`role='admin'`, `is_active=true`）。
4. 存在但被停用/非 admin → 抛业务错误（退出码 2），不自动提权。
5. 返回 `admin.id` 并写入 `published_by`；邮箱可写入 task_run 审计明细，密码永不写入任何输出/日志。

### 4.3 发布逻辑（`publish_clusters(session, cluster_ids, *, dry_run=False)`）

1. 去重并保持输入顺序；`len(ids) > publish_batch_max` 直接拒绝（退出码 2）。
2. 查询 `Cluster` 以及真实成员计数：`count(cluster_evidence)` 与 `count(distinct evidence.product_id)`，不信任可能过期的缓存列。
3. 对每个 ID 校验：
   - 不存在 → 失败"簇不存在"；
   - `status != 'draft'` → 失败"仅 draft 可发布，当前状态为 X"（AC-4）；
   - 真实证据 < `publish_min_evidence` → 失败"证据不足 5 条（当前 N 条）"；
   - 真实产品 < `publish_min_products` → 失败"覆盖产品不足 3 款（当前 N 款）"。
4. 任一失败：不写库，返回失败明细，CLI 退出码 2。
5. 全部通过：
   - `dry_run=True`：只返回将发布的 ID/新版本号，不建管理员、不写库。
   - `dry_run=False`：在单个事务内，对每个簇 `version += 1`、`status='published'`、`published_at=now(UTC)`、`published_by=operator_id`、`updated_at=now(UTC)`；生成 snapshot JSON（整行关键字段 + `counter_evidence` + `evidence_count`/`product_count` 真实值 + 成员证据 ID 列表可选）插入 `cluster_version(cluster_id, version, snapshot, published_by, published_at)`；提交。异常回滚整批。
6. 返回值 dataclass：`published`（id, version 列表）、`blocked`（id, reason 列表）、`dry_run`。

Snapshot 字段（JSONB，日期/Decimal 显式转字符串，避免序列化失败）：
`id,title,one_liner,category_id,theme_id,scene_tags,audience_tags,counter_evidence,status,version,gap_score,signal_level,trend,evidence_count,product_count,coverage_start,coverage_end,published_at,published_by`。

### 4.4 反证逻辑（`set_counter_evidence(session, cluster_id, text)`）

1. 查簇；不存在 → 退出码 2。
2. 仅 `status='draft'` 允许；否则报"已发布簇反证修改留 DR-043 重新发布流程"。
3. 清洗：`strip()`；拒绝空串、长度 > `counter_evidence_max_chars`、含 `\x00-\x1f`/DEL 控制字符；允许中文标点与括号内证据编号。
4. 写入 `cluster.counter_evidence`；**不改 `updated_at`**（避免排行第三关键字被人工文字编辑扰动；与 DR-023 指标回写口径一致）；提交。
5. 记 `task_run(task_name='cluster_counter_evidence', source='manual_cli', status='success', added_count=1, error_message=json.dumps({"cluster_id":..,"operator_email":..,"text_sha256":..}))`；仅记录哈希与长度，不重复存全文。
6. 返回 cluster_id、字数、是否与旧值相同。

### 4.5 CLI 接口（`backend/app/cli.py` 的 `clusters` 子命令组）

```text
python -m app.cli clusters set-counter-evidence <cluster_id> --text "..."
python -m app.cli clusters publish <id> [<id> ...] [--dry-run] [--json]
```

- 成功：退出码 0，默认打印简短中文摘要；`--json` 打印结构化摘要。
- 业务校验失败/门禁失败/状态非法：退出码 2，stderr 中文错误。
- 环境/数据库/写入异常：退出码 1，stderr 中文错误；不泄露密码/连接串。
- 共用实现放 `backend/app/services/cluster_review.py`，后续 DR-043 HTTP 路由可直接复用，禁止把门槛写死在 CLI。

### 4.6 收口执行顺序（负责人确认简报后按此执行，不在本点代码里自动跑）

1. 合并 11 组（已确认清单，使用现有 `clusters merge <source> <target>`）。
2. `metrics compute --json` 刷新 30 个达标簇的指标（以及其余草稿簇）。
3. 逐条 `clusters set-counter-evidence` 写入 12 条已确认反证。
4. `clusters publish <30个ID> --dry-run --json` 人工核对全部通过。
5. `clusters publish <30个ID> --json` 正式发布（一次事务）。
6. 验证 SQL：`published=30`、`cluster_version=30`、有反证簇 `>=10`、`list_published_clusters` 返回 30、无其他簇状态变化。

## 5. 实现顺序（数据 → 接口 → 界面）

1. **数据/配置**：`config/cluster.yaml` 新增 4 个键；`cluster_config.py` 校验（正整数、上下界）；依赖加 `bcrypt` 并更新 `uv.lock`（验证 `uv sync --frozen` 一致）。
2. **服务**：`services/cluster_review.py`（`resolve_operator_admin`、`validate_cluster_for_publish`、`publish_clusters`、`set_counter_evidence`、错误类型）。
3. **接口/CLI**：`cli.py` 新增两个子命令与退出码处理。
4. **测试**：TDD 红→绿→重构，先写失败测试再实现。
5. **真实数据收口执行**：按 §4.6 执行并留存结果到 `docs/milestone-M2-closure.md`。

无界面改动。

## 6. 测试策略

- **单元测试**：配置读取与非法值（缺键/非正数/上限）；反证清洗与长度/控制字符校验（参数化）；发布门禁纯校验逻辑（不足证据/不足产品/非 draft/不存在）；snapshot 序列化含中文反证、日期、Decimal。
- **集成测试（真实测试库）**：
  - AC-1：4 条证据或 2 个产品的簇发布失败、退出码 2、状态/版本/快照均不变。
  - AC-2：达标草稿发布成功，version=1、`cluster_version` 1 行、发布人和发布时间非空、`list_published_clusters` 立刻可见。
  - AC-3：一批中混入一个不达标簇 → 整批回滚，达标的也没变。
  - AC-4：对已发布/归档簇再发布失败；不存在的 ID 失败。
  - AC-5：反证写入草稿成功；空/超长/控制字符拒绝；已发布簇拒绝；重复写幂等；task_run 审计生成。
  - AC-6：无管理员时按 `.env` 创建 bcrypt cost 12 管理员（校验哈希可验证、明文不落库）；已停用/非 admin 账号拒绝；缺 key 报错不含值。
  - AC-7：dry-run 不写任何表（cluster/cluster_version/app_user 均无变化）。
  - 跨链路场景：小规模造数走「合并 → metrics compute → 反证 → 发布 → 前台查询」验证业务结果正确；测试结束清库。
  - 安全断言：日志/异常不含密码/连接串；不调用 LLM（mock `create_llm_client` 抛错）；不写 `logs/llm_calls.jsonl`。
- **真实数据冒烟（收口执行）**：按 §4.6 产出 30 个已发布簇、12 条反证、快照数、验证 SQL；结果写 `docs/milestone-M2-closure.md`。

## 7. 预判技术债（实现后登记，编号顺延 TD-044 起）

| 预判 TD | 问题 | 白话影响 | 去向 |
| --- | --- | --- | --- |
| TD-044 | 最小发布仅 CLI，无 HTTP/页面与角色鉴权（管理员来自 `.env` 引导） | 现阶段只有本机能发布，不能交给运营网页操作 | DR-043 / DR-041 |
| TD-045 | 前台查询仍读 `cluster` 表，不读 `cluster_version` 快照（双态隔离未在展示层生效） | 如果以后发布后直接改库，前台会立即变化；本点只允许 draft 改反证、发布后拒绝改，暂无入口但结构未隔离 | DR-043 / DR-031~033 |
| TD-046 | 反证编辑审计写 `task_run` 而非独立只追加审计表 | 审计与任务记录混在一起，长期查询不如专用表清晰 | DR-045 / 二期审计表 |
| TD-047 | 本工具不实现 `published→draft`、归档、重新发布 | 发布后改内容/下架需等 DR-043 | DR-043 |

## 8. 待负责人确认（K1–K6，均附推荐值与影响）

| 编号 | 事项 | 推荐值 | 影响 |
| --- | --- | --- | --- |
| K1 | 是否按「只做最小 CLI、不做完整 DR-043」推进 | 是 | 控制 M2 收口工作量；后台发布页面与鉴权留 M4；不冒充 DR-043 完成 |
| K2 | 操作人账号怎么来 | 读 `.env` 的 `ADMIN_EMAIL`，没有则用 `ADMIN_INIT_PASSWORD` bcrypt cost 12 建一次 | 能真实记录 `published_by` 外键并让 DR-041 复用；需新增 `bcrypt` 依赖；若不同意，现在库无管理员将无法发布 |
| K3 | 反证命令范围 | 仅 `draft` 可写，长度 ≤200，已发布簇拒绝 | 防止发布后偷改草稿字段；改已发布簇需等 DR-043 重新发布 |
| K4 | 发布批量方式 | 显式 ID 列表 + 整批事务 + `--dry-run` | 保证只发布你确认过的簇，失败不半途留脏数据 |
| K5 | 审计方式 | 发布写 `cluster_version`（发布人/时间）；反证写 `task_run`（操作人、哈希），不新增表/迁移 | 当前够追溯，不扩大迁移风险；后续再补独立审计表（TD-046） |
| K6 | 收口执行顺序 | 合并 11 组 → `metrics compute` → 写 12 条反证 → dry-run → 发布 30 个 | 保证发布门槛用合并后的真实统计；需你确认简报后我才执行这些写库操作 |

## 9. 实现结果回填（2026-12-26 完成）

### 9.1 代码与测试

- 新增：`backend/app/services/cluster_review.py`（审核服务，含反证清洗、发布门禁、`cluster_version` 快照、管理员引导、整批发布）、`backend/tests/test_cluster_review_units.py`（18 个单元用例）、`backend/tests/test_cluster_review.py`（9 个真实测试库 / 业务场景 / CLI 用例）。
- 修改：`backend/app/cli.py`（新增 `clusters set-counter-evidence` 与 `clusters publish [--dry-run] [--json]`）、`config/cluster.yaml` 与 `backend/app/pipeline/cluster_config.py`（4 个配置键：发布门禁 5/3、批次上限 100、反证长度上限 200）、`backend/pyproject.toml` + `backend/uv.lock`（新增 `bcrypt==4.2.1`）、`backend/tests/test_clustering_units.py`（配置夹具补 4 键）。
- 测试：本地门禁 `ruff check`、`ruff format --check`、`mypy app` 全绿；`uv run pytest -q` **226 passed**（新增 27：单元 18 + 真库集成 / 业务场景 / CLI 9，覆盖 AC-1~AC-7、管理员引导、无 LLM 调用、不泄密）。提交拆为两个原子 commit：`7f54af9 build(deps): add bcrypt for admin bootstrap`、`572c8e8 feat(cluster): add minimal publish and counter-evidence review CLI`。
- 审查与 CI：实现者自审（TD-015，负责人已批准自审代替独立子 agent）1 轮，0 Blocker / 0 Major / 0 Minor；PR #30 checks 全绿（变更范围识别 / 密钥扫描 / 后端门禁 pass，前端 skipping 属预期），squash 合并 `fd41662`；main 推送 CI run `51831753813` success。

### 9.2 真实收口执行（dev 库）

1. 合并 11 组全部 exit=0、`deduplicated_evidence=0`，11 个 source 归档，达标簇 19 → 30：`53→18（8/3）`、`12→94（7/3）`、`41→88（6/3）`、`2009→1947（16/3）`、`1895→2022（15/3）`、`1917→2045（7/3）`、`1978→2073（7/4）`、`3471→3332（7/4）`、`3316→3357（10/3）`、`3880→4081（18/4）`、`3971→4213（6/3）`。
2. `metrics compute --json`（task_run #28，success）：`data_cutoff=2026-12-22`、`snapshots_upserted=4751`（global 1 / product 50 / cluster 4700）、`skipped_archived=11`、`max_gap_score=57.73`、`grade_counts={极高:0, 高:62, 中:39, 低:321, 观察:4278}`；`snapshot` 表总 4762 行（另含 11 条归档簇旧快照，见偏差 2）。
3. 12 条反证全部 exit=0（task_run #29–#40，簇 32、9、17、1、1946、2502、2518、3299、2760、3867、639、18）；首次按 `.env` 引导创建 1 个启用 admin。
4. `clusters publish` dry-run：requested=30 / ready=30 / blocked=0；正式发布：published=30 / blocked=0，`cluster_version` 30 行（11 个合并目标 version=2、其余 19 个 v1）。
5. 复核：`cluster` 4711 = draft 4670 + published 30 + archived 11；已发布簇非空反证 12、发布人/时间缺失 0；版本快照与 cluster 状态/version/published_* 不一致 0；`list_published_clusters` 返回 30 且 ID 与确认清单完全一致。

### 9.3 与简报的偏差 / 教训

1. **实现修复**：服务在 blocked / dry-run 路径原用 `rollback()` 导致同会话对象过期，改为 `commit()` 释放锁且保持对象可用；mypy 分支变量重名、ruff import 排序、测试中合并后产品数期望改为 4 已一并修正。
2. **快照旧行残留**：`metrics compute` 只 upsert 活跃簇 4700 行并跳过归档 11 个，但表内保留归档簇旧快照 11 条（总 4762）；已按 TD-041 记录，不在本批清理。
3. **一句话候选**：合并会清空旧 `one_liner`，30 个已发布簇中仅 2 个已有候选；按 TD-034 留 DR-043 / 批处理补跑，不阻塞 M2 收口条件。
4. **范围**：按 K1 只做最小 CLI，无 HTTP / 页面 / 角色鉴权；已登记 TD-044~TD-047，正式后台审核发布仍归 DR-043 / DR-041。

### 9.4 最终登记技术债

TD-044（最小 CLI 无 HTTP/鉴权→DR-043/DR-041）、TD-045（前台读 `cluster` 表不读 `cluster_version`→DR-043/DR-031~033）、TD-046（反证审计写 `task_run` 非独立审计表→DR-045/二期）、TD-047（不实现 `published→draft`、归档、重新发布→DR-043）。完整处置表见 `docs/tech-debt.md`（47 条）。
