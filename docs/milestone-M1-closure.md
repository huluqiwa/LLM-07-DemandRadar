# M1 数据底座 · 里程碑收口验收记录（8.5）

> 记录时间：2026-12-24。范围：M1 全部功能点 DR-011 / DR-012 / DR-013（含 M0 遗留收口项）。
> 结论：**M1 已收口**（2026-12-24，负责人拍板后）——5 项收口条件全部达标：evidence **10500** ≥ 1 万、链接 10/10 可达、coverage 50/50 一致、嵌入覆盖 100%、benchmarks 已写入；技术债 25 条全部处置闭环（TD-015 负责人拍板接受自审；TD-016 已通过 PR #13 / #14 升级清零，Dependabot open 告警 0）。可进入 M2。

## 1. 功能点完成情况

| 功能点 | PR / squash | main 推送 CI | 审查 |
| --- | --- | --- | --- |
| DR-011 数据表与迁移 | PR #4 → `a743c92`（收尾 #5 `1198e0c`） | 绿 | 自审（TD-015） |
| DR-012 App Store 采集器 | PR #7 → `71cf0e9`（收尾 #8 `2db88f8`） | 绿（run 51386697942） | 自审（TD-015） |
| DR-013 清洗去重与证据入库（含嵌入） | PR #9 → `32ce41d`（收尾 #10 `0c5af6c`） | 绿（run 51391561228） | 自审（TD-015） |

## 2. M1 收口条件逐项核对（milestone.md M1）

| # | 收口条件 | 实测证据 | 判定 |
| --- | --- | --- | --- |
| 1 | 真实跑一次全量采集，`evidence` 行数 ≥ 1 万 | 第一轮 47 款全量：8600 + 1000 + 补采 150 = 9750（task_run #11~#14）。差 250 条后按负责人拍板，用 CLI `products add` 补 3 款同品类产品（不加代码）：夸克扫描王 6450447757 → `scan_pdf`、多抓鱼 1442757335 → `secondhand`、每日瑜伽 540679302 → `fitness_diet`；采集 task_run #16（750 条，success）→ normalize #17（created 750，0 skipped / 0 merged）→ embed #18（750 条，success）→ **`evidence` = 10500**（产品 50 款） | ✅ 达标 |
| 2 | 抽查 10 条能点回 App Store 原始评论 | 随机 10 条 `evidence.source_url` 用 `curl -L` 实测：**10/10 HTTP 200**（形如 `https://itunes.apple.com/cn/review?id=<track_id>&type=Purple%20Software`，落到该应用评论页，非单条直达——见 TD-017） | ✅ 达标（页级可达） |
| 3 | `coverage_start/end` 与手算一致 | SQL 对比 **50/50** 产品 `product.coverage_start/end` 与 `evidence.review_date` 的 min/max：**mismatches = 0**，无空 coverage；新增 3 款：夸克扫描王 2026-08-02 ~ 2026-12-22（250 条）、多抓鱼 2021-06-12 ~ 2026-12-02（250 条）、每日瑜伽 2025-07-01 ~ 2026-12-20（250 条）；抽看：链家 2026-02-03 ~ 2026-12-18（100 条）、猎聘 2026-03-10 ~ 2026-12-22（250 条）；全库 2021-06-12 ~ 2026-12-22 | ✅ 达标 |
| 4 | 嵌入覆盖率（有向量行占比）≥ 99%，剩余为明确待处理队列 | **10500 / 10500 = 100%**，待嵌入队列 0；`embed_pending` #15（8750 条，48 分 25 秒，3.0 条/秒，success）+ #18（750 条，5 分 08 秒，2.4 条/秒，success） | ✅ 达标 |
| 5 | 数据量、耗时写入 `benchmarks/` | `benchmarks/embedding-throughput.md`：4 次实测 + 期间 `docker stats`（3.02 GiB / 3.5 GiB，~15 核满载）+ 证据数据画像（均长 33 字、均分 2.87 星、1767 条摘要与正文不同） | ✅ 达标 |

## 3. 里程碑级验证（8.5.3，按「如涉及」）

| 验证项 | 是否涉及 | 结果 |
| --- | --- | --- |
| 后端全量测试 | 涉及 | `pytest -q` **74 passed**（本机需 docker postgres；ruff check / ruff format --check / mypy app 33 files 全绿） |
| 前端全量 | 不涉及（M1 未改前端） | 未跑（最近一次前端门禁在 DR-001 绿；本次 main CI 前端 job skipped 属预期） |
| AI 评估批次 | 不涉及（M1 未调 LLM） | — |
| 全栈 E2E | 不涉及（页面尚未开发，M3） | — |
| 性能压测 | 涉及数据底座吞吐 | 见 `benchmarks/embedding-throughput.md`；**吞吐比 design §2.1 经验值慢约 4 倍** → 新登记 TD-025 |
| 迁移 head 无漂移 | 涉及 | 容器内 `alembic current` = `0001 (head)`；`alembic check` → `No new upgrade operations detected.` |
| 服务健康 | 涉及 | `docker compose ps` 7 个容器全部 healthy（api/worker/scheduler/postgres/redis/embeddings/frontend） |
| 安全扫描 | 涉及 | main 密钥扫描（gitleaks）绿；TD-016 升级后 Dependabot open 告警 **0**（PR #13 后端 fastapi 0.168.4 / starlette 1.11.2 / pytest 9.2.0 / pytest-asyncio 1.5.0；PR #14 前端 next 16.5.3 / postcss 8.5.23 / eslint-config-next 16.5.3） |
| 文档一致性 | 涉及 | spec / design（§2.3、§2.4）/ milestone / handoff / README 与实现一致；`docs/benchmarks` 记录补齐 |

