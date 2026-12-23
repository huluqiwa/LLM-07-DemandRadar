# tech-debt.md — 技术债台账

> 每条必须有处置状态与去向，不得只记录不闭环。里程碑收口（8.5）时逐条过。
> 状态：`已采纳`（落到具体功能点/验收编号）/ `已延后`（写复查时点）/ `已拒绝`（写理由）/ `已完成`（附 commit 或验证证据）。

| 编号 | 问题 | 影响（白话） | 状态 | 去向 / 目标里程碑 | 复查时点 |
| --- | --- | --- | --- | --- | --- |
| TD-001 | 本期无域名与 HTTPS，部署为内网/IP 直连，`COOKIE_SECURE=false` | 后台登录的 Cookie 与令牌在局域网内明文传输，被人抓包即可冒用会话 | 已延后 | B2，层 3 发布前必须补齐；补偿措施见 design.md §8 | 一期收口 |
| TD-002 | 缺口分公式为经验值，未经真实日志校准 | 榜单排序可能与产品经理的直觉不一致，出现"明显该排前面却没排上" | 已采纳 | DR-023 实现，上线满两周后校准（D5） | 一期交付后 2 周 |
| TD-003 | App Store 评论 RSS 每 App 仅约 250 条，覆盖 18–1916 天不等 | "近 30 日"在不同产品间不可比，跨产品榜单可能被覆盖区间长的产品主导 | 已采纳（M1 实测：47/47 产品 `coverage_start/end` 与 `evidence` 实际 min/max 一致，0 偏差） | DR-012 已写 `coverage_start/end`；DR-023 加"样本区间不足"判定 | DR-023 / M2 收口 |
| TD-004 | 告警渠道未定（B3） | 采集连续失败时只有日志与看板标红，夜里挂了没人知道，白天才发现数据没更新 | 已延后 | DR-045 先落日志，渠道定后补推送 | M4 收口 |
| TD-005 | k6 未安装 | 性能里程碑无法立刻压测，只能等装完 | 已采纳 | M3 收口前安装并出报告 | M3 收口 |
| TD-006 | 分支保护与 required checks 是否可用未确认（依赖远端仓库类型） | 若平台不支持，"禁止直推 main"只能靠纪律，存在误推风险 | 已延后（M1 收口实测：GitHub 分支保护未开启，API 返回 404；单开发阶段靠纪律禁直推 main，已在 handoff 明示） | 多人协作或层 3 发布前开启分支保护，required checks 只挂必跑 job（密钥扫描/变更范围识别） | 层 3 前 |
| TD-007 | 后台仅 admin 单角色，不做权限配置化 | 将来多人运营时需要改代码加角色 | 已拒绝 | 单租户单人运营，收益不足；ADR-10 | — |
| TD-008 | 嵌入服务为 CPU 形态，吞吐未实测 | 若日批超过 60 分钟会挤压采集窗口 | 已完成 | 实测写入 `benchmarks/embedding-throughput.md`：1.5–3.01 条/秒，1.05 万条约 58 分钟；吞吐差距另立 TD-025 | — |
| TD-009 | 服务器与部署目标未定（B1） | 一期只能在内网跑，无法对外交付 | 已延后 | 层 3 前关闭 | 一期收口 |
| TD-010 | `pg_trgm` 对中文短词（2 字）召回偏弱 | 搜"广告"这类短词可能漏掉部分证据 | 已采纳 | DR-034 用"关键词 ILIKE + trgm + 向量"三路并集补偿；仍不足再评估 `zhparser` | M3 收口 |
| TD-011 | 未引入重排序模型，仅规则排序 | Top 3 证据可能不是"最硬"的三条 | 已延后 | 二期评估；首版 50 条候选内规则足够 | 二期启动 |
| TD-012 | 评论原文 730 天后硬删除，无归档 | 老簇的证据链会出现"证据已过期"，历史对照能力下降 | 已延后 | 二期评估冷归档；一期按 A5 执行 | 二期启动 |
| TD-013 | `uv.lock` 与 `package-lock.json` 已入库，但 CI 用 `uv sync` / `npm install`（非 `--frozen` / `npm ci`），锁文件可被静默改写 | 本地与 CI 装到的依赖版本可能不一致，出现"我这能跑、CI 不能跑" | 已完成 | DR-011 PR：CI 改 `uv sync --frozen --dev` + `npm ci`，Dockerfile 改 `uv sync --frozen` | — |
| TD-014 | embeddings 容器硬限上调到 3.5G（实测常驻 3.23G），CPU 形态吞吐未压测 | 该服务是内存第一大户，若再涨 0.3G 就撞 WSL 12G 上限；日批耗时未知 | 已完成 | 实测写入 `benchmarks/embedding-throughput.md`：运行中峰值 3.02 GiB / 3.5 GiB，稳定未 OOM；维持 3.5G 限额 | — |
| TD-015 | DR-001 起各功能点均未开独立子 Agent 审查，仅为实现者自审（主 Agent 无法另起独立审查上下文） | 自己写的自己审，容易漏掉同类问题 | 已完成 | 负责人 2026-12-24 拍板接受自审并在 `review-log.md` / `docs/milestone-M1-closure.md` 留痕；后续引入独立审查工具或多人协作时恢复独立审查 | — |
| TD-016 | 依赖安全告警（starlette / pytest / postcss） | 旧版依赖含已知漏洞 | 已完成 | 负责人 2026-12-24 批准升级：PR #13 后端 fastapi 0.168.4 + starlette 1.11.2 + pytest 9.2.0 + pytest-asyncio 1.5.0；PR #14 前端 next 16.5.3 + postcss 8.5.23 + eslint-config-next 16.5.3（eslint 配置改扁平直引）；main CI 绿，Dependabot open 0 | — |
| TD-017 | App Store RSS 的 `link` 只到应用评论页，不精确到单条评论 | `evidence.source_url` 只能指到应用评论页，用户点开不能直达那条原声，溯源体验打折 | 已延后 | DR-013 落 `source_url` 时评估用 review id 拼链接是否可直达；M2 前复查 | M2 收口 |
| TD-018 | `refresh_products`（每日用 iTunes lookup 复查评分/版本）未实现 | `avg_rating` / `rating_count` 停在种子快照（2026-12-15），档案页头信息会越来越旧 | 已采纳 | 随 DR-045（任务监控）或 M4 排期补一个 `refresh_products` 任务 | M4 收口 |
| TD-019 | iTunes 评论 RSS 为非官方接口，实测会出现 HTTP 200 + 空 feed（疑似限流，隔几分钟可能自行恢复） | 个别产品当天可能采不到，只能留旧数据并标 degraded/partial | 已延后（M1 全量 47 款实测：3 款第 1 页空 feed，重跑后 1 款恢复、2 款仍空，全部为 partial 非 failed；判定为可接受的偶发，保持现状） | 若连续 3 天仍 >5% 产品失败，则在 `AppStoreReviewSource` 加"第 1 页空间隔 5s 重试 1 次"；DR-045 单产品补跑可兜底 | DR-045 / M4 收口 |
| TD-020 | 采集目录变更（CLI `products add/disable/enable`）只写结构化日志，未落审计表 | 查不到"谁在什么时候改了采集目录"（design.md §3.2 要求每次变更写审计） | 已采纳 | 与 DR-047（后台采集目录管理）一起落审计表 | M4 收口 |
| TD-021 | `normalize_pending` 的待办集合靠 `raw_review LEFT JOIN evidence ON (product_id, source_ref)` 判定：坏 payload（缺时间/正文）与已被 `dedup_hash` 合并掉的重复行不会被消费，每次 normalize 都会被重扫（计 skipped / merged） | 每次 normalize 多扫少量无效行；任务摘要里 scanned 会包含它们 | 已延后（M1 全量实测：9750 条 normalize 为 0 skipped / 0 merged，重扫成本可忽略） | 若归簇前重扫量大，再评估加 `raw_review.normalized_at` 列（需迁移） | M2 收口 |
| TD-022 | `author_hash` 为 `sha256(author uri/name)` 无盐，作者 uri 可枚举反推 | 理论上可从哈希反推作者标识（非 PII 直存，但弱匿名） | 已延后 | M2 前评估改 HMAC-SHA256 + 密钥入 `.env`（需重算历史哈希） | M2 收口 |
| TD-023 | `evidence.env` 暂恒为 `live`：`raw_review` 无 env 列，采集补跑（backfill）无法把标记传到证据层 | 回填证据与 live 证据无法按 env 分离统计（A6 要求可分离） | 已采纳 | 随 DR-045 补跑任务给 `raw_review` 加来源标记并透传到 `evidence.env` | DR-045 / M4 |
| TD-024 | `evidence.lang` 固定 `zh`，未做语种识别 | 若出现英文评论，主题归类（DR-021 中文关键词）可能漏归 | 已延后 | M2 评估主题命中率时一起看，若英文评论占比高再加语种识别 | M2 收口 |
| TD-025 | CPU 嵌入吞吐 1.5–2.9 条/秒，1 万条约 60–110 分钟，比 design §2.1 经验值（1 万条 10–25 分钟）慢约 4 倍 | 日批到 1 万条时超过 design §9「全链路 ≤40 分钟」预算，会挤压夜跑窗口 | 已采纳 | M2 收口前评估三条路：切 GPU profile / 调 TEI `--max-batch-tokens` 与 `--max-client-batch-size` 上限（需同步改 `BGE_M3_BATCH_SIZE` 并复测内存 3.5G 余量）/ 或接受 1–2 小时夜跑窗口并写进 design §9 | M2 收口 |
---

## 登记规则

1. 任何"这次先这样、以后更好"的取舍，必须在 PR 里同步登记，禁止只在口头或 commit message 里提。
2. 新条目编号顺延，不重用。
3. 每条必须有明确的目标里程碑与复查时点，"以后再说"不算处置。
4. 只记录不处置的条目，在里程碑收口时按 Major 处理。