## 4. 技术债台账评审（25 条逐条）

| 编号 | 状态 | 处置 / 去向 | 复查时点 |
| --- | --- | --- | --- |
| TD-001 | 已延后 | B2 域名证书；层 3 前必须补 | 一期收口 |
| TD-002 | 已采纳 | DR-023 实现缺口分；上线满两周校准 | 一期交付后 2 周 |
| TD-003 | 已采纳（M1 已核对） | coverage 落库 47/47 正确；"样本区间不足"判定归 DR-023 | M2 收口 |
| TD-004 | 已延后 | 告警渠道 B3；DR-045 先落日志 | M4 收口 |
| TD-005 | 已采纳 | k6 安装与压测，M3 收口前完成 | M3 收口 |
| TD-006 | 已延后 | 实测分支保护未开启（API 404）；单开发靠纪律，层 3 前开启 | 层 3 前 |
| TD-007 | 已拒绝 | 单租户单人运营（ADR-10） | — |
| TD-008 | 已完成 | `benchmarks/embedding-throughput.md` 实测 1.5–3.01 条/秒（全量 48 分 25 秒） | — |
| TD-009 | 已延后 | B1 服务器规格；层 3 前关闭 | 一期收口 |
| TD-010 | 已采纳 | DR-034 三路并集补偿；不足再评估 zhparser | M3 收口 |
| TD-011 | 已延后 | 二期再评估重排序 | 二期启动 |
| TD-012 | 已延后 | 评论 730 天删除按 A5 执行；冷归档二期评估 | 二期启动 |
| TD-013 | 已完成 | CI 用 `--frozen` / `npm ci` | — |
| TD-014 | 已完成 | 峰值 3.02/3.5 GiB 稳定；维持 3.5G 限额 | — |
| TD-015 | 已完成 | **负责人 2026-12-24 拍板：接受自审**，并在 review-log / 本记录中留痕；独立审查条件（多 Agent）到位后再引入 | — |
| TD-016 | 已完成 | PR #13（后端 fastapi 0.168.4 / starlette 1.11.2 / pytest 9.2.0 / pytest-asyncio 1.5.0，`4e60fc7`）与 PR #14（前端 next 16.5.3 / postcss 8.5.23 / eslint-config-next 16.5.3，`c2515f8`）合并，main CI 绿，Dependabot open 告警 0；本地容器已重建 | — |
| TD-017 | 已延后 | `source_url` 落到评论页（TD-017 已在 DR-013 落 `source_url` 时确认 RSS 无法直达单条）；M2 前复查是否拼 review id 链接 | M2 收口 |
| TD-018 | 已采纳 | `refresh_products` 随 DR-045 / M4 排期 | M4 收口 |
| TD-019 | 已延后 | M1 全量实测 3/47 款第 1 页空 feed，重跑后 1 款恢复；保持现状；连续 3 天 >5% 失败则加"第 1 页空重试 1 次" | DR-045 / M4 收口 |
| TD-020 | 已采纳 | 目录变更审计随 DR-047 落表 | M4 收口 |
| TD-021 | 已延后 | M1 全量实测 0 skipped / 0 merged，重扫成本可忽略；量大再评估加 `normalized_at` | M2 收口 |
| TD-022 | 已延后 | author_hash 无盐；M2 前评估 HMAC + 密钥入 .env | M2 收口 |
| TD-023 | 已采纳 | 回填 env 标记随 DR-045 透传 | DR-045 / M4 |
| TD-024 | 已延后 | lang 固定 zh；M2 看主题未命中率时一起评估 | M2 收口 |
| TD-025（新） | 已采纳 | CPU 嵌入吞吐实测 1.5–3.01 条/秒，1.05 万条约 58 分钟（比经验值慢约 4 倍）；M2 收口前评估 GPU profile / TEI 批参数 / 接受夜跑窗口 | M2 收口 |

## 5. 未关闭项（均已关闭）

1. ~~证据条数 9750 < 1 万~~：**已关闭**——按负责人拍板补 3 款产品（夸克扫描王 / 多抓鱼 / 每日瑜伽），`evidence` = 10500，50 款产品。
2. ~~嵌入覆盖率~~：**已关闭**——10500/10500 = 100%，task_run #15 / #18 success。
3. ~~TD-015 独立审查~~：**已关闭**——负责人拍板接受自审并留痕。
4. ~~TD-016 依赖大版本升级~~：**已关闭**——PR #13 / #14 合并，main CI 绿，Dependabot open 0。
5. （非阻塞提示）`campus-elf-test-*` 4 个容器仍在跑（约 0.6G），与本项目并存未触发 OOM；开发时建议停掉。

## 6. 结论

**M1 已收口**（2026-12-24）：5 项收口条件全部达标；技术债 25 条全部有处置（已完成 / 已采纳进排期 / 已延后并写明复查时点 / 已拒绝），无未关闭 Major。**允许进入 M2**，第一个功能点是 DR-021 主题归类（设计简报先行）。
