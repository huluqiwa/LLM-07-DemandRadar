# design.md — 需求雷达 Demand Radar 技术设计

> 阶段二产物。前置文档：`AGENTS.md`（开发需求说明书，冲突时以其为准）、`spec.md`（功能点与验收标准）、`milestone.md`（开发顺序）。
> 本文负责回答"怎么做"：数据表、接口、数据流、参数、部署与取舍理由。
> 标记约定：🔴 已决策不得擅改 / 🟡 可迭代但改前需记录 / 🟢 说明性内容。

---

## 1. 系统结构

```
                    ┌──────────────────────────── 离线（每日 03:00 触发） ────────────────────────────┐
                    │                                                                             │
  App Store         │  collector/appstore ──┐                                                     │
  Search API ──────▶│  collector/suggest  ──┼──▶ 归一化 ──▶ 去重 ──▶ 证据入库 ──▶ 嵌入 ──▶ 主题归类 │
  百度 sugrec ─────▶│                      │        (规则)   (hash)   (evidence)  (bge-m3)  (规则+兜底)│
                    │                      │                                                    │
                    │                      └──▶ 归簇（阈值+二级判据）──▶ 指标计算(SQL) ──▶ 快照     │
                    │                                                    │                        │
                    └────────────────────────────────────────────────────┼────────────────────────┘
                                                                         ▼
                                     ┌────────────── 在线（只读 + 三类轻写） ──────────────┐
  浏览器 ──▶ Next.js 15 (SSR) ──▶ FastAPI ──▶ PostgreSQL 16 + pgvector
                                     │              (evidence / cluster / snapshot)
                                     └──▶ Redis 7（榜单与档案页缓存，TTL 300s）
```

🔴 在线链路**不调用任何大模型**。结论文字由检索结果套模板生成，保证首屏稳定与零成本；模型只在离线批处理里做两件事：证据摘要压到 60 字、失败时的兜底文案不生成而是走模板。

🟢 链路分层对齐说明书 §1 的四层概念：原始层（`raw_review`、`suggest_term`）→ 证据层（`evidence`）→ 主题层（`theme` / `evidence.theme_id`）→ 需求簇层（`cluster` / `cluster_evidence`）。上层全部由下层计算，任何人工改写只发生在 `cluster` 的展示字段上。

---

## 2. 部署拓扑与资源预算

🔴 一套 compose 跑全栈，七个服务：

| 服务 | 镜像 | 宿主端口 | 内存硬限 | 实测常驻 | 作用 |
| --- | --- | --- | --- | --- | --- |
| `postgres` | `pgvector/pgvector:pg16` | 127.0.0.1:15432 → 5432 | 3G | ~50M | 唯一数据存储，含向量 |
| `redis` | `redis:7-alpine` | 127.0.0.1:16379 → 6379 | 1G | ~9M | 榜单/档案页缓存，不做会话 |
| `api` | 本项目构建（FastAPI + uvicorn，默认 8 进程） | 127.0.0.1:8000 | 1.5G | ~850M（8 进程） | 对外 HTTP（`API_WORKERS` 可调；每进程连接池 `DB_POOL_SIZE`+`DB_MAX_OVERFLOW`，Hotfix C） |
| `worker` | 同 api 镜像，不同入口 | — | 1G | ~27M | 采集与流水线执行 |
| `scheduler` | 同 api 镜像，APScheduler 入口 | — | 256M | ~30M | 03:00 触发任务、写心跳 |
| `embeddings` | `ghcr.io/huggingface/text-embeddings-inference:cpu-1.9.4` | 127.0.0.1:8083 → 80 | 3.5G | ~3.23G | bge-m3 嵌入服务 |
| `frontend` | 本项目构建（Next.js 15 standalone + cluster-server，默认 4 workers） | 127.0.0.1:3000 | 768M | 空载 ~86M；200VU 压测峰值 ~298M | SSR 前台 |

内存硬限合计 ≈ 11.0G，WSL2 上限 12G（`api` 1.5G + `worker` 1G = 2.5G，比说明书 §6.3 的 "app 4G" 收紧，理由是 DR-001 实测两者常驻合计不足 90M，原 4G 是空占额度）。🔴 不设 `mem_limit` 视为缺陷。

🟡 端口修订（2026-12-15 实测）：本机 5432 / 6379 已被同名项目的另一套容器占用，本项目宿主端口改 15432 / 16379，容器内仍是标准端口，`DATABASE_URL` / `REDIS_URL` 用容器名寻址，不受影响。

🟡 内存实测（2026-12-15，DR-001 起容器后 `docker stats`）：`embeddings` 用 ONNX float32 后端常驻 **3.23G**，2.5G 限额会被反复 OOM 重启（实测 RestartCount 7），故上调到 3.5G。这是本项目最吃内存的服务，后续若要压到 2.5G 只能换 `--dtype float16` 或改用 candle 后端，需重做向量一致性验证。

🟡 现状核对（2026-12-15）：本机 `campus-elf` 一套容器仍在运行并占用约 12G 中的大部分。开发期由项目负责人手动停止，本项目不与并行。压测与跑批前用 `docker stats` 记录实际峰值，写入 `benchmarks/`。

### 2.1 embeddings 服务（A3 落地）

🔴 本项目**自建**该服务，不复用其他项目的容器。理由：日更流水线 7×24 依赖它，跨项目复用会在他方 teardown 时连带失效；自身 compose 管理可保证 `docker compose up` 一把起齐。

```yaml
embeddings:
  image: ghcr.io/huggingface/text-embeddings-inference:cpu-1.9.4
  pull_policy: missing            # 本机已有该镜像，不重复拉取
  command:
    - "--model-id=BAAI/bge-m3"
    - "--revision=5617a9f61b028005a4858fdac845db406aefb181"
    - "--port=80"
    - "--auto-truncate"
    - "--dtype=float32"
    - "--max-batch-tokens=2048"
    - "--max-client-batch-size=8"
  volumes:
    - hfcache:/data               # TEI 模型缓存目录（HF_HOME），权重约 2.3G，只下载一次
  environment:
    - HF_ENDPOINT=${HF_ENDPOINT:-}  # 权重下载端点由 .env 提供，国内网络可指镜像站
  ports:
    - "127.0.0.1:8083:80"
  mem_limit: 3.5g
  healthcheck:
    test: ["CMD-SHELL", "curl -fsS http://localhost:80/health || exit 1"]
    interval: 15s
    retries: 20
    start_period: 120s
```

🟡 参数实测修正（2026-12-15）：`cpu-1.9.4` 镜像的 `text-embeddings-router` **不认识 `--max-input-length`**（报 `unexpected argument`），也没有 `--pooling` 之外的输入长度开关；实际可用集合就是 `--model-id / --revision / --port / --auto-truncate / --dtype / --max-batch-tokens / --max-client-batch-size`。缺 `--auto-truncate` 时 TEI 会在启动日志里告警"输入长度 8192 超过 max-batch-tokens 2048，将被截断"。上线前以容器 `--help` 为准，不要照抄文档。

🔴 **必须固定 `--revision`**。bge-m3 不同 revision 的输出不在同一向量空间，换版后历史向量全部失效，必须整库重算。`5617a9f61b028005a4858fdac845db406aefb181` 为本机现有容器正在使用的版本，沿用可保证与新写入向量同空间。

🟡 `--max-client-batch-size=8` 是 TEI 客户端批上限，代码侧批大小必须 ≤ 8，超过会被服务端拆批而不是报错，容易误判吞吐。CPU 形态下 1 万条短评论的嵌入耗时按经验约 10–25 分钟，实测值写入 `benchmarks/embedding-throughput.md`。

🟡 GPU 形态（`text-embeddings-inference:1.9.4` CUDA 版 + `--dtype=float16`）作为可选 profile 保留，不进第一期。触发条件：CPU 形态的日批处理耗时稳定超过 60 分钟。

### 2.2 端点命名

| 场景 | `BGE_M3_ENDPOINT` |
| --- | --- |
| 容器内（api / worker） | `http://embeddings:80` |
| 宿主机（本地脚本、调试） | `http://127.0.0.1:8083` |

接口：`POST /embed`，body `{"inputs": ["..."], "truncate": true}`，返回 `[[float; 1024], ...]`。维度 1024，L2 归一化由服务端完成（`model_type.embedding.pooling = cls`）。

### 2.3 采集器与静态配置（DR-012 落盘）

🟡 模块：`backend/app/collector/`（`base.py` 协议、`http.py` 重试、`config.py` 配置读取、`appstore.py` App Store 实现）、`app/pipeline/normalize.py`（业务日换算）、`app/services/{products,collection}.py`、`app/cli.py`。新增渠道只实现 `ReviewSource` 协议，不改 `services/collection.py`（3.4 预留）。

| 配置 | 位置 | 内容 | 生效 |
| --- | --- | --- | --- |
| 采集源参数 | `config/collector.yaml` | App Store RSS / lookup URL 模板、country=cn、max_pages=5、超时 10s、max_retries=3、退避 1→2→4s（封顶 30s）、请求间隔 0.5s、UA | 重启（容器内 `./config:/config:ro` 只读挂载） |
| 目录种子 | `config/products.seed.yaml` | 47 款 / 13 品类（2026-12-15 定稿）；只在 `python -m app.cli products seed` 时读取，运行期不读 | 一次性（幂等） |

CLI（宿主机在 `backend/` 下 `uv run python -m app.cli ...`；容器内 `docker compose exec -T api python -m app.cli ...`）：

| 命令 | 作用 |
| --- | --- |
| `products seed` | 幂等导入种子（品类按 code upsert；产品按 itunes_track_id 只补空字段，不覆盖运营改名/开关） |
| `products list [--json]` | 列出产品（品类、`collect_enabled`、覆盖区间） |
| `products add <track_id> [--category CODE] [--alias NAME ...]` | 调 iTunes lookup 拉元数据后新增（已存在返回 created=false） |
| `products disable|enable <track_id>` | 改 `collect_enabled`（不删行、历史保留） |
| `collect reviews [--track-id ID ...]` | 跑一次采集；`--track-id` 为冒烟限制范围；status=degraded 时退出码 1 |

🟡 采集语义（DR-012 实跑校正，2026-12-24）：

- iTunes 评论 RSS 实测每产品约 150–250 条、每页 50 条；**第 1 页就为空**（HTTP 200 + 约 865 字节空 feed，疑 Apple 限流，稍后可能自行恢复）视作异常 → 该页记失败、产品判 failed → run `degraded`，**不允许**当作"正常末页"（否则会静默 0 新增且 success）；第 2 页起为空才是正常末页。
- `task_state.cursor = {"run_date": "...", "progress": {"<product_id>": {"pages_done": [...], "finished": bool}}}`：同一天续跑只跳过 `pages_done`；run 正常结束（含 partial / degraded）清空游标；被异常打断保留（逐页 commit）。
- `task_run.status`：任一产品全部页失败 → `degraded`；有失败页但非全败 → `partial`；全成功 → `success`；run 被中断 → `failed`（异常原样上抛，`fail_streak` +1）。`task_run.error_message` 存每产品状态 JSON（`product_id → {track_id, status, failed_pages, error}`）。
- `task_state.fail_streak`：success 归零、degraded/failed +1、partial 不变；`last_success_at` 仅在 success/partial 更新；`task_state.coverage_*` 为启用产品覆盖区间的最小 / 最大值。
- `product.coverage_start/end` = 已采评论业务日（UTC+8）的 min / max，只扩不缩；`evidence.review_date`（DR-013）复用同一 `to_business_date()`。
- 业务日换算依赖 `tzdata` 包（Windows 无系统时区库，`ZoneInfo("Asia/Shanghai")` 会报 `ZoneInfoNotFoundError`），已加入 `pyproject.toml`。

### 2.4 证据管线：清洗去重与嵌入（DR-013 落盘）

🟡 模块：`backend/app/pipeline/normalize.py`（纯函数：清洗/摘要/dedup_hash/映射）、`backend/app/pipeline/config.py`（读 `evidence.yaml`）、`backend/app/embedding.py`（TEI 嵌入客户端，协议 `Embedder`）、`backend/app/services/evidence.py`（`normalize_pending` / `embed_pending`）、`backend/app/cli.py`（`evidence` 子命令）。

| 配置 | 位置 | 内容 | 生效 |
| --- | --- | --- | --- |
| 证据规则与嵌入重试 | `config/evidence.yaml` | `body_max_chars=1000`、`summary_max_chars=60`、`embed_max_chars=300`、`embed_max_retries=2`、退避 1→10s | 重启 |
| 嵌入连接 | `.env` | `BGE_M3_ENDPOINT`、`BGE_M3_TIMEOUT_SECONDS=60`、`BGE_M3_BATCH_SIZE=8`（批上限 8，与 compose `--max-client-batch-size=8` 对齐，越界启动即报错） | 重启 |

CLI：

| 命令 | 作用 | 退出码 |
| --- | --- | --- |
| `evidence normalize [--limit N]` | 把未加工的 `raw_review` 清洗去重写入 `evidence`（`embedding` 留 NULL，不调嵌入） | 0 |
| `evidence embed [--limit N]` | 为 `embedding IS NULL` 的 evidence 分批（≤8）调 bge-m3 补向量，已有向量不重算 | 0 成功 / 1 degraded |
| `evidence run [--limit N]` | 先 normalize 再 embed | 同上（任一段 degraded 则 1） |

🟡 语义（DR-013）：

- **待加工集合** = `raw_review` 中不存在同 `(product_id, source_ref)` 的 `evidence` 行（`normalize_pending`）；**待嵌入队列** = `evidence.embedding IS NULL`（不另建队列表）。
- **字段映射**：`source=appstore_review`、`channel=app_store`、`source_url` 取 `payload.link.attributes.href`（缺失回退 `https://apps.apple.com/{country}/app/id{track_id}`，TD-017）、`rating` 非 1..5 或缺 → NULL、`review_date` 复用 `to_business_date()`、`published_raw` 留原串、`app_version=im:version`、`author_hash=sha256(author.uri|name)`（TD-022 无盐）、`lang=zh`（TD-024）、`env=live`（TD-023）、`theme_id` 与 `embedding` 先 NULL。
- **正文与摘要**：`body` 折叠空白 + 去控制字符后截断 1000 字；`summary_60` 规则生成（不调模型）：去 emoji/符号/格式符 → 折叠空白 → ≤60 字取原文，超长取前 59 字 + `…`（总长 60）；去 emoji 后为空时退回原文截断。
- **dedup_hash** = `sha256(product_id|author_hash|review_date|body[:120])`（design §3.2 公式）；同一评论被不同页返回（`source_ref` 不同）由唯一约束合并为 1 条，计入 `merged_duplicates`。`insert_evidence` 的 `ON CONFLICT (dedup_hash) DO NOTHING` 是最终兜底。
- **嵌入**：`POST {BGE_M3_ENDPOINT}/embed`，body `{"inputs": [...], "truncate": true}`，每批条数 ≤ `BGE_M3_BATCH_SIZE`（8），每批文本先截断到 `embed_max_chars=300`；超时/连接错/429/5xx 重试 2 次（退避 1→2s），其他 4xx 不重试；响应必须条数一致、每条 1024 维、数值有限，否则 `EmbeddingError`。**绝不写零向量或随机向量占位。**
- **失败与恢复**：`embed_pending` 每批成功后 commit；嵌入不可用即停（`EmbedderError` → `status=degraded`、`task_run.error_message={"pending_embedding": N}`、CLI 退出码 1），剩余行保持 `embedding IS NULL`；恢复后重跑同一命令只补空向量行（GWT-4）。
- **task_run**：`normalize_evidence`（source=`appstore_review`，`added_count`=新建证据数，`error_message={"scanned","created","merged_duplicates","skipped"}`）；`embed_pending`（source=`embedding`，`added_count`=本次补齐向量条数）。
- **坏 payload**：缺时间/正文或时间非法的 `raw_review` 计 `skipped` 并写 warning 日志，不中断整批、不删除原始行（因此每次 normalize 都会被重扫，TD-021）。
- **实测**（2026-12-24，容器内）：1000 条 `raw_review` → normalize 全量新建 1000 条（0 合并 / 0 跳过）；真实 bge-m3 嵌入 8 条约 12s（CPU 形态，1000 条约 20 分钟）；把 `BGE_M3_ENDPOINT` 指到不可用地址 → `degraded`、退出码 1、嵌入列仍为 NULL。

### 2.5 主题归类：规则匹配与候选池（DR-021 落盘）

🟡 模块：`backend/app/pipeline/theme_match.py`（纯函数：NFKC+casefold 归一、关键词子串、正则 `search(IGNORECASE)`、仲裁、审计结构）、`backend/app/pipeline/theme_config.py`（读 `config/themes.seed.yaml`，只供 `themes seed`）、`backend/app/services/themes.py`（`seed_themes` / `list_themes` / `classify_pending`）、`backend/app/cli.py`（`themes` 子命令）。不调模型、不调外部服务。

- **词表唯一真相**：运行期只读数据库 `theme` 表（`is_active=true`），每次 `classify_pending` 现查，无进程级缓存，改库后下一次归类立即生效（GWT-3）。`config/themes.seed.yaml` 只用于首次灌库（`themes seed` 按 `code` 只插不覆盖，GWT-5 静态测试扫描 `backend/app/**/*.py` 断言无任何种子关键词字面量）。词族改动/试跑/审计归 DR-044。
- **归一**：`unicodedata.normalize("NFKC", text).casefold()`，对 `evidence.body` 全文（≤1000 字）匹配；关键词同样归一后做子串判断；正则按原模式 `re.IGNORECASE` 编译（非法正则跳过并写 warning，不中断整批）。
- **仲裁（GWT-2）**：先按 `priority` 降序 → 命中条数（关键词+正则条数）降序 → `theme_id` 升序。所有命中的主题都写进 `evidence.theme_audit`：`{"winner": code|null, "matched": [{"code","priority","hits":["keyword:…","regex:…"]}]}`，落选者即 `matched[1:]`。
- **未命中（GWT-4）**：`theme_id=NULL`、`theme_audit={"winner": null, "matched": []}`，写 `theme_candidate`（`status='pending'`，`snippet` 取 `summary_60` 截 ≤60 字，不存全文）；**不建"其他"兜底主题**。空正文直接判未命中。树形 `parent_id` 不做上卷（留给 DR-023/前台聚合）。
- **数据变更（迁移 0002）**：`evidence` 加 `theme_classified_at TIMESTAMPTZ`（NULL = 待归类）与 `theme_audit JSONB`，加部分索引 `idx_evidence_unclassified (id) WHERE theme_classified_at IS NULL`；新表 `theme_candidate`（`evidence_id` 唯一、`product_id`、`snippet`、`status ∈ pending/resolved/ignored`、`resolved_theme_id`、`created_at/updated_at`）及索引 `(status, created_at DESC)`、`(product_id)`。
- **候选池状态**：同一证据重复未命中用 `ON CONFLICT (evidence_id)` 刷新 snippet、`updated_at`，不重复插入（`candidates_added` 只计首次新增）；已 `pending` 的证据之后命中主题 → 改 `resolved` + `resolved_theme_id`；运营标 `ignored` 的保持 `ignored` 不被改写；`--all` 重算时原先 `resolved` 又不再命中的候选回到 `pending` 并清 `resolved_theme_id`。
- **幂等**：待归类集合 = `theme_classified_at IS NULL`（按 id 升序，可 `--limit`）；`--all`（`reclassify=True`）无视标记全量重算，结果覆盖 `theme_id/theme_audit/theme_classified_at`。整批在一个事务内，异常回滚改动并把 `task_run` 标 `failed` 后上抛。

CLI：

| 命令 | 作用 | 退出码 |
| --- | --- | --- |
| `python -m app.cli themes seed` | `config/themes.seed.yaml` 初始词表幂等灌库（只插不改，未知 `parent_code` 报错） | 0 |
| `python -m app.cli themes list [--json]` | 列出库里主题（priority 降序、id 升序） | 0 |
| `python -m app.cli themes classify [--limit N] [--all]` | 归类待归类证据；`--all` 全量重算（改词后用） | 0 / 1 |

`task_run`：`task_name='classify_themes'`、`source='theme_rules'`、`added_count`=本次命中数、`error_message` 存 `{"scanned","matched","unmatched","candidates_added","candidates_resolved","reclassify"}`（成功）或 `interrupted: …`（失败）。

**实测**（2026-12-26，dev 库 10500 条，容器内）：

- 初版 12 主题词表：`themes seed` → 12 主题；`themes classify --all`（task_run #20）62.4s，`matched=4589 (43.7%), unmatched=5911 (56.3%)`。未命中 5911 条中 5 星 3149、1 星 2148；差评子集未命中率 43.1%，未达 M2 门槛 → 负责人拍板 D11：新增 `generic_rant` 泛化差评主题，门槛口径定为差评子集（`rating ≤ 3`）未命中率（`docs/spec.md` §3.4）。
- 定稿 13 主题词表（255 关键词 / 21 正则）：`themes classify --all`（task_run #21）45.5s，`scanned=10500, matched=5501 (52.4%), unmatched=4999 (47.6%), candidates_added=0, candidates_resolved=912`。
- 主题分布：`pricing_vip 1247 / ads_wall 1011 / generic_rant 912 / feature_gap 677 / crash_perf 403 / ui_ux 338 / customer_service 248 / login_account 174 / data_loss 144 / privacy_security 132 / notification 113 / update_bug 88 / search_content 14 / 未命中 4999`。
- 未命中按星级：5 星 3106、1 星 1332、2 星 133、3 星 194、4 星 234。**差评子集（`rating ≤ 3`，共 5847 条）命中 4188 条（71.6%）、未命中 1659 条 = 28.4% ≤ 30%** ✅（M2 门槛口径）；全量未命中率 47.6% 中 3340 条为 4–5 星/无评分的好评或中性，按 D11 不设硬门槛。候选池现状：`pending 4999 / resolved 912`。TD-030 已关闭。

### 2.6 需求簇生成：种子锚定贪心、合并拆分与一句话候选（DR-022 落盘）

🟡 模块：`backend/app/pipeline/clustering.py`（纯函数：`assign_clusters` 种子锚定贪心、`is_threshold_met` 0.85 容差、`build_rule_title`）、`backend/app/pipeline/one_liner.py`（摘要拼装、单次占位替换、JSON/长度/HTML/引用成员校验）、`backend/app/llm.py`（`LLMClient` 协议 + OpenAI 兼容客户端 + JSONL trace）、`backend/app/repositories/clusters.py`（库内配对边、只读 `list_published_clusters`）、`backend/app/services/clusters.py`（`generate_clusters` / `merge_clusters` / `split_cluster` / `list_clusters` / `generate_one_liners`）、`backend/app/cli.py`（`clusters` 子命令）；配置 `config/cluster.yaml`（`similarity_threshold=0.85`、一句话门槛 5 证据/3 产品、送模型 ≤8 条/≤800 字、输出 ≤60 字、引用失败重试 1 次、HTTP 重试 2 次退避）；提示词 `prompts/cluster_one_liner.md`。

- **归簇算法（K1，A7）**：只处理「已归类 `theme_id` 非空 + 有向量 + 产品有品类 + 未出现在任何 `cluster_evidence`」的证据；库内用 `MATERIALIZED` CTE 对同品类同主题、`a.id < b.id` 算余弦相似度（`1 - (a.embedding <=> b.embedding) <= 1 - 0.85 + 1e-9`），不在近似 HNSW 索引上做范围截断；Python 按证据 ID 升序，只与既有草稿簇的**锚点**（簇内最小证据 ID）比较，取相似度最高（并列取更早创建簇），没有达标边则新建簇。A~B、B~C 但 A!~C 时 C 不并入 A 簇，防单链桥接误合并。
- **新建簇字段**：`status='draft'`、`version=0`、`one_liner=NULL`；`title` 用规则占位 `主题名｜品类名｜锚点摘要[:20]`；`evidence_count / product_count / coverage_start / coverage_end` 由成员证据 SQL 统计（`min/max(review_date)`）；`cluster_version` 不写（发布快照归 DR-043）。整批单事务，写 `task_run(cluster_generate, source=cluster_engine)`，失败回滚并标 `failed`。
- **合并 / 拆分（K2/K7）**：仅 `draft` 且同品类同主题的合并；`source` 证据改挂 `target`（冲突去重）、`source` 归档并重算为 0、`target.version += 1` 并重算统计；拆分要求证据 ID 为非空真子集，新建同组 `draft` 簇（`version=0`），原簇 `version += 1` 并重算统计（拆空则归档）。**合并/拆分都会清空涉及簇的 `one_liner`**，避免成员变化后旧候选引用过时证据，需重跑 `clusters one-liners`（TD-034）。不提供 HTTP 写接口，路由与鉴权归 DR-041/DR-043。
- **一句话候选（K3–K5）**：只对 `status='draft' AND one_liner IS NULL AND evidence_count>=5 AND product_count>=3` 的簇调用模型；只取成员 `summary_60` 前 ≤8 条、总长 ≤800 字送入模板（不送 `body`）；模型/温度/超时取 `.env` 的 `LLM_*`，输出必须是 `{"one_liner": "≤60字", "evidence_ids": [真实成员整数ID...]}`；服务端校验 JSON、长度、HTML/`javascript:`、引用 ID 必须为本簇真实成员，失败重试 1 次（`llm_max_retries`），仍失败保持 `NULL`，不阻塞任务；每次尝试追加一行 `logs/llm_calls.jsonl`（trace_id/model/prompt_version/cluster_id/input_tokens/output 截断/latency_ms/citation_ok/attempt/error，不含密钥）。
- **前台隔离（GWT-3）**：`list_published_clusters` 强制 `WHERE status='published'`；本点无任何前台接口，草稿与归档不会返回；DR-031~033 直接复用该入口，禁止另写查询。
- **真实数据实测**（2026-12-26，dev 库 10500 条，容器内）：`clusters generate` 14.93s（task_run #22）：eligible 5501、groups 152、edges 4407、草稿簇 4711、assigned 5501（跳过未归类 4999、无向量 0、无品类 0）；簇规模：单条 4362、2 条 209、3 条 64、4 条 25、≥5 条 51，最大 38、均值 1.17；达标（≥5 证据且≥3 产品）19 个。`clusters one-liners --cluster-id 9` 7.75s（task_run #23）：generated=1、attempts=1，引用 8 个真实成员，`one_liner` 写入草稿簇。评估集 `evals/cluster_one_liner.jsonl`（21 黄金 + 4 对抗）与脚本 `evals/run_cluster_one_liner.py` 已就绪，`--dry-run` 通过；完整真实评估已在 M2 收口完成（格式 100%、语义 90.48%、对抗 100%，见 `docs/milestone-M2-closure.md` §4）。


### 2.7 指标计算与每日快照（DR-023 落盘）

🟡 模块：`backend/app/pipeline/metrics_config.py`（读取并校验 `config/metrics.yaml`）、`pipeline/metrics.py`（纯函数）、`repositories/metrics.py`（窗口聚合 + 幂等 upsert）、`services/metrics.py`（`compute_metrics`）、`cli.py`（`metrics compute [--json]`）、`scripts/recheck_metrics.sql`（独立 SQL 复算）。

- **业务日锚定（K1）**：`data_cutoff = max(evidence.review_date)`（不是系统当天）；近 30 日窗口 `[D-29, D]`。快照主键 `(scope, scope_id, snapshot_date)`，写入 `snapshot.metrics` JSONB（不改表、无新增迁移，K5）。
- **产品×主题缺口分（K2）**：只统计窗口内 `rating <= 3` 的负面评论；`theme_share = 该主题负面条数 / 该产品近 30 日全部负面评论（含未归类）`；`volume = min(1, log10(1 + cnt_30d) / 3)`（1000 条封顶）；`freshness = 0.5 ^ (days_since_last / 14)`；`unresolved = 1.0`；`gap_raw = theme_share * volume * freshness * unresolved`；`gap_score = round_half_up(100 * gap_raw, 2)`。产品近 30 日全部证据（不限星级）< 30 条 → `sample_sufficient=false`（K3）。
- **簇级（K6）**：只处理 `status='draft'` 的草稿簇并只为草稿簇写簇级快照；已发布簇的数字在发布时冻结（`cluster` 列 + `cluster_version` 快照），每日任务不再改写（D17-P4，避免首页读的实时列与需求卡读的发布快照对不上）；归档簇不更新、不写快照。`gap_score` = 簇内各产品同主题 gap_score（已保留两位）按该产品在簇内证据条数加权平均，再 ROUND_HALF_UP 两位；无 `theme_id` 或成员为空则 NULL。回写 `cluster.gap_score/signal_level/trend` 并同步 `evidence_count/product_count/coverage_start/coverage_end`，**不更新 `updated_at`**。
- **信号与趋势（K4）**：A：证据 ≥10 且产品 ≥3；B：5–9 条且 2–3 个产品；其余 C（按 design §4.3 字面口径，10 条/2 产品落 C）。趋势只数簇内成员：近 7 日 `[D-6, D]` 对比前 7 日 `[D-13, D-7]`；任一侧 <3 条 → NULL；变化率 >+10% 为 `up`、<-10% 为 `down`，其余 `flat`（Decimal 精确比较）。
- **快照与幂等**：每业务日写 global 1 行、product 全部 50 款各 1 行、cluster 每个草稿簇 1 行（已发布簇不再写簇级快照，D17-P4）；发布前按草稿写入、如今已发布簇的簇级历史快照行保留不删也不再刷新（无业务读取方；复算/比对只看草稿簇，同类历史残留见 TD-041）；`INSERT ... ON CONFLICT (scope, scope_id, snapshot_date) DO UPDATE SET metrics=EXCLUDED.metrics`，同日重跑行数不增；`task_run` 记 `metrics_snapshot`，异常回滚并标 `failed`。不调用任何 LLM、不写 `logs/llm_calls.jsonl`（K8）。
- **首页排序（K7）**：`list_published_clusters` 仍强制 `status='published'`，排序改为 `gap_score DESC NULLS LAST, evidence_count DESC NULLS LAST, updated_at DESC, id ASC`。
- **真实数据实测（2026-12-26，dev 库 10500 条）**：`metrics compute --json` 9.2s（task_run #26）：`data_cutoff=2026-12-22`，快照 4762 行（global 1 / product 50 / cluster 4711，全为草稿，归档 0），最高 gap 57.73，分档 极高 0 / 高 63 / 中 41 / 低 325 / 观察 4282；同日重跑 9.57s（task_run #27），仍 4762 行。global：近 30 日证据 4717、负面 2332、产品 50、样本不足产品 10；产品快照 40 款样本充足、10 款不足。纯 SQL `scripts/recheck_metrics.sql` 与快照逐项比对 5011 行、0 不一致（M2 收口合并归档 + 发布后重跑：SQL 5000 行 = product×theme 300 + 活跃簇 4700，0 不一致，见 `docs/milestone-M2-closure.md` §2）。
- **口径参数**：`config/metrics.yaml`（window_days=30、negative_max_rating=3、min_sample_evidence=30、volume_divisor=3.0、freshness_half_life_days=14.0、unresolved=1.0、trend_window_days=7、trend_min_side_count=3、trend_threshold=0.10、分档阈值 70/50/30/15、信号 A 10/3、B 5~9/2~3）。

### 2.8 M2 收口审核工具：最小发布与反证填写（PR #30 落盘）

🟡 模块：`backend/app/services/cluster_review.py`（`clean_counter_evidence`、`collect_publish_blockers`、`build_cluster_snapshot`、`resolve_operator_admin`、`publish_clusters`、`set_counter_evidence`；异常 `ClusterReviewError` 退出码 2、`OperatorConfigError` 退出码 1）、`cli.py`（`clusters set-counter-evidence` / `clusters publish [--dry-run]`）、`config/cluster.yaml`（`publish_min_evidence=5`、`publish_min_products=3`、`publish_batch_max=100`、`counter_evidence_max_chars=200`）、`backend/pyproject.toml` + `uv.lock`（`bcrypt==4.2.1`）。

- **定位（K1）**：按负责人确认只做 M2 收口最小 CLI，不冒充 DR-043；后台审核页面、HTTP 接口、角色鉴权、重新发布/归档归 DR-043 / DR-041（TD-044 / TD-047）。
- **发布门禁**：服务端以 `cluster_evidence JOIN evidence` 实时统计证据数与产品数，不信任缓存列；必须 `status='draft'`、证据 ≥5、产品 ≥3、显式 ID 列表、整批单事务；任一失败整批不写，退出码 2；`--dry-run` 不写库、不建管理员，仍逐 ID 返回通过/失败原因。
- **发布写入（K5）**：同事务更新 `cluster.status='published'`、`version += 1`（合并后首次发布为 v2 或草稿首次发布为 v1）、`published_by/published_at`，写一条 `cluster_version` 整行 JSON 快照（含 `counter_evidence`、真实计数、日期/Decimal 字符串化）；`task_run` 记 `cluster_publish`。不新增表、不新增迁移。
- **反证编辑（K3/K5）**：仅 `draft` 可写；清洗首尾空白后非空且 ≤200 字、拒绝控制字符；已发布/归档簇拒绝；同值幂等不新增审计；不修改 `updated_at`；每次实际写入一条 `task_run`（`cluster_counter_evidence`，source=`manual_cli`），详情只存 `cluster_id/operator_email/text_sha256/text_length`，不存全文。
- **操作人引导（K2）**：从 `.env` 的 `ADMIN_EMAIL` 解析；缺失同邮箱用户时用 `.env` 的 `ADMIN_INIT_PASSWORD` 以 bcrypt cost 12 创建一次启用 admin；已停用或非 admin 账号拒绝；不自动启用/提权已有用户；密码/连接串不落日志与异常。
- **真实收口结果（2026-12-26，dev 库）**：11 组合并 → `metrics compute`（task_run #28，活跃簇 4700 快照 upserted 4751，归档跳过 11）→ 12 条反证（task_run #29–#40）→ `--dry-run` 30/30 ready → 正式发布 30/30（`cluster_version` 30，11 个 v2 / 19 个 v1）；`cluster` = draft 4670 + published 30 + archived 11；前台只读入口 `list_published_clusters` 返回 30。测试新增 27（全量 226 passed）；完整证据见 `docs/milestone-M2-closure.md`。
- **已知边界**：前台暂未消费 `cluster_version`（TD-045），反证审计写 `task_run`（TD-046）；归档簇旧快照仍留在 `snapshot` 表（TD-041）。

### 2.9 M4.1 比赛增强：监控词、实时联想与临时补采（DR-049~051 落盘）

🟡 定位：三点都在“已有证据库”之外增加用户主动输入路径，但都不改变主数据口径：监控词只写 `watch_keyword/watch_hit`，实时联想只走 Redis 短缓存、不落库，补采只写 `on_demand_job/on_demand_item`；三者都不写 `raw_review/evidence/cluster/suggest_term/demand_probe`，也不进入榜单、搜索证据与指标。

- **DR-049 监控词**：`services/watch_keywords.py` 负责校验/创建/删除/日批采集/后台禁用。登录用户最多 5 个词（`config/watch.yaml`），每日日批在 `collect_suggest` 步骤内、需求探针之后跑百度+360 公开联想；按 `(watch_id, source, normalized_term)` upsert，`first_seen=LEAST`、`last_seen=GREATEST`、同日重复只更新位置不重复计次；每词独立事务，单词删除/单源失败不影响其他词和主日批。API 创建/删除共用 Redis 每日写配额（默认 10），`Idempotency-Key` 同键同词 200、不同词 409；后台 `GET/PATCH /api/admin/watch-keywords` 可禁用/启用并审计；账号删除 FK CASCADE。
- **DR-050 实时联想**：`services/live_probe.py` 复用 DR-048 四源适配器，`GET /api/live-probe` 仅登录用户可用；四源并行、总预算 3s、单源失败跳过、全失败/空源返回 `degraded=true` 而非 500；Redis 10 分钟缓存（只缓存成功/部分成功）、每分钟/每小时限流、上游 429/403 写 5 分钟熔断键；查询只作为 `{seed}` 参数编码，PII/黑名单/URL/控制字符拒绝；不写 DB、不写搜索日志、不调 LLM。Next 同源代理 `LIVE_PROBE_PROXY_TIMEOUT_MS` 默认 8s，保证晚于后端 3s 预算返回。
- **DR-051 异步评论补采**：`services/on_demand.py` 创建任务先落 `queued` 并返回 202，API 进程内后台任务领取后 iTunes Search 取前 3 个 App、每个取 1 页公开评论，最多 20 条；摘要归一化并截断至 60 字，`source_url` 仅接受 http(s)，否则回退 App Store 页面；只给发起人、7 天内展示，`expires_at` 后查询 404；1 个活跃任务/人、3 次/日、全局 50 次/日；queued/running 超时由创建/查询时恢复为 failed 并关闭 TaskRun；不写核心表、不自动公开、不进指标。
- **配置**：`config/watch.yaml`、`config/live_probe.yaml`、`config/on_demand.yaml` 分别由 `watch_config.py`、`live_probe_config.py`、`on_demand_config.py` 启动校验；外部源必须存在于 `demand_probe.yaml`，非法/缺失不启动。前端 API 代理超时 `LIVE_PROBE_PROXY_TIMEOUT_MS` 走 `.env`。

### 2.10 M5 决策增强：机会简报（DR-052 落盘）

🟡 定位：把已发布簇从“证据 + 指标”组织成 PM 可带进评审的决策页。只读已有数据，不新增采集源、不调 LLM、不新增表；判断是“按当前证据的默认结论”，不是市场结论。

- **判定**：`services/opportunity_brief.py::evaluate_verdict` 纯函数，按 `config/opportunity.yaml` 的缺口分/证据数/产品数/覆盖天数/信号/趋势阈值输出 `priority_validate`（优先验证）/`observe`（持续观察）/`hold`（暂不投入）；置信度受样本规模与关键数据缺口（无人群/场景标签、无趋势）共同影响；反证记录单列风险区，不冒充数据缺口。
- **页面数据**：`fetch_public_cluster_detail_bundle` 提供快照头部/反证/角度/替代候选，并复用已查的快照/成员/同品类行；`repositories/public_cluster_detail.py` 新增同品类同主题最近证据计数与跨产品低星证据查询。`why_now` 以 `data_cutoff` 为锚往前 `recent_days` 统计**同品类同主题、在架产品**的公开证据（无品类/主题时回退快照成员）；页面明确“同品类同主题”口径，并用 `coverage_stale/coverage_short` 标“数据止于 X/样本区间不足”，不把发布版本冻结成员误当最近市场变化。
- **API**：`GET /api/opportunities/{cluster_id}` 公开只读；只认已发布 + 最新 `cluster_version`，草稿/归档/缺快照 404；不返回 `evidence.body`；`Cache-Control: public, max-age=300`；Redis key 复用 `cluster_cache_prefix:brief:{id}`，发布失效时随需求卡前缀一起删除。
- **前端**：`/opportunity/[id]` SSR + 页级 HTML 缓存（`OPPORTUNITY_HTML_CACHE_TTL_MS`，默认 300s）；首屏先出判断条/置信度/理由/数据缺口；需求卡增加“生成机会简报”入口；证据摘要复用 `EvidenceSummary`（≤60 字）。
- **配置**：`config/opportunity.yaml` 由 `opportunity_config.py` 启动校验；阈值、置信度、验证动作、静态风险与方法论文案均可配置，缺失/非法不启动。

### 2.11 M5 决策增强：结构化需求标签（DR-053 落盘）

🟡 定位：从已发布簇冻结成员证据中离线抽取 7 类标签（jtbd/trigger/workaround/switching_intent/requested_feature/willingness_to_pay/segment），人工审核后回填机会简报；只送脱敏 `summary_60`，不送 `body`，不调用在线模型。

- **数据**：迁移 `0009` 新增 `evidence_tag`（evidence_id FK CASCADE、tag_type/value/quote/confidence/method/status CHECK、唯一键 `(evidence_id, tag_type, value)`、reviewed_by/at、索引 `(status, tag_type)` / `(evidence_id)`）与 `evidence_tag_processed`（evidence_id 主键 FK CASCADE、status ∈ success/rules_only、tag_count ≥ 0、processed_at，记录已抽取标记以避免重复调用模型并让 `--limit` 批次可推进）。
- **抽取**：`services/evidence_tags.py` 规则预筛（`config/evidence_tags.yaml` 的 `rule_patterns`）+ 离线 LLM 批处理（`prompts/evidence_tags.md`、`LLM_MODEL_FAST`、温度取 `LLM_TEMPERATURE`（默认 0.2））；输入 PII 正则脱敏；`parse_tags_response` 校验 evidence_id 属于本批、quote 为摘要连续子串、类型/长度/字符/每条上限；失败标签丢弃；规则先落库；LLM 成功批写入标签与 success 标记并提交，失败批回滚且不标记；`--no-llm`/无模型时只落规则标签并写 `rules_only` 标记（LLM 模式仍重选补抽，规则-only 模式跳过以推进 `--limit`）；状态 success/partial/degraded；模型默认 `LLM_MODEL_FAST`、温度取 `LLM_TEMPERATURE`；每批写 `logs/evidence_tags_trace.jsonl`（trace_id/模型/提示词版本/批大小/耗时/拒绝数/tags_created/citation_ok，仅元数据，不含 prompt/正文/原始输出）。
- **审核**：`GET/PATCH/POST /api/admin/evidence-tags*`；后台 `/admin/tags` 列表/批准/拒绝/同义合并；只有 approved 标签进入公开聚合；审核/合并后调用 `invalidate_public_caches(reason="evidence_tag_review")`；审计 `evidence_tag_reviewed` / `evidence_tags_merged`。
- **回填**：`GET /api/opportunities/{id}` 增加 `structured_tags`（按 tag_type/value 聚合 evidence_count/evidence_ids）；前端“结构化需求标签”区展示并附证据 ID 链接，`segment` 同时补充“谁最痛”，`workaround/switching_intent` 补充“现有替代”；空时显示“暂无结构化标签（待抽取/审核）”。
- **CLI/评估**：`python -m app.cli tags extract --limit N [--no-llm]`；`evals/evidence_tags.jsonl`（20 黄金 + 3 对抗）+ `evals/run_evidence_tags.py --dry-run/live`；格式/引用 100%、语义 ≥85%。

### 2.12 M5 决策增强：证据包导出与只读分享（DR-054 落盘）

🟡 定位：把机会简报导出为 Markdown / JSON / 浏览器打印 PDF，并生成可过期、可撤销的只读分享链接；导出与分享均需登录，公开读取分享无需登录。

- **数据**：迁移 `0010` 新增 `export_share`（`token_hash` 唯一、`cluster_id` FK CASCADE、`created_by` FK CASCADE、`expires_at`、`revoked_at`、`created_at`、CHECK `expires_at > created_at`、索引 `(cluster_id, created_by)` / `(expires_at)`）；复用 `export_log` 记录 `markdown/json/pdf/share/share_revoke`，不存导出内容。
- **导出**：`services/opportunity_export.py` 复用 `get_opportunity_brief(redis_client=None)` 读取已发布简报；`render_markdown` 固定章节、证据 `[E{id}]` + 来源链接 + ≤60 字摘要、结构化标签、数据截止/置信度/方法论，转义 Markdown 且只允许 http(s) 链接；`render_export_json` 返回与公开简报同构字段 + `export_meta`；PDF 不引入服务端依赖，返回空正文并引导 `/opportunity/{id}/print` 浏览器打印（TD-112）。
- **分享**：token 为 `secrets.token_urlsafe(token_bytes)`，DB 只存 SHA-256；默认 30 天（配置 1–90 天）、单用户单簇最多 20 个有效分享；过期/撤销/簇非 published 统一 404；创建/撤销写 `share_created` / `share_revoked` 审计，日志/列表/响应不回显 token 明文；分享读取实时调用机会简报服务（簇下架即失效，TD-115）。
- **API**：`POST /api/opportunities/{id}/exports`（登录，`{format: markdown|json|pdf}`）；`POST /api/opportunities/{id}/shares`（登录，`{expires_days?}`，token 仅本次返回）；`GET /api/opportunities/{id}/shares`（登录，仅自己的分享、不含 token）；`DELETE /api/shares/{id}`（登录，owner 或管理员，幂等 204）；`GET /api/shared/opportunities/{token}`（公开，`no-store` + `X-Robots-Tag: noindex, nofollow`）。
- **前端**：`/opportunity/[id]` 通过 Portal 注入操作条（导出 Markdown/JSON、复制 Markdown、打印/存为 PDF、生成分享链接/有效期/我的分享/撤销）；`/opportunity/[id]/print` 需登录的打印视图（`@media print`/`print:hidden` 隐藏导航与按钮；进入打印视图即由 `PrintTrigger` 记一次 `pdf` 导出，浏览器打印无成功回执）；`/share/opportunity/[token]` 只读分享页（`readOnly` 隐藏操作条、显示“只读分享 · 有效期至 X”、`noindex`）；Next 代理 `/api/opportunity-exports`、`/api/opportunity-shares`、`/api/opportunity-shares/[id]`。
- **配置**：`config/export.yaml` 由 `export_config.py` 启动校验；`enabled`、`share_ttl_days`、`share_min/max_ttl_days`、`share_option_days`、`share_max_per_cluster`、`token_bytes`、`filename_prefix` 均可配置；分享页与打印页是固定路由契约 `/share/opportunity/{token}`、`/opportunity/{id}/print`。`GET /api/export/config` 公开返回启用开关、有效期默认/范围/选项，驱动操作条与打印页；配置读取失败时前端显示不可用，不使用硬编码默认值；`enabled=false` 时操作条隐藏按钮、打印页显示关闭态、导出/分享 API 返回 503。
- **日志脱敏**：`log_redaction.py` 在 `_bootstrap()` 给 `uvicorn.access` 安装过滤器，把 `/api/shared/opportunities/<token>` 的 token 替换为 `[redacted]`，避免 access log 泄露明文分享链接；应用日志/审计/错误体/列表本就不含 token。

---

## 3. 数据模型

🔴 单库承载结构化数据与向量，不引入独立向量库（A9）。所有表带 `created_at`，可变表带 `updated_at`。

### 3.1 表清单

| 表 | 作用 | 关键约束 |
| --- | --- | --- |
| `category` | 品类（13 类） | `code` 唯一 |
| `product` | 被采产品（47 款，13 个品类） | `itunes_track_id` 唯一 |
| `raw_review` | 原始评论落库（只追加） | `(product_id, source_ref)` 唯一；`env ∈ live/backfill`（DR-045） |
| `evidence` | 清洗后的可引用证据 | `dedup_hash` 唯一 |
| `evidence_tag` | 证据结构化标签（DR-053，迁移 `0009`） | `(evidence_id, tag_type, value)` 唯一；`tag_type` 7 类、`value` 1–120、`quote_60` 1–60、`status ∈ pending/approved/rejected`；FK CASCADE/SET NULL |
| `evidence_tag_processed` | 已抽取证据标记（DR-053） | `evidence_id` 主键 FK CASCADE；`status ∈ success/rules_only`；`tag_count ≥ 0`（CHECK） |
| `suggest_term` | 搜索联想词原始记录 | `(source, term, seed, fetched_date)` 唯一 |
| `demand_probe` | 需求探针聚合（DR-048，迁移 `0006`） | `normalized_term` 唯一；`source_count ∈ 0..4`、`best_rank ≥ 1`、`days_seen ≥ 0`；`sources`/`raw_examples` JSONB |
| `theme` | 抱怨主题（树形） | `code` 唯一 |
| `theme_candidate` | 未命中主题的证据候选池（DR-021） | `evidence_id` 唯一；`status ∈ pending/resolved/ignored` |
| `intent_term` | 搜索意图词表：评价词 + 品类别名（DR-034，迁移 `0003`） | `term_type ∈ evaluative/category`；`(term_type, term)` 唯一；`category` 必填 `category_id`、`evaluative` 必须为空；`weight ∈ (0,1]` |
| `cluster` | 需求簇（前台展示对象） | `status` + `version` |
| `cluster_evidence` | 簇与证据多对多 | 复合主键 |
| `cluster_version` | 已发布簇的历史快照 | `(cluster_id, version)` 唯一 |
| `snapshot` | 每日指标快照 | `(scope, scope_id, snapshot_date)` 唯一 |
| `task_state` | 采集源游标与最后成功时间 | `source` 唯一 |
| `task_run` | 每次任务执行记录 | `status ∈ running/success/partial/degraded/failed`；`env ∈ live/backfill`；backfill 必须有 `target_date`；部分唯一索引防同源同日期 running 重复（DR-045） |
| `app_user` | 用户（运营 / 普通） | `email` 唯一 |
| `user_session` | 刷新令牌落库（A1 撤销能力） | `token_hash` 唯一 |
| `favorite` | 收藏需求卡 | `(user_id, cluster_id)` 唯一 |
| `feedback` | 用户反馈（进候选池） | — |
| `search_log` | 搜索日志（90 天后匿名化） | — |
| `watch` | 监控订阅（一期仅建表，不写业务） | `(user_id, target_type, target_id)` 唯一 |
| `watch_keyword` | 用户监控词（DR-049，迁移 `0007`） | `(user_id, normalized_keyword)` 唯一；`status ∈ active/disabled`；`hit_count ≥ 0`；FK CASCADE |
| `watch_hit` | 监控词每日公开联想命中（DR-049） | `(watch_id, source, normalized_term)` 唯一；`seen_count ≥ 1`、`position` 为空或 ≥1；FK CASCADE |
| `on_demand_job` | 异步评论补采任务（DR-051，迁移 `0008`） | `status ∈ queued/running/success/partial/failed`；`item_count ≥ 0`；owner FK CASCADE；`expires_at` 后不再展示 |
| `on_demand_item` | 补采的临时证据摘要（DR-051） | `(job_id, source_ref)` 唯一；`summary_60` 非空且 ≤60 字；`rating` 为空或 1..5；FK CASCADE |
| `export_log` | 导出记录（DR-054 启用：markdown/json/pdf/share/share_revoke） | `user_id` FK CASCADE、`cluster_id` FK SET NULL、`format`、`created_at` |
| `export_share` | 只读分享链接（DR-054，迁移 `0010`） | `token_hash` 唯一；`cluster_id`/`created_by` FK CASCADE；`expires_at > created_at` CHECK；索引 `(cluster_id, created_by)` / `(expires_at)` |
| `daily_update_log` | 每日更新日志（DR-045） | `log_date` 唯一；`source_added JSONB`；计数非负 |
| `notification_channel` | 告警通知渠道配置预留表（D12/DR-045 仅建空表） | `channel_type/name/config/is_active` |

### 3.2 核心表 DDL

```sql
CREATE TABLE product (
    id               BIGSERIAL PRIMARY KEY,
    itunes_track_id  BIGINT UNIQUE NOT NULL,
    bundle_id        TEXT,
    name             TEXT NOT NULL,
    name_en          TEXT,
    aliases          TEXT[] DEFAULT '{}',        -- 别名/英文名，供"查竞品"意图命中
    category_id      BIGINT REFERENCES category(id),
    seller           TEXT,
    avg_rating       NUMERIC(3,2),               -- 累计历史分，仅作头信息
    rating_count     INTEGER,
    current_version  TEXT,
    version_date     DATE,
    coverage_start   DATE,                       -- 评论实际覆盖起点（A6）
    coverage_end     DATE,                       -- 评论实际覆盖终点（A6）
    collect_enabled  BOOLEAN DEFAULT TRUE,   -- 采集开关：false 时不再抓取，历史保留
    is_active        BOOLEAN DEFAULT TRUE,   -- 软删除标记：false 表示已下架/停用
    note             TEXT,                   -- 运营备注（为什么加/为什么停）
    added_by         BIGINT REFERENCES app_user(id),
    last_checked_at  TIMESTAMPTZ
);

CREATE TABLE evidence (
    id              BIGSERIAL PRIMARY KEY,
    product_id      BIGINT NOT NULL REFERENCES product(id),
    source          TEXT NOT NULL,               -- appstore_review / appstore_rating
    channel         TEXT NOT NULL,               -- 渠道，二期扩小红书等（3.4 预留）
    source_ref      TEXT NOT NULL,               -- 原始 review id 或 URL 片段
    source_url      TEXT NOT NULL,               -- 可点回来源，硬约束
    author_hash     TEXT,                        -- 作者标识哈希，不存原始昵称
    rating          SMALLINT CHECK (rating BETWEEN 1 AND 5),
    body            TEXT NOT NULL,               -- 原文，内部存储最多 1000 字
    summary_60      TEXT,                        -- 展示用摘要，≤60 字（红线 3.6）
    lang            TEXT DEFAULT 'zh',
    review_date     DATE NOT NULL,               -- 评论发布日期，已转 UTC+8（业务日）
    published_raw   TEXT,                        -- 原始时间字符串，保留时区用于排查
    app_version     TEXT,
    theme_id        BIGINT REFERENCES theme(id),
    embedding       VECTOR(1024),
    env             TEXT NOT NULL DEFAULT 'live' CHECK (env IN ('live','backfill')),
    dedup_hash      TEXT UNIQUE NOT NULL,        -- sha256(product_id|author_hash|review_date|body[:120])
    ingested_at     TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_evidence_date      ON evidence (review_date DESC);
CREATE INDEX idx_evidence_product   ON evidence (product_id, review_date DESC);
CREATE INDEX idx_evidence_theme     ON evidence (theme_id, review_date DESC);
CREATE INDEX idx_evidence_body_trgm ON evidence USING gin (body gin_trgm_ops);
CREATE INDEX idx_evidence_emb       ON evidence USING hnsw (embedding vector_cosine_ops)
                                    WITH (m = 16, ef_construction = 64);

CREATE TABLE cluster (
    id             BIGSERIAL PRIMARY KEY,
    title          TEXT NOT NULL,                 -- 一句话需求名
    one_liner      TEXT,                          -- 一句话结论（前台首屏）
    category_id    BIGINT REFERENCES category(id),
    theme_id       BIGINT REFERENCES theme(id),
    scene_tags     TEXT[] DEFAULT '{}',
    audience_tags  TEXT[] DEFAULT '{}',
    counter_evidence TEXT,                        -- 反证字段，人工维护
    status         TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','archived')),
    version        INTEGER NOT NULL DEFAULT 0,
    gap_score      NUMERIC(5,2),
    signal_level   TEXT CHECK (signal_level IN ('A','B','C')),   -- A强/B中/C弱
    trend          TEXT CHECK (trend IN ('up','flat','down')),
    evidence_count INTEGER DEFAULT 0,
    product_count  INTEGER DEFAULT 0,
    coverage_start DATE,
    coverage_end   DATE,
    published_at   TIMESTAMPTZ,
    published_by   BIGINT REFERENCES app_user(id),
    created_at     TIMESTAMPTZ DEFAULT now(),
    updated_at     TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_cluster_status ON cluster (status, gap_score DESC NULLS LAST);
CREATE INDEX idx_cluster_title_trgm ON cluster USING gin (title gin_trgm_ops);
```

🟡 **其余表的权威 DDL 以 `backend/migrations/versions/0001_initial_schema.py`、`0003_intent_term.py`、`0004_tasks_monitor_update_log.py` 与 `backend/app/models/` 为准**（DR-011 / DR-034 / DR-045 落盘）。要点：

| 表 | 关键字段 / 约束 |
| --- | --- |
| `category` | `code` 唯一；`is_active`、`sort_order` |
| `raw_review` | `payload JSONB`（只追加）；`(product_id, source_ref)` 唯一；`env` 默认 live，`live/backfill` check（DR-045） |
| `suggest_term` | `(source, term, seed, fetched_date)` 唯一 |
| `theme` | 树形 `parent_id`；`keywords` / `regex_patterns` / `priority` 存库 |
| `intent_term` | `id`、`term`、`term_type`、`category_id`（FK `category.id`）、`weight NUMERIC(4,2)`、`is_active`、`created_at/updated_at`；索引 `(term_type, is_active)`；初始 60 评价词 + 29 品类别名由 seed + CLI 幂等写入，运行期只读库 |
| `cluster_evidence` | 复合主键 `(cluster_id, evidence_id)`；`cluster_id` 级联删除 |
| `cluster_version` | `(cluster_id, version)` 唯一；`snapshot JSONB` |
| `snapshot` | `(scope, scope_id, snapshot_date)` 唯一，**`NULLS NOT DISTINCT`**（PG15+），保证 `scope='global'` 也能去重 |
| `task_state` | `source` 唯一；`cursor JSONB`；`coverage_start/end`；`fail_streak` |
| `task_run` | `status ∈ running/success/partial/degraded/failed`；`failed_pages INTEGER[]`；`added_count`；`env`、`target_date`、`ck_task_run_target_date`（DR-045） |
| `daily_update_log` | `log_date` 唯一；`data_cutoff`；`source_added JSONB`；`new_clusters/published_clusters ≥ 0`；`generated_at`（DR-045） |
| `notification_channel` | D12 预留空表：`channel_type`、`name`、`config JSONB`、`is_active`（DR-045） |
| `app_user` | `email` 唯一；`role ∈ user/admin`；`failed_login_count`、`locked_until` |
| `user_session` | `token_hash` 唯一；`expires_at`；`revoked_at`（A1 撤销能力） |
| `favorite` | `(user_id, cluster_id)` 唯一（兼作幂等约束） |
| `feedback` | `target_type ∈ cluster/product/search/general`；`idempotency_key` 唯一；`status ∈ pending/accepted/rejected` |
| `search_log` | `anon_at`（90 天后匿名化标记）；`ip_hash` |
| `watch` | `(user_id, target_type, target_id)` 唯一（`NULLS NOT DISTINCT`）；一期仅建表 |
| `export_log` | `user_id` FK CASCADE；`cluster_id` FK SET NULL；`format`（markdown/json/pdf/share/share_revoke）；`created_at`（DR-054） |
| `export_share` | `token_hash` 唯一；`cluster_id` FK CASCADE；`created_by` FK CASCADE；`expires_at`；`revoked_at`；`created_at`；`expires_at > created_at` CHECK；索引 `(cluster_id, created_by)` / `(expires_at)`（DR-054） |

🟡 **特殊索引的手工管理约定（DR-011）**：hnsw（`idx_evidence_emb`）、gin trgm（`idx_evidence_body_trgm`、`idx_cluster_title_trgm`）、带 `DESC` 表达式的索引（含 DR-045 `idx_task_run_monitor`）与部分唯一索引（DR-045 `uq_task_run_backfill_running`），由迁移里的原生 SQL 创建，`migrations/env.py` 的 `include_object` 把它们排除在 autogenerate 比对之外；它们的存在性由 `backend/tests/test_migration.py` 的 `pg_indexes` 断言兜底。`alembic check` 负责其余表/列/普通索引无漂移。

🔴 **采集目录的真相在库，不在文件**：`category` 与 `product` 表是唯一运行时数据源；`config/products.seed.yaml` 只是首次初始化（`uv run python -m app.cli products seed`）与灾后重建用的种子，运行期任何代码路径都不得回读该文件。增删与停用走 DR-047 后台或 CLI，二者共用同一个 service；每次变更写审计。这一条同时是 §10 配置分层与 §5.4 配置化的落点——"今天要采哪 47 款"属于业务数据，不属于代码。

🟢 **DR-047 落地细节**：后台 `/admin/catalog` 通过 `services/catalog.py` 搜 iTunes Search、对候选抓评论第 1 页估算近 30 日/覆盖（并发 3、单探针 8s、整体 20s、50 条封顶、缓存 5/10 分钟）；收录时服务端重新 lookup、要求启用品类、唯一 `itunes_track_id` 查重、稀疏/样本未知 409 确认；`product` 迁移 0005 增加 `last_collected_at/last_collect_status/last_collect_error` 并按 live raw 回填。收录后创建 `catalog_backfill`（source=admin_catalog）task_run，API 进程后台调用 `collect_appstore_reviews(standalone=True, only_track_ids=[id], task_source=admin_catalog)` → `normalize_raw_ids(env='live')`，不读写全局 `task_state` 游标；同产品用 advisory lock + stale 互斥，失败/部分失败写产品状态。5 分钟口径只承诺档案页可访问/证据/覆盖，主题与缺口分等次日 03:00 日批。停用只改 `collect_enabled`，历史证据和 `is_active` 不动；改品类只影响后续聚合。目录变更先 commit 再写审计（审计失败只告警，非事务一致）；`catalog_backfill` 的 `error_message` 在采集后被 issues 覆盖，产品关联以 `trace_id=catalog:<id>` 和 product 状态为准。

🟡 `cluster_version` 存发布瞬间的整行 JSON 快照，用于"前台读已发布版本、后台改草稿"的双态隔离；前台查询只读 `status='published'` 且 `version` 最新的快照。M2 收口最小 CLI 只写入快照，前台尚未切换到读版本快照，消费切换归 DR-043 / DR-031~033（TD-045）。

🟡 `evidence.body` 与 `summary_60` 分离：原文入库供检索与重算，展示层只允许渲染 `summary_60`，这是 3.6 红线在数据层的落点，不允许前端绕过。

### 3.3 数据量预估（首版）

| 表 | 首年量级 | 说明 |
| --- | --- | --- |
| `raw_review` | ~15 万 | 47 款 × 250 条 × 年度增量 |
| `evidence` | ~12 万 | 去重后 |
| `suggest_term` | ~5 万 | 百度联想每日拉取 |
| `cluster` | 数百 | 人工审核控制新增 |
| `snapshot` | ~2 万 | 每日 × 产品/簇/全局 |

🟢 这个量级用 `pg_trgm` + pgvector 足够，200 万条以上再评估独立检索引擎（A9）。

---

## 4. 指标与口径

🔴 所有数字走 SQL 或确定性代码，模型不得参与计算（3.6）。

### 4.1 双时间口径

| 口径 | 字段 | 用途 |
| --- | --- | --- |
| 业务日 | `evidence.review_date` | 前台一切统计、榜单、趋势、"数据截止日" |
| 管道日 | `task_run.finished_at` | 后台"本次新增 N 条"、任务健康度 |

🔴 前台文案禁止出现"今天/今日"，统一写"数据截止 YYYY-MM-DD"，取值为 `max(evidence.review_date)`。原因：评论 RSS 实测有 1–2 天延迟，按系统时间切窗会出现恒为 0 的空列表。

🔴 每个产品必须展示覆盖区间 `coverage_start ~ coverage_end`（闭区间天数 = `coverage_end - coverage_start + 1`）。当某产品覆盖不足 30 天，或近 30 日快照 `sample_sufficient=false` 时，页面标注"样本区间不足"并展示原因，该产品的相关指标不参与跨产品排序（DR-032 落盘，`services/public_profile.py::evaluate_sample_sufficiency`）。

### 4.2 缺口分（gap_score）

对"产品 p × 主题 t"：

```
theme_share = cnt_30d(p, t) / cnt_30d(p)                    -- 0..1
volume      = min(1, log10(1 + cnt_30d(p, t)) / 3)          -- 1000 条封顶
freshness   = 0.5 ^ (days_since_last_evidence(p, t) / 14)   -- 半衰期 14 天
unresolved  = 1.0                                            -- 一期无"已解决"信号，恒为 1，字段保留
gap_raw     = theme_share * volume * freshness * unresolved  -- 0..1
gap_score   = round(100 * gap_raw, 2)
```

簇级 `gap_score` = 簇内各产品 `gap_score` 按证据条数加权平均。

分档：**≥70 极高 / 50–69 高 / 30–49 中 / 15–29 低 / <15 观察**。

🟡 该公式首版写死，跑满两周真实日志后用分布做一次校准（目标：极高档不超过 10 个簇），校准结论写入 `docs/tech-debt.md` 对应条目。禁止在无日志依据时调参。

### 4.3 信号强度（A/B/C）

| 级别 | 判据 | 前台表述 |
| --- | --- | --- |
| A | 证据数 ≥ 10 且 涉及产品数 ≥ 3 | 强信号 |
| B | 证据数 5–9 且 产品数 2–3 | 中信号 |
| C | 其余 | 弱信号 |

### 4.4 趋势

`近 7 日条数` 对比`前 7 日条数`：变化率 > +10% 记 `up`，< −10% 记 `down`，其余 `flat`。两窗口任一侧证据数 < 3 时趋势置空并显示"—"，不做噪声放大。

### 4.5 首页排序（DR-031 落盘）

`ORDER BY gap_score DESC NULLS LAST, evidence_count DESC NULLS LAST, updated_at DESC, id ASC`，仅取 `status='published'`。`data_cutoff = max(evidence.review_date)`（业务日，不是服务器当天）。

- 后端：`GET /api/clusters` 默认 `size` 取 `config/api.yaml`（`home_page_size=20`），上限 50（`list_max_page_size`），超限 422；Redis key `demandradar:public:clusters:gap:{page}:{size}` 缓存 300s，Redis 超时/连接错误/坏 JSON 时降级直查 DB。
- 前端：`/` 为 `force-dynamic` SSR；每个 worker 进程内有首页 HTML 缓存 300s（`HOME_HTML_CACHE_TTL_MS` 可覆盖，过期 single-flight 回源，降级态缓存 5s；`frontend/lib/home-html-cache.ts`），默认 4 个 worker（`FRONTEND_WORKERS`，`frontend/cluster-server.cjs`），关闭 Next 逐请求 gzip（`compress: false`，TD-051）。Hotfix C 起档案页与需求卡页同样使用页面级 HTML 缓存（`frontend/lib/page-html-cache.ts`，默认 300s，键含查询参数，单飞重建，降级页 5s），搜索页的接口结果做 worker 内 30s 缓存（`frontend/lib/ssr-data-cache.ts`）。
- 缓存陈旧边界：首页/档案页/需求卡页两端缓存极端相位最多约 600s 陈旧（前端 300s + 后端 Redis 300s），搜索页结果最长 30s；DR-043 发布后主动失效时需同时覆盖后端 Redis 与各 worker 页面缓存/结果缓存（TD-050）。

### 4.6 竞品档案页（DR-032 落盘）

数据源：`snapshot(scope='product')` 最新快照 + `product` / `evidence` 明细；不实时重算、不新增表、不调模型。`data_cutoff = max(evidence.review_date)`。

- **样本充足判定**：`coverage_days < 30`（`coverage_lt_30d`）或快照 `sample_sufficient=false`（`evidence_lt_30`）任一成立即不足；横向对照排序：在架且样本充足（缺口分降序）→ 在架但样本不足（`sample_label="样本区间不足"`）→ 已停用（`is_active=false`、`inactive_label="已停用"`，即使样本充足也排最后），不可比行均不参与排名；停用行仍保留样本判定结果，前端优先展示停用原因（Hotfix B / D17-P3）。
- **一句话状态**：确定性模板，取近 30 日评论数、负面数、Top1 主题占比与缺口分；样本不足时前缀"样本区间不足："；无快照/无数据返回空态句。
- **主题分段**：取产品快照 `themes` 中 `cnt_30d > 0` 的主题，`share = cnt_30d / cnt_30d_total`，按 `gap_score` 降序；"未归类"残差段 = 总负面数 − 已归类负面数，占比 = 残差 / 总负面数；下钻用 `/product/{id}?theme=<id|unclassified>&rating=1-5&page=n`。
- **原声 3 条**：近 30 日、`rating ≤ 3`、`summary_60` 非空，按 `rating ASC, review_date DESC, id DESC` 取 3 条；仅返回 `summary_60`，不 SELECT `body`；整卡外链 `source_url`（`target="_blank" rel="noopener noreferrer"`）。
- **替代品流向**：同品类、同 Top 可行动主题（排除 `generic_rant`）、缺口分更低候选按缺口分升序取 3 条；候选只从在架且样本充足的产品里选（停用、覆盖不足或快照样本不足的产品不作为替代候选，D17-P3）；页面固定声明"替代候选（同品类同主题缺口推断，不是真实用户迁移数据）"（TD-052）。
- **功能缺口**：产品快照主题排除 `generic_rant` 且 `cnt_30d > 0`，按缺口分降序取 3 条，可下钻（TD-053）。
- **证据下钻 API**：`GET /api/products/{id}/evidence?theme=<id|unclassified>&rating=1-5&page=&size=`，默认 `size=20`、上限 50，`theme` 仅允许 bigint 范围正整数或 `unclassified`；无快照/无数据返回 200 空块，产品不存在 404。
- **缓存**：后端 Redis 300s 缓存 `demandradar:public:profile:{product_id}`（`config/api.yaml`；Redis 超时/连接失败/坏 JSON 降级直查 DB；证据下钻接口不缓存）**＋前端按 worker 的页面级 HTML 缓存**（Hotfix C / D17-P5：默认 300s、`PROFILE_HTML_CACHE_TTL_MS` 可调、0 关闭，缓存键含 `id + theme + rating + page + from`，过期单飞重建，降级页只缓存 5s，`frontend/lib/page-html-cache.ts`；视图改用原生 `<a>`，不走 Next 客户端路由）。两层缓存过期后运营发布不会主动失效（TD-050）。

### 4.7 需求卡页（DR-033 落盘）

数据源：`status='published'` 簇的最新 `cluster_version.snapshot`（头部四项与反证）+ 实时 `cluster_evidence JOIN evidence JOIN product`（证据链）+ `snapshot(scope='product')` 最新产品快照（参照产品）+ `config/cluster_angles.yaml`（角度模板）；不实时重算、不新增表、不调模型。`data_cutoff = max(evidence.review_date)`（全局）。

- **头部与状态**：`signal_level` A/B/C → `强信号/中信号/弱信号`；`trend` up/down/flat → `上升/下降/持平`（页面带 `↑`/`↓`/`→`）；`gap_grade` 复用 `pipeline.metrics.assign_gap_grade`；`version` 取 `ClusterVersion.version`。快照含 `category_id/theme_id` 时以此为准，null 即不回退（缺键才回退当前 `cluster` 行）。
- **缺失兜底**：`one_liner` 空显示“一句话定义待补充”；`trend` 空显示 `—` 与“趋势样本不足”；反证 `counter_evidence` 为空显示“暂无反证记录”，区块始终渲染；不返回 `scene_tags`/`audience_tags`。
- **证据链**：`GET /api/clusters/{id}/evidence?rating=1-5&page=&size=`，默认 `size=20`、上限 50，`id` 仅 bigint 范围正整数；过滤掉 `summary_60` 为空白的成员；组间按筛选后产品总数降序 → `product_id ASC`，组内 `review_date DESC → id DESC`；分页按条目进行、跨页同产品续组；只 SELECT `id/product_id/product_name/summary_60/rating/review_date/source_url`，绝不 SELECT `body`；`rating_counts` 含 `all` 与 `1`..`5`（字符串键，缺失 0），基于全簇成员、不受 `rating` 影响。分页每页最多显示 `size` 条，`total_pages = ceil(total/size)`，空结果为 0。
- **可切入角度**：读取 `config/cluster_angles.yaml`（13 主题 + `default`，条目 1–2 条）；主题 code 已配置 → 对应列表；主题为空/None → `default`；主题 code 存在但未配置 → `[]`；页面固定写“方向提示（配置模板，不是结论）”；启动时校验配置合法性。
- **同赛道参照产品**：候选须 `is_active=true`、非本簇成员、快照 `sample_sufficient=true` 且覆盖天数 ≥30、匹配簇主题（`theme_id` 优先，缺则 `theme_code`）；同主题快照条目缺失按 `gap_score=null` + “近 30 日无该主题负面记录”处理；条目存在且 `gap_score >= 簇 gap_score` 排除；排序 `gap_score ASC NULLS FIRST → product_id ASC`，最多 `cluster_reference_count=3` 个；`generic_rant`/簇主题为空/本簇缺口为空直接空数组；固定声明“参照候选（同品类同主题缺口推断，不代表已上线同类功能）”。
- **缓存**：后端 Redis 300s 缓存 `demandradar:public:cluster:{cluster_id}`（Redis 超时/连接失败/坏 JSON 降级直查 DB，写缓存失败仅 warning；证据接口不缓存）**＋前端按 worker 的页面级 HTML 缓存**（Hotfix C / D17-P5：默认 300s、`CLUSTER_HTML_CACHE_TTL_MS` 可调、0 关闭，缓存键含 `id + rating + page`，过期单飞重建，降级页只缓存 5s）；`generateMetadata` 每请求仍执行，其详情读取走独立的进程内 TTL 缓存（默认 30s、`CLUSTER_META_CACHE_TTL_MS` 可调、同键单飞、只缓存成功结果；D15 K6 修订）。发布/重发后无主动失效（TD-050）。
- **前端**：`/cluster/[id]` 为 `force-dynamic` SSR；固定区块顺序 `顶部四块 → 反证 → 证据链 → 可切入角度 → 同赛道参照 → 页脚`；`?rating=1-5&page=n` 切换证据链，切换星级重置 `page=1`，翻页保留 `rating`；非法/草稿/不存在 ID 404；接口异常显示降级视图；摘要复用 `EvidenceSummary`（≤60 字），外链 `target="_blank" rel="noopener noreferrer"`；首页 `ClusterCard` 用原生 `<a href="/cluster/{id}">`（首页 HTML 缓存使用 `renderToStaticMarkup`，不能渲染 Next 客户端 `Link`）。

### 4.8 搜索三分支（DR-034 落盘）

模块：`backend/app/search_config.py`（读取并校验 `config/search.yaml`）、`search_templates.py`（读取并校验 `prompts/conclusion.md` 12 个分段与占位符白名单）、`search_terms.py`（`intent_term` 种子读取与校验）、`search_intent.py`（纯函数：NFKC + casefold 归一、产品名/品类别名/评价词/长度信号打分与并列优先级）、`repositories/public_search.py`（产品/品类/意图词/证据聚合/簇召回/纠错写 feedback 的 SQL）、`services/public_search.py`（三分支编排、模板渲染、日志与降级）、`services/search_terms.py`（幂等灌库）、`routers/public.py`（`GET /api/search`、`POST /api/search/corrections`）、`cli.py`（`search seed-terms`）；数据表 `intent_term`（迁移 `0003`）；配置 `config/search.yaml`、`config/intent_terms.seed.yaml`、`prompts/conclusion.md`。**在线不调大模型；搜索接口响应不缓存，前端搜索页的接口结果在 worker 内缓存 30s（Hotfix C）。**

- **输入与意图判定**：`q` 去首尾空白后归一，长度 `1..100`（空→返回空态由前端处理/后端 422；>100 后端 422、前端不发请求直接显示超长提示）。信号分：产品名精确 `1.00` / 包含 `0.95` / 唯一前缀 `0.85`；品类别名精确 `0.90` / 包含 `0.85`；评价词基础 `0.90`，同时命中品类别名 `+0.10`；查询长度 `> 8` 字给 `0.65`；阈值 `min_score=0.55`，并列优先级 `product > verify_hypothesis > explore`。三类均低于阈值 → 默认走 `verify_hypothesis`，`intent_source='fallback'`、`intent_confidence=0`。
- **查竞品（product）**：返回 `product{id,name}` 与 `redirect_url=/product/{id}?from=search`；`/search?q=` 服务端直接 HTTP 307 跳转；档案页仅在 `from=search` 时于 `profile-header` 前显示 `data-testid="search-theme-change-banner"` 横幅。
- **验证假设（verify_hypothesis）**：窗口 = `[data_cutoff - 29 天, data_cutoff]`（默认 30 天，端口按全局 `max(evidence.review_date)`，不按服务器当天）；评论限定 `rating <= 3`、启用产品、已归类主题（未命中主题不参与数字聚合）。评价词经 `intent_term` 映射到主题；命中品类时限定品类，否则全品类。结论句与竞品格局句由 `prompts/conclusion.md` 的 `verify_with_category` / `verify_general` 与 `landscape_with_category` / `landscape_general` 分段模板渲染；数字来源：产品数 = 窗口内该主题有负面证据的产品数、证据数 = 窗口内该主题负面证据条数、Top 产品按条数降序（并列按 `product_id`）、格局分母 = 品类/全站启用产品数。
- **最硬证据 3 条**：同窗口、同主题、`rating <= 3`、启用产品、`summary_60` 非空；排序 `rating ASC, review_date DESC, id DESC`；仅返回 `id/product_id/product_name/rating/review_date/summary_60/source_url`，不 SELECT `body`。
- **宽泛探索（explore）**：品类别名/品类名命中 → 品类；返回品类信息、`track_judgment`（`explore_track` 分段模板：已发布簇数、最集中主题名与最高缺口分）、Top 3 已发布簇（`explore_cluster_limit=3`，按缺口分降序）。
- **簇召回与兜底**：`pg_trgm` 相似度阈值 `0.30`、Top 50（`top_k=50`）在已发布簇标题/摘要上召回；`result_cluster_limit=5`、`closest_trgm_floor=0.10`、`fallback_cluster_limit=3`；向量仅在候选不足 3 条时补充（`embedding_timeout_ms=500`，超时/不可用/维度异常直接跳过，不重试），不参与数字聚合；结果仍为空 → `closest_clusters` 取最接近 3 个簇并按缺口分排序，页面不得显示"无法理解"或空白页。
- **缺数据降级**：模板渲染所需数字缺失（无证据/无主题/无簇）→ `conclusion.fallback=true`，整句使用 `[fallback]` 文案“证据不足，请扩大搜索范围”（来自模板文件，不在 app 代码内拼文案）；`landscape` 可为 `null`。
- **性能与并发（Hotfix C，D17-P5）**：① 参考表（产品/品类/意图词/主题 + 数据截止日）在 API 进程内缓存 `reference_cache_ttl_seconds`（默认 30s，0 关闭），过期时**单飞**重建（同一进程只让一个请求查库）；② 向量补充召回等待嵌入服务前先回滚读事务、把数据库连接还给连接池；③ 搜索路由算完结果后立即 `rollback` 结束读事务再进响应/后台阶段，避免“请求握着连接等后台写日志”占满连接池；④ 搜索日志写入放响应之后的后台任务，先进进程内缓冲（上限 `search_log_max_buffer` 默认 5000，满则丢弃并计数记 warning），满 `search_log_flush_batch`（200 条）或距上次落库 ≥ `search_log_flush_interval_seconds`（1s）时合并一次事务落库（每批 ≤ 200 条，`SET LOCAL synchronous_commit = off`；已有请求在落库时其它请求不排队等锁）；应用 lifespan 启动 `search_log_flush_loop` 后台定时任务按间隔把剩余缓冲落库（每次最多连续写 `search_log_flush_max_batches_per_tick` 默认 5 批，低流量不依赖下一次搜索），停机时取消任务并尽量写完剩余批次（写库中途被取消会把本批放回缓冲重写，极端情况下可能重复少量日志）；写失败整批丢弃并计数 warning；⑤ API 默认 8 进程（`API_WORKERS`），Postgres `max_connections=200`（`POSTGRES_MAX_CONNECTIONS`）；前端档案/需求卡页面缓存与搜索页结果缓存见 §4.6/§4.7/§5。
- **关注按钮与纠错选项**：`verify_hypothesis`（兜底/证据不足页）返回 `watch_cta_enabled=true`（点击仅提示登录后开放，不写 `watch`）；`correction_enabled=true` 且 `product_options` 为启用产品 Top 50（`product_option_limit=50`）。前端纠错表单用 `crypto.randomUUID()` 生成幂等键，经 Next 同源代理 `POST /api/search/corrections` 转发；后端校验产品存在（不存在 404）、query/product_id/idempotency_key 长度与取值范围（`product_id` ≤ bigint 上限；query 与幂等键不含控制字符、孤立代理项、双向控制符、Unicode 标签字符），写 `feedback(target_type='search')`（幂等键唯一约束防重，重复提交返回同一 `feedback_id`；幂等键只在 `target_type='search'` 内判重，被其他类型占用返回 422）。**防刷为两级计数闸（Hotfix A，D17-P1）**：全站总闸始终生效（`correction_global_limit` / `_window_seconds`，默认 30 次/小时）；按客户端闸默认关闭（`correction_per_client_enabled`，默认 5 次/10 分钟），开启后客户端地址由 `resolve_client_address` 按 `correction_trusted_proxy_hops` 解析——跳数 0 时只认连接对端地址、完全不看转发头，跳数 N>0 时取 `x-forwarded-for` 倒数第 N 跳；地址只参与 HMAC（`jwt_secret`）后进 Redis 键，不落库；计数键先 `INCR` 再 `EXPIRE … NX`（Redis ≥ 7；只在键还没有过期时间时设置，不续期，每次请求都补上缺失的过期时间，不会留下永不过期的计数器）；判断顺序：幂等键判重 → 开启时先判按客户端闸、再判全站总闸（被按客户端闸拒绝的请求不占全站额度）→ 产品查询；每个时间窗内第一次被某道闸拒绝时记一条只含闸门名的 warning（`rate limit window blocked: gate=client` / `gate=global`），不重复记录；Redis 故障放行并记 warning。候选池 `content` 截断到 `correction_content_max_chars`。Next 代理转发前做入站校验（`frontend/app/api/search/corrections/route.ts`）：非同源 403、非 JSON 415、请求体超过 `CORRECTION_MAX_BODY_BYTES`（默认 2048，`.env` 经 `docker-compose.yml` 透传）413、读取中断或请求体不是合法 UTF-8 400，超限请求边读边拦不整体入内存；代理只原样转发放行头 `x-forwarded-for`，不读 `x-real-ip`、不伪造占位地址。
- **档案 7 天新增主题变化**：`GET /api/products/{id}/profile` 返回 `recent_theme_changes_7d{window_start,window_end,previous_start,previous_end,items[{theme_id,theme_name,recent_count,previous_count}],text,coverage_stale,coverage_short}`；窗口按 `data_cutoff` 向前 7 天 vs 再前 7 天；按 `recent_count DESC, theme_id ASC` 取最多 3 条 `recent_count > 0` 且 `previous_count = 0` 的主题（“新增主题”= 上一窗口 0 条、最近窗口首次出现）；`text` 由档案模板拼装，无变化返回 `暂无新增主题变化`（前端不硬编码模板原句；接口未给出文案时前端显示中性兜底，不替接口断言“没有变化”）；旧缓存缺该字段时重查。**覆盖区间前提（Hotfix A，D17-P2）**：`_coverage_flags` 用产品 `coverage_start/coverage_end` 对比两个窗口——覆盖终点早于最近窗口起点 → `coverage_stale=true`，不查新增项，文案取 `[recent_theme_changes_stale]`（说明数据止于哪天）；覆盖起点晚于上一窗口起点或覆盖终点早于最近窗口终点 → `coverage_short=true`，文案按有无新增项分别取 `[recent_theme_changes_short_items]` / `[recent_theme_changes_short_empty]`（覆盖区间 + 天数不足；无新增项时写“暂无法判断”，不再写“暂无新增”；边界不完整时退回标准文案，只留标记）；停滞优先于覆盖不足且两者互斥；未知的那一侧边界不参与判定，两侧都未知则不标记。前端横幅在 `coverage_short` 时于标题旁显示“样本区间不足”标记（复用 `SampleInsufficientBadge`）。
- **搜索日志**：每次 `/api/search` 写 `search_log`（`query/intent/result_count`；`user_id/ip_hash` 暂为 NULL），失败不阻断搜索主流程，只记 warning；90 天匿名化任务留 M4/层 3 前（TD-060）。
- **实测（2026-12-26 dev 真库/真容器）**：`喵喵记账` → product 1.0 redirect `/product/2?from=search`，`/search` 307；`记账 广告` → verify 1.0，4 款产品 224 条、喵喵记账 128 条、3 条证据（1 星 2026-12-22）、5 个相关簇（32/9/30/88/1）、`data_cutoff=2026-12-22`；`记账` → explore 0.9，记账理财 10 个已发布簇、Top3 32/9/30、最高缺口分 51.95；`asdfgh` → fallback 0，3 个最接近簇、50 个产品 option；Chrome CDP 375×812 与 1280×812 文档 `scrollWidth == innerWidth`。

---

## 5. 接口契约

🟢 全部返回 JSON，错误统一 `{code, message, trace_id}`。分页 `?page=&size=`（size 上限 50）。

### 5.1 公开接口（游客可读）

| 方法 | 路径 | 状态 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/clusters?sort=gap&page=1&size=20` | ✅ DR-031 已实现 | 榜单首页数据：默认 size 取配置（20）、上限 50（超限 422）、只读 published、不返回 `evidence.body`；响应含 `items,page,size,total,total_pages,sort,data_cutoff` |
| GET | `/api/meta` | ✅ DR-031 已实现 | 最小口径：`{data_cutoff, published_cluster_count}`；各源覆盖情况后续功能点补 |
| GET | `/api/clusters/{id}` | ✅ DR-033 已实现 | 需求卡详情：头部四块、反证、角度、同赛道参照、数据截止日；只认 published+最新 `cluster_version` 快照，草稿/归档/不存在/缺快照 404；Redis 300s 缓存；不返回 `scene_tags/audience_tags` |
| GET | `/api/export/config` | ✅ DR-054 已实现（公开） | 前端导出/分享配置：`enabled`、有效期默认/最小/最大、`share_option_days`；路径为固定路由不返回；`no-store` |
| POST | `/api/opportunities/{cluster_id}/exports` | ✅ DR-054 已实现（需登录） | 导出 Markdown/JSON/PDF 记录：返回 `{format, filename, content_type, content, exported_at}`；写 `export_log`；草稿/归档 404；关闭 503；`Cache-Control: no-store`；不含 `evidence.body` |
| POST | `/api/opportunities/{cluster_id}/shares` | ✅ DR-054 已实现（需登录） | 创建只读分享：返回一次性 `{id, token, path, expires_at}`；DB 只存 SHA-256；默认 30 天（1–90 天）；配额 20；写 `export_log` + `share_created` 审计 |
| GET | `/api/opportunities/{cluster_id}/shares` | ✅ DR-054 已实现（需登录） | 当前用户对该簇的分享列表（id/时间/active），不含 token/hash |
| DELETE | `/api/shares/{share_id}` | ✅ DR-054 已实现（需登录） | owner 或管理员撤销；幂等 204；写 `export_log(format=share_revoke)` + `share_revoked` 审计；越权 403 |
| GET | `/api/shared/opportunities/{token}` | ✅ DR-054 已实现（公开） | 只读分享：返回 `{shared, expires_at, brief}`；过期/撤销/簇非 published/无效 token 统一 404；`no-store` + `X-Robots-Tag: noindex, nofollow` |
| GET | `/api/opportunities/{cluster_id}` | ✅ DR-052 已实现 | 机会简报：判断/置信度/数据缺口、为什么现在（同品类同主题 live 计数；recent_scope/coverage_start/coverage_end/coverage_stale/coverage_short）、人群场景、替代（推断）、竞品缺口、角度、反证、验证动作、3–5 条证据；只认 published+最新快照，草稿/归档/缺快照 404；不返回 `evidence.body`；Redis 300s；`Cache-Control: public, max-age=300` |
| GET | `/api/clusters/{id}/evidence?rating=1-5&page=&size=` | ✅ DR-033 已实现 | 需求卡证据链：按产品分组、星级过滤、分页（默认 20、上限 50）；仅返回 `summary_60` 等白名单字段，不 SELECT `body`；`rating_counts` 含 all 与 1..5；不缓存 |
| GET | `/api/demand-probes?limit=20` | ✅ DR-048 已实现 | 需求探针 Top N：三模板×四源公开联想清洗聚合；`limit` 1–50；返回 `items{term,sources,source_count,best_rank,days_seen,related_evidence_count,raw_examples,first_seen,last_seen}`、独立 `total`（不受 limit 截断）、`window_days`、`data_updated_at`（业务时区）；`Cache-Control: public,max-age=300`；只读、无用户数据、不返回评论正文 |
| GET | `/api/search?q=` | ✅ DR-034 已实现 | 三分支搜索：`intent ∈ product/verify_hypothesis/explore`；`q` 归一后 1–100 字（空/超长 422）；在线不调模型；接口响应不缓存（前端搜索页结果缓存 30s）；搜索日志后台批量落库；按意图返回对应字段，低分/兜底与降级见 §4.8 |
| GET | `/api/products/{id}/profile` | ✅ DR-032 已实现（DR-034 扩展） | 竞品档案八块：头信息、状态一句话、主题堆叠条（含未归类残差）、原声 3 条、替代品流向、功能缺口、横向对照、覆盖区间声明；DR-034 新增 `recent_theme_changes_7d`（最近 7 天新增主题变化，缺字段旧缓存重查；Hotfix A 起带 `coverage_stale` / `coverage_short` 覆盖区间标记）；Hotfix B 起替代候选只取在架且样本充足的产品、对照表逐行带 `is_active` / `inactive_label`（停用排最后）；Redis 300s 缓存；不存在返回 404 |
| GET | `/api/products/{id}/evidence?theme=<id\|unclassified>&rating=1-5&page=&size=` | ✅ DR-032 已实现 | 主题下钻证据分页（默认 20、上限 50）；支持星级过滤与 `unclassified`；仅返回 `summary_60` 与外链字段，不返回 `body`；不缓存 |

🟡 统一错误体 `{code,message,trace_id}` + 响应头 `X-Trace-Id`；422/500 等由 `main.py` 统一处理，不暴露堆栈/SQL/连接串。

`/api/search` 响应骨架（实际契约，DR-034；三类意图公共字段 `query/intent/intent_confidence/intent_source/data_cutoff`）：

```json
{
  "query": "记账 广告",
  "intent": "verify_hypothesis",
  "intent_confidence": 1.0,
  "intent_source": "scored",
  "data_cutoff": "2026-12-22",
  "conclusion": {"text": "近期记账理财品类中，4 款产品出现「开屏广告与会员墙」相关抱怨，共 224 条；抱怨最多的是「喵喵记账」（128 条）。", "fallback": false},
  "landscape": {"text": "该品类 5 款在架产品中，有 4 款存在「开屏广告与会员墙」相关抱怨，其中「喵喵记账」最多（128 条）。"},
  "evidence": [
    {"id": 7, "product_id": 2, "product_name": "喵喵记账", "rating": 1, "review_date": "2026-12-22", "summary_60": "…", "source_url": "https://…"}
  ],
  "clusters": [],
  "closest_clusters": [],
  "correction_enabled": false,
  "product_options": [],
  "watch_cta_enabled": false
}
```

- `intent='product'`：返回 `product{id,name}` 与 `redirect_url=/product/{id}?from=search`；`intent='explore'`：返回 `category{id,code,name}`、`track_judgment{text,fallback}`、`clusters`（Top 3）、`closest_clusters`；`verify_hypothesis` 兜底/降级时 `intent_source='fallback'`、`conclusion.fallback=true`、`closest_clusters` 给 3 个最接近簇、`correction_enabled/product_options/watch_cta_enabled` 开启。
- `POST /api/search/corrections` 请求 `{query, product_id, idempotency_key}`（长度校验：query 1–100、product_id>0、key 8–64），响应 `{feedback_id, status}`；重复提交同一 key 返回同一 `feedback_id`，产品不存在 404，字段非法 422，超限 429。
- `conclusion/landscape/track_judgment` 文案由 `prompts/conclusion.md` 的 12 个分段（原 9 个：`fallback`、`verify_with_category`、`verify_general`、`landscape_with_category`、`landscape_general`、`explore_track`、`recent_theme_changes`、`recent_theme_changes_empty`、`theme_change_item`；Hotfix A / D17-P2 新增 `recent_theme_changes_stale`、`recent_theme_changes_short_items`、`recent_theme_changes_short_empty`）渲染；占位符白名单按分段定义在 `search_templates.ALLOWED_PLACEHOLDERS`（如 `category_name/product_count/theme_name/evidence_count/top_product/top_product_evidence_count/category_product_count/cluster_count/top_theme_name/top_gap_score/recent_days/items` 等），缺字段/空白值抛 `TemplateFieldMissing` 由服务层降级。

### 5.2 需登录的写接口（唯一游客例外：搜索纠错）

| 方法 | 路径 | 幂等 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/auth/register` | — | 自助注册普通用户（role 固定 user，自动登录；邮箱唯一，密码 8–72 字节） |
| POST | `/api/auth/login` | — | 失败 5 次锁 15 分钟（第 5 次置 locked_until、第 6 次起即使正确也 429 + Retry-After） |
| POST | `/api/auth/refresh` | — | 轮换刷新令牌（旧 session 立即撤销，新 session 7 天滑动；旧令牌再用 401） |
| POST | `/api/auth/logout` | — | 撤销当前 refresh token 并清 Cookie（幂等 204） |
| GET | `/api/auth/me` | 需 access Cookie | 当前登录用户 `{user:{id,email,role}}`；未登录/停用 401 |
| POST | `/api/favorites` | `Idempotency-Key` | 收藏已发布需求卡（唯一键 `(user_id, cluster_id)` 幂等，新建/重放都 200 同体；草稿/归档 404） |
| GET | `/api/favorites` | — | 当前用户已发布收藏 `{cluster_ids}` |
| DELETE | `/api/favorites/{cluster_id}` | 自然幂等 | 取消收藏 |
| POST | `/api/feedback` | `Idempotency-Key` | 登录用户反馈进候选池（`cluster/product/general`，1–500 字；库内键 `user:{id}:{key}`；201 新建/200 重放/409 冲突） |
| DELETE | `/api/auth/account` | 当前密码确认 | 普通用户删除本人及 favorite/feedback/user_session/watch/watch_keyword/on_demand_job，`search_log.user_id` 置空，写无个人标识删除记录并清 Cookie；管理员 403 |
| GET | `/api/watch-keywords` | — | DR-049：当前用户监控词列表（≤5 个）+ 最近命中；`max_keywords/keyword_max_chars` 由 `config/watch.yaml` 返回；`Cache-Control: no-store` |
| POST | `/api/watch-keywords` | `Idempotency-Key` | DR-049：新增监控词（2–30 字；PII/黑名单/URL/控制字符拒绝）；5 词上限、每日写配额（Redis，默认 10）、重复词幂等返回；同键不同词 409 |
| DELETE | `/api/watch-keywords/{id}` | 自然幂等 | DR-049：仅本人；不存在/越权 404；删除计入每日写配额 |
| GET | `/api/live-probe?q=` | — | DR-050：仅登录；四源并行公开联想、3s 总预算、Redis 缓存/分钟+小时限流/429+403 熔断；只返回词条与来源，不写库、不写搜索日志；`no-store` |
| POST | `/api/on-demand-jobs` | — | DR-051：创建异步补采任务返回 202；1 活跃/人、3 次/日、全局 50/日；`Idempotency` 不承诺，重复点击可能新建（TD-102） |
| GET | `/api/on-demand-jobs` | — | DR-051：本人最近任务列表（含 `poll_seconds`）；过期任务不返回 |
| GET | `/api/on-demand-jobs/{id}` | — | DR-051：owner-only；queued/running/success/partial/failed 与 ≤20 条摘要；7 天过期 404；不返回评论正文 |
| POST | `/api/search/corrections` | 请求体 `idempotency_key` | **游客例外（DR-034 K6）**：写 `feedback(target_type='search')` 候选池；字段白名单 + 产品存在性 404 + 幂等键唯一（限 `search` 类型内判重）+ 两级计数闸限流（全站总闸默认 30 次/小时始终生效；按客户端闸默认关闭，开启后按可信跳数解析地址；Redis 故障放行；Hotfix A / D17-P1）；Next 同源代理 `frontend/app/api/search/corrections/route.ts` 做来源/内容类型/请求体大小校验后转发 |

### 5.3 后台接口（`role='admin'`，内网）

`/api/admin/clusters/{id}/publish`、`/api/admin/clusters/{id}/merge`、`/api/admin/clusters/{id}/split`、`/api/admin/clusters/{id}/draft`、`/api/admin/tasks`、`/api/admin/tasks/{source}/rerun`（JSON `{date:"YYYY-MM-DD"}`）、`/api/admin/logs`、`/api/admin/feedback`（DR-042 只读 pending 列表，默认 20/最大 100）、DR-043：`GET /api/admin/clusters`、`GET /api/admin/clusters/{id}`、`PATCH /api/admin/clusters/{id}`、`POST /api/admin/clusters/{id}/publish|unpublish|archive|merge|split`（状态机/门禁/行锁/审计，详见 §8 DR-043 细节）；DR-044：`GET/POST /api/admin/themes`、`PATCH /api/admin/themes/{id}`、`POST /api/admin/themes/dryrun`、`GET /api/admin/themes/export`、`GET/POST /api/admin/intent-terms`、`PATCH /api/admin/intent-terms/{id}`、`POST /api/admin/intent-terms/dryrun`、`GET /api/admin/intent-terms/export`（校验/试跑只读/审计/参考缓存刷新，详见 §8 DR-044 细节）；DR-045：`GET /api/admin/tasks`、`POST /api/admin/tasks/{source}/rerun`、`GET /api/admin/logs`、`POST /api/admin/logs/generate`（详见 §8 DR-045 细节）；DR-049：`GET /api/admin/watch-keywords`、`PATCH /api/admin/watch-keywords/{id}`（禁用/启用，写审计，不删除用户词）；DR-053：`GET /api/admin/evidence-tags?status=&tag_type=&limit=`、`PATCH /api/admin/evidence-tags/{id}`（批准/拒绝）、`POST /api/admin/evidence-tags/merge`（同义合并；均写审计并失效公共缓存）。

🔴 发布门禁在服务端判定：`evidence_count ≥ 5 且 product_count ≥ 3`，不满足返回 422 并说明缺哪一项；前端置灰只是提示，不能作为唯一拦截。

---

## 6. 页面与路由

| 路由 | 页面 | 渲染 |
| --- | --- | --- |
| `/` | 榜单首页：Top 20 需求簇 + 搜索框 + 数据截止日 | SSR（`force-dynamic`）+ 4 workers + 前端页面 HTML 缓存 300s + 后端 Redis 300s；关闭逐请求 gzip（TD-051） |
| `/product/[id]` | 竞品档案页（八块固定顺序 + 同页主题/星级分页下钻） | DR-032 已实现：`force-dynamic` SSR + 后端 Redis 300s 缓存 + 前端页面级 HTML 缓存 300s（Hotfix C，按查询参数区分缓存键）；非法/不存在 ID 返回 404；接口异常显示降级视图；DR-034 扩展：`?from=search` 时在 `profile-header` 前显示 `search-theme-change-banner`（最近 7 天新增主题变化），直接访问不显示 |
| `/cluster/[id]` | 需求卡页（顶部四块 + 反证 + 证据链 + 可切入角度 + 同赛道参照 + 页脚版本） | DR-033 已实现：`force-dynamic` SSR + 后端 Redis 300s 缓存 + 前端页面级 HTML 缓存 300s（Hotfix C，元数据读取另有进程内 TTL 缓存）；同页 `?rating=1-5&page=n` 筛选/分页；非法/草稿/不存在 ID 返回 404；接口异常显示降级视图 |
| `/opportunity/[id]` | 机会简报（判断 + 置信度 + 证据 + 竞品 + 验证动作） | DR-052 已实现：`force-dynamic` SSR + 页级 HTML 缓存 300s（`OPPORTUNITY_HTML_CACHE_TTL_MS`）；首屏判断条；需求卡入口；非法/草稿/缺快照 404；接口异常降级不裸报错；DR-054 增加操作条（导出/复制/打印/分享） |
| `/opportunity/[id]/print` | 打印视图（存为 PDF） | DR-054：需登录（游客跳登录）；`force-dynamic`；`print:hidden` 隐藏导航/页脚/按钮；`PrintTrigger` 记录 pdf 导出并可点击打印 |
| `/share/opportunity/[token]` | 只读分享页 | DR-054：公开只读；`force-dynamic`；`noindex,nofollow`；复用 `OpportunityBriefView` 的 `readOnly` 模式（无操作条）；失效统一 404 |
| `/search?q=` | 搜索结果页（三分支同页不同块） | ✅ DR-034 已实现：`force-dynamic` SSR，保留正常水合（关注按钮/纠错表单可交互）；接口结果在 worker 内缓存 30s（`SEARCH_RESULT_CACHE_TTL_MS`，只缓存成功结果，Hotfix C）；空 `q` 显示 `search-empty`、`>100` 字前端不发请求显示 `search-too-long`（后端也 422）；product 服务端 307 到 `/product/{id}?from=search`；verify 首屏 `search-conclusion` → 3 条 `search-evidence-item`（外链 `target="_blank" rel="noopener noreferrer"`）→ `search-landscape` → 簇卡片；explore 显示 `search-track-judgment` + Top3；兜底显示 `search-conclusion-fallback` + `closest-clusters` + `watch-cta`（点击提示登录后开放）+ `search-correction` 表单（Next 同源代理 `/api/search/corrections`）；降级态不显示裸报错；页面不出现“今天/今日/无法理解”；`/search` 空白页已替换 TD-048 |
| `/admin/*` | 运营后台 | SSR + 客户端交互，强制登录；DR-043 `/admin/clusters` 列表与 `/admin/clusters/[id]` 审核工作台；DR-044 `/admin/themes` 词表配置双 Tab（主题/意图词编辑、试跑、保存、导出）；DR-045 `/admin/tasks` 任务监控 + 手动补跑 + 更新日志（立即生成）；DR-053 `/admin/tags` 结构化标签审核（待审核/批准/拒绝/合并），均不缓存带管理员身份的页面 |
| `/demand` | 需求探针 Top 20（DR-048） | 只读公开页；`Cache-Control` 由 `/api/demand-probes` 300s 控制；首屏固定“搜索意图覆盖，不是搜索量” |
| `/account/watches` | 监控词管理（DR-049） | 登录后可用；列表/新增/删除/最近命中；游客跳登录；不公开、不缓存用户数据 |
| `/search?q=` 旁路（DR-050/051） | 实时联想 + 补采面板 | 仅在 verify fallback/explore 空态、登录用户点击后请求；不进入搜索 SSR 首屏；补采为 202 异步轮询，结果 7 天内可见 |

🔴 首屏必须出现结论，折叠区只放扩展结果。竞品档案页八块顺序固定：头信息 → 一句话状态 → 主题堆叠条 → 原声 3 条 → 替代品流向 → 功能缺口 → 横向对照 → 覆盖区间声明。

🟡 SEO：`/product`、`/cluster` 输出 `sitemap.xml` 与结构化数据，`/search` 加 `noindex`。

---

## 7. RAG 管线（在线只做检索与拼装）

| 环节 | 本期做法 | 参数 |
| --- | --- | --- |
| 切块 | 不切块，一条评论一个证据单元 | `evidence.max_chars=300`（超长截断后嵌入） |
| 嵌入 | bge-m3 1024 维，批大小 ≤ 8 | `BGE_M3_ENDPOINT`、超时 60s、重试 2 次 |
| 召回 | ① SQL 结构化过滤（品类/产品/时间窗/主题，**必走**）② `pg_trgm` 三元组召回（必走）③ pgvector 仅在候选不足 3 条时补充（超时 500ms/失败/维度异常直接跳过，不重试；查询嵌入不缓存） | `trgm.threshold=0.30`、`top_k=50`、`embedding_timeout_ms=500`、`closest_trgm_floor=0.10`（`config/search.yaml`） |
| 重排序 | 规则排序：验证假设的证据按 `rating ASC, review_date DESC, id DESC`（1 星最硬优先）、簇按缺口分降序；不做模型重排、不做向量打分加权 | `config/search.yaml`；与旧公式差异见 ADR-14 |
| 生成 | **不调模型**，模板渲染结论一句话 / 格局 / 赛道句 / 档案 7 天变化 | `prompts/conclusion.md`（12 分段 + 占位符白名单；含数据停滞与覆盖不足有/无新增项三个提示分段） |
| 校验 | 启动时校验模板文件、分段齐全、占位符白名单；渲染时缺字段/空值抛 `TemplateFieldMissing`，结论整句降级为模板 `[fallback]`“证据不足，请扩大搜索范围”；数字全部来自 SQL，不调模型 | 硬约束 |

🔴 与说明书 §5.3 的差异说明：说明书预留了"在线解释兜底链路（SSE + LLM）"，经 2026-12-15 决策**一期不启用**。原因：外部 MaaS 是公网 API，首 token P95 1.5s 不可控；每次搜索都产生成本；且一期在线链路无幻觉护栏的收益。SSE 接口位保留在 `/api/search/explain`，默认 404，二期再开。

🟡 离线侧模型调用点只有两处：①证据摘要压缩到 60 字（批处理，每批 20 条）②簇的一句话定义候选生成（运营采纳才算）。两处都要求输出 JSON，带 schema 校验与失败重试 1 次。

---

## 8. 鉴权与权限矩阵

| 能力 | 游客 | 注册用户 | 运营（admin） |
| --- | --- | --- | --- |
| 浏览榜单/档案/需求卡 | ✅ | ✅ | ✅ |
| 搜索 | ✅ | ✅ | ✅ |
| 收藏、反馈 | ❌ | ✅ | ✅ |
| 搜索纠错（搜索页“这其实是某产品”提交） | ✅（DR-034 K6 唯一游客写例外） | ✅ | ✅ |
| 监控词（DR-049） | ❌ | ✅（本人 ≤5 词、每日写配额） | ✅ |
| 实时联想 / 异步补采（DR-050/051） | ❌ | ✅（补采本人可见、7 天） | ✅ |
| 后台上传/合并/发布簇 | ❌ | ❌ | ✅ |
| 主题词表、任务补跑 | ❌ | ❌ | ✅ |
| 后台禁用监控词（DR-049） | ❌ | ❌ | ✅ |

🔴 令牌：access 2h（内存/Cookie，`httpOnly`+`SameSite=Lax`）、refresh 7d 落 `user_session`（存 `token_hash`，支持撤销）。密码 `bcrypt cost=12`。`Secure` 标记由 `COOKIE_SECURE` 环境变量控制，本期默认 `false`（无 HTTPS），已在 `tech-debt.md` 登记。

🟡 单租户、两角色，不做权限矩阵配置化。后台接口全部在 `/api/admin` 前缀下，中间件统一校验角色，禁止在业务函数里各写一遍。

🟢 **DR-041 落地细节**：
- **令牌形态**：access 为 HS256 JWT（`JWT_SECRET`，claims `sub/role/typ/iat/exp/jti`，有效期 `ACCESS_TOKEN_MINUTES`=120 分钟），Cookie `dr_access`（`Path=/`、HttpOnly、SameSite=Lax、`Secure=COOKIE_SECURE`）；refresh 为 `secrets.token_urlsafe(32)` 不透明随机串，Cookie `dr_refresh`（`Path=/api/auth`、7 天、HttpOnly、SameSite=Lax、Secure 同上），`user_session.token_hash` 只存 SHA-256 hex；刷新时原子 `UPDATE ... WHERE token_hash=? AND revoked_at IS NULL AND expires_at>now RETURNING user_id` 撤销旧行并新建 7 天会话行（旧令牌重放 401；用户停用 403 并撤销）。
- **登录锁定**：`config/auth.yaml` 的 `max_failed_logins=5` / `lock_minutes=15`；第 5 次错误置 `locked_until=now+15min`（仍 401），锁定窗口内即使密码正确也 429 + `Retry-After`；到期自动解锁清零，成功登录清零；未知邮箱也执行一次 dummy bcrypt 对比避免时序差异；未知邮箱/错误密码同一 401 文案；停用用户凭据正确 403。
- **注册与管理员**：`POST /api/auth/register`（K1=A）写 `app_user(role='user', bcrypt cost 12)` 并自动登录；管理员用 CLI `python -m app.cli users ensure-admin`（复用 `resolve_operator_admin` 与 `.env` 的 `ADMIN_EMAIL`/`ADMIN_INIT_PASSWORD` 幂等引导，不在 API 启动自动创建）。
- **`/api/admin/*` 中间件**（`main.py`）：对 `path == /api/admin` 或前缀 `/api/admin/`：无/无效/过期 access → 401；按 `sub` 查库（每请求一次）校验 `is_active=true` 且 `role='admin'`；已删除用户（查无此人）→ 401 + 审计 `reason=user_missing`（role=null）；停用/非管理员 → 403；查库异常 → 503 统一错误体 + 审计 `result=error, reason=guard_unavailable`（不返回裸 500）；所有拒绝写审计日志 `admin_access_denied`（含 user_id/role/method/path/reason/trace_id，不含 Cookie/令牌/邮箱）；管理员放行到路由（DR-041 尚无后台业务路由，未实现路径 404；DR-043 起自动受保护）。
- **审计日志**：`logs/audit.jsonl`（`config/auth.yaml` 的 `audit_log_path`，JSON Lines 仅追加；字段 `ts/event/result/user_id/role/method/path/reason/trace_id`；写入失败只记 warning 不阻断业务）；事件 `login_success/login_failure/login_locked/refresh_success/refresh_rejected/logout/register_success/admin_access_denied/account_delete_failure/account_delete_locked/account_deleted`；缺少 refresh Cookie 的刷新请求（如游客公开页初始探测）返回 401 但不写 `refresh_rejected`，避免匿名流量放大审计文件。
- **前端接入**：认证请求全部经 Next 同源代理 `/api/auth/[action]`（只允许 login/logout/refresh/register/me；来源/JSON/体积上限 `AUTH_MAX_BODY_BYTES` 默认 4096/严格 UTF-8 校验；`refresh`/`logout` 按契约允许空 body 且可不带 Content-Type；透传 Cookie 与 Set-Cookie，204 响应无 body；代理本地拒绝与转发响应均带统一错误体/trace_id 且 `Cache-Control: no-store`）；后端 `/api/auth` 及子路径响应统一加 `Cache-Control: no-store`。页面 `/login`、`/register`、最小 `/admin` 壳（未登录跳 `/login?next=/admin`、普通用户 403 文案、管理员看到“后台功能建设中”+ 退出）；公开页面（首页/档案页/需求卡/搜索）的渲染与缓存不改，登录入口与收藏按钮随 DR-042。登录成功跳转只接受站内绝对路径（`safeNextPath`）。

🟢 **DR-042 落地细节（收藏 / 反馈 / 删除用户 / 自动刷新）**：
- **登录依赖**：`deps/auth.py::require_active_user`（读 `dr_access` → 验签 → 按 `sub` 查库启用）；缺失/无效/过期/已删/停用统一 401 `unauthorized`；`main.py` 增加 `AuthError` 统一异常处理器；`/api/favorites`、`/api/feedback` 与 `/api/admin/*` 响应加 `Cache-Control: no-store`。
- **收藏**：`POST /api/favorites` 必填 `Idempotency-Key`（8–64 安全字符）；仅 `status='published'` 可收藏（草稿/归档/不存在 404）；`(user_id, cluster_id)` 唯一键幂等，冲突时读回已有行，新建/重放均 200 同体；`DELETE /api/favorites/{id}` 自然幂等 204；`GET /api/favorites` 返回当前用户已发布收藏 ID。
- **反馈**：`POST /api/feedback` 登录用户写 `feedback(status='pending')`；目标类型 `cluster/product/general`，cluster 仅 published、product 仅启用；内容 trim 后 1–500 字并拒绝控制字符/双向控制符/标签字符；库内幂等键 `user:{user_id}:{client_key}`，同键同 payload 200 重放、不同 payload 409 `idempotency_conflict`；新建 201。`GET /api/admin/feedback` 只读 pending（默认 20、最大 100）由既有 `/api/admin/*` 中间件保护；`/admin` 页面服务端展示“待处理反馈”；内容允许换行/制表符，其余控制字符与双向控制符/标签字符拒绝。
- **删除用户**：`DELETE /api/auth/account` 校验当前密码（bcrypt）；管理员 403 `admin_account_delete_forbidden`；密码确认失败沿用登录失败计数/锁定（5 次/15 分钟）并写 `account_delete_failure/account_delete_locked` 审计，成功写 `account_deleted` 审计（含 user_id）；普通用户单事务删除 favorite/feedback/user_session/watch 及 app_user（`search_log.user_id` FK SET NULL 匿名化），提交后写 `logs/account_deletions.jsonl`（`ts/favorites_deleted/feedback_deleted/sessions_revoked/watch_deleted`，无 user_id/邮箱/IP/令牌），清双 Cookie；失败回滚，密码错误 401。
- **缓存页交互**：`HomePageView`/`ProductProfileView`/`SearchPageView`/`ClusterDetailView` 只加无用户态占位容器（`data-auth-nav-slot`、`data-favorite-slot`、`data-feedback-slot`）；页面外层挂 `SitePortals`（客户端 Portal）注入 `AuthNav`/`FavoriteButton`/`FeedbackEntry`；HTML 缓存仍共享、不含用户态。
- **同源代理**：`/api/favorites`、`/api/favorites/[clusterId]`、`/api/feedback`、`/api/auth/account` 复用同源/JSON/体积/UTF-8 校验与统一错误体/trace_id；`/api/auth/session-refresh` 供 `/admin`、`/account` SSR 续期（refresh Cookie Path=/api/auth，请求本身不带它）。
- **自动刷新（TD-083）**：`lib/auth-client.ts::authFetch` 401 时单飞调用 `/api/auth/refresh` 并重试一次；`proxy.ts` 对 `/admin`、`/account` 在 `/api/auth/me` 401（含无 access Cookie 的真实过期场景）时跳 `/api/auth/session-refresh` → 刷新回写 Set-Cookie → 带 `auth_refreshed=1` 防循环标记跳回原地址；guest/刷新失败由页面跳登录；`authFetch` 只对 `code=unauthorized` 的 401 刷新。
- **配置**：新增 `config/feedback.yaml`（`feedback_min_chars`/`feedback_max_chars`/`idempotency_key_min`/`idempotency_key_max`/`admin_list_default_limit`/`admin_list_max_limit`）与 `feedback_config.py` 启动校验；`config/auth.yaml` 新增 `account_deletion_log_path: logs/account_deletions.jsonl`。

🟢 **DR-043 落地细节（后台簇审核发布 / 双态 / 缓存失效）**：
- **双态模型**：`cluster` 行是工作副本；最新 `cluster_version.snapshot` 是生产只读视图。`services/cluster_admin.py` 所有写操作对目标簇 `SELECT ... FOR UPDATE` 行锁、单事务提交；`routers/admin_clusters.py` 复用 `/api/admin/*` 中间件，管理员 id 由中间件查库后写入 `request.state.admin_user_id`，`deps/auth.py::require_admin_actor` 读取（缺失 401 兜底）。
- **状态机**：`draft→published`（发布）、`published→published`（重新发布，version+1）、`published→draft`（下架回草稿）、`published→archived`（归档终态）；`archived` 不可再发布/下架/编辑/合并拆分；`draft→archived` 手动归档 409；非法转移统一 409 `invalid_transition`；合并/拆分仍仅 draft 且同品类同主题（复用 DR-022 `merge_clusters/split_cluster`）。
- **发布门禁与快照**：真实成员统计证据 ≥5、产品 ≥3，不满足 422 `publish_blocked` + `reasons`（消息沿用“证据不足 5 条（当前 N 条）”“覆盖产品不足 3 款（当前 N 款）”）；快照新增 `evidence_ids`（升序冻结成员）；发布写 `cluster.published_by/published_at` 与 `cluster_version.published_by/published_at`；审计事件 `cluster_updated/published/unpublished/archived/merged/split` 写 `logs/audit.jsonl`（`reason` 记录 cluster_id/version/status 摘要）。
- **前台读快照**：首页 `repositories/clusters.py::list_published_clusters_page/count_published_clusters` 与搜索 `repositories/public_search.py` 的簇查询全部 JOIN 最新 `cluster_version`，展示字段（标题/一句话/缺口/趋势/信号/计数/覆盖/分类主题归属）只从 snapshot 读取（排序按快照 gap/evidence/发布时间）；需求卡详情继续读最新快照，证据链成员改读快照 `evidence_ids`（旧快照缺键回退实时 `cluster_evidence`）；缺快照的 published 簇一律不返回。`list_published_clusters` 保留给既有测试/内部只读工具。
- **后台页面**：`/admin/clusters`（状态 Tab/搜索/分页/门禁缺口）、`/admin/clusters/[id]`（`AdminClusterWorkbench`：字段编辑、成员摘要勾选、版本历史、发布/重新发布/下架/归档/合并/拆分；按钮门禁置灰只是提示，服务端强制判定）；`/api/admin/[...path]` 同源代理复用 `lib/engagement-proxy.ts`；`/admin` 增加入口。
- **缓存失效（TD-050）**：`services/cache_invalidation.py::invalidate_public_caches` 在发布类操作提交后删除三类 Redis 公共缓存 key（`cache_key_prefix`/`profile_cache_prefix`/`cluster_cache_prefix` 前缀 SCAN 删除）并向 `config/api.yaml` 的 `cache_invalidate_channel`（默认 `demandradar:cache:invalidate`）PUBLISH `{scope:"public",reason,cluster_id}`；失败只 warning 不阻断业务（退化为 TTL 300s，TD-085）。前端 `instrumentation.ts` 在每个 Node worker 启动 `lib/cache-invalidation.ts` 订阅该频道，收到消息清空 `globalThis` 上的页面 HTML/首页 HTML/SSR 数据/SSR 单飞缓存；`docker-compose.yml` 为 frontend 透传 `REDIS_URL` 与 `CACHE_INVALIDATE_CHANNEL`，`package.json` 新增 `redis` 依赖。
- **配置**：`config/cluster.yaml` 新增 `admin_list_default_page_size=20`、`admin_list_max_page_size=100`、`admin_title_max_chars=80`、`admin_one_liner_max_chars=60`、`admin_tags_max_items=10`、`admin_tag_max_chars=30`（`pipeline/cluster_config.py` 校验）；`config/api.yaml` 新增 `cache_invalidate_channel`；无新迁移。

🟢 **DR-044 落地细节（词表配置 / 试跑 / 参考缓存刷新）**：
- **主题词表 CRUD**：复用 `theme` 表无迁移；`services/vocab_admin.py` 校验 code（匹配配置 `theme_code_pattern` 默认 `^[a-z][a-z0-9_]{1,40}$`、唯一、创建后不可改）、名称/关键词（去重、≤200、单个≤50 字符）/正则（≤20 条、单条≤200 字符、编译错误/数字或命名反向引用/被量词修饰且内部含量词或分支的分组/超过 1 个无界量词（*、+、{m,}）/Unicode 控制与格式字符拒绝）、优先级 0–1000、父级存在且不成环且深度 ≤5；PATCH 显式 null 与无实际变更返回 422；软停用 `is_active=false` 不物理删除；保存写 `logs/audit.jsonl`（`theme_created/theme_updated/theme_dryrun`），不自动重跑历史归类，`classify_pending` 每次现查 DB 使下次归类生效。
- **主题试跑**：`POST /api/admin/themes/dryrun` 接受完整草稿规则列表（schema 上限 300 条；配置限总关键词 ≤1500、总正则 ≤100），取最近 `dryrun_evidence_limit=1000` 条证据（`review_date DESC, id DESC`），当前 DB 规则与草稿规则共用 `pipeline/theme_match.py::compile_rules/classify_text` 纯函数；返回 `sample_size/before/after/newly_matched/lost_matched/changed_theme`（计数 + 每桶 ≤20 条样例，仅 `summary_60`，绝不返回正文；`by_theme` 含各主题改前/改后计数）；计算在线程中执行并设 `dryrun_timeout_seconds=2.5` 超时（超时 504 并 rollback；注意 Python re 回溯持 GIL 时线程无法被真正中断，残余风险见 TD-027），新主题草稿按大于现有 id 的正数参与平局仲裁；严格只读：查询后 `await session.rollback()`，不写业务表，仅追加 `theme_dryrun` 审计日志。
- **意图词表 CRUD/试跑**：`intent_term` 支持列表/新建/编辑/软停用；`evaluative` 不允许 `category_id`，`category` 必填且品类存在；权重 0.01–1.00（拒绝 NaN/Inf）；`(term_type, term)` 唯一；PATCH 显式 null/无实际变更 422；保存写 `intent_term_created/updated` 审计。试跑取最近 1000 条 `search_log.query`（`created_at DESC, id DESC`），草稿词条上限 500（`dryrun_intent_terms_max`），当前 DB 词表与草稿词表分别喂给 `search_intent.evaluate_intent`（复用产品/品类/主题参考表），在线程中计算并设 2.5s 超时，返回改前/改后意图分布、`changed_count` 与截断样例，严格只读零写入。
- **参考缓存主动刷新（TD-075）**：`public_search.py` 新增代际计数 `_reference_generation` 与 `invalidate_reference_cache()`；`_reference_inputs` 在加载前捕获代际，加载完成代际变化则丢弃回写，避免在途旧快照污染缓存；`services/reference_invalidation.py::publish_reference_invalidation` 向 `demandradar:cache:invalidate` PUBLISH `{scope:"reference"}`（1s 超时，失败只 warning 返回 False）；API lifespan 启动 `reference_invalidation_loop` 每进程订阅并在收到 `reference` 时清缓存（断线 2s 重连、错误日志 60s 限频、`socket_timeout=None`/`health_check_interval=15`/`socket_keepalive=True`、取消时 `aclose`）；意图词保存后先清本进程缓存再发布。前端 `lib/cache-invalidation.ts::handleInvalidationMessage` 对 `public`/`reference` 都调用 `clearLocalPublicCaches()`（含搜索页 SSR 短缓存），保证多 worker 下一次搜索立即生效；Redis 故障退化 30s TTL（TD-086）。
- **导出**：`GET /api/admin/themes/export` 与 `/api/admin/intent-terms/export` 返回 `{exported_at, themes|terms}` 当前 DB 内容（含停用项），写 `vocab_exported` 审计；后台按钮下载 JSON，DB 仍唯一真相。
- **后台页面/代理**：`/admin/themes` 服务端读 Cookie + 内部 API 取首屏数据，`VocabAdminWorkbench` 双 Tab 编辑/试跑/保存/导出；`/admin` 增加入口；`/api/admin/[...path]` 白名单 `clusters|themes|intent-terms`，代理请求体上限默认提高至 1 MiB（`ADMIN_MAX_BODY_BYTES`，容纳词表全量草稿试跑）；`config/vocab_admin.yaml` 配置试跑条数/字段上限/权重区间，启动 `_bootstrap()` 校验；无新迁移。
- **配置**：新增 `config/vocab_admin.yaml`（`dryrun_evidence_limit=1000`、`dryrun_query_limit=1000`、`dryrun_sample_limit=20`、`dryrun_timeout_seconds=2.5`、`dryrun_theme_total_keywords_max=1500`、`dryrun_theme_total_regex_max=100`、`dryrun_intent_terms_max=500`、`theme_code_pattern="^[a-z][a-z0-9_]{1,40}$"`、`theme_keywords_max=200`、`theme_keyword_max_chars=50`、`theme_regex_max=20`、`theme_regex_max_chars=200`、`theme_name_max_chars=40`、`theme_parent_max_depth=5`、`theme_priority_min/max=0/1000`、`intent_term_max_chars=30`、`intent_weight_min/max=0.01/1.00`）。

🟢 **DR-045 落地细节（任务监控 / 手动补跑 / 更新日志）**：
- **任务监控**：`config/tasks.yaml` 配置 `monitor_tasks`（`key/source/task_name/label/kind/rerun_enabled`）与阈值 `alert_fail_streak=3`/`recent_runs_limit=20`/`update_log_history_limit=30`/`update_log_max_limit=100`/`backfill_stale_minutes=60`；`services/task_monitor.py::list_task_monitor` 实时聚合 `task_run`（最近一次按 `started_at DESC, id DESC`、耗时 = finished-started、新增/状态/失败原因截断 500 字）+ `task_state`（覆盖区间/最后成功时间）；连续失败按 live `task_run` 序列计算（failed/degraded 计失败、partial 中性、success 清零、running 忽略），达到阈值 `alert=true` 并调用 `services/notifications.py::dispatch_task_alert` 写 warning 日志（同一任务项同一最近失败运行（failed/degraded）id 进程内去重，`last_run_id` 为该失败运行 id；**告警在查询任务监控/看板时评估，不是任务落库同步钩子**；D12：只预留 `notification_channel` 空表与接口，不发外部请求）。
- **手动补跑（backfill）**：迁移 0004 给 `raw_review`/`task_run` 加 `env`（live/backfill）、`task_run` 加 `target_date`；`POST /api/admin/tasks/{source}/rerun` 仅支持 `appstore_review`，日期严格 `YYYY-MM-DD` 且 ≤ 业务时区今天；`services/backfill.py::start_backfill` 先落 `task_run(env=backfill,target_date,status=running)`（部分唯一索引 `uq_task_run_backfill_running` 防同源同日期并发，重复 409），再 `asyncio.create_task` 后台执行 `run_backfill_job`：逐产品拉 RSS，只保留目标业务日条目，遇到更旧页停止，写 `raw_review(env=backfill)`；随后 `normalize_backfill_raw_ids` 只归一化本批 raw 为 `evidence(env=backfill)`；不改 live `task_state` 游标/失败计数，但会把产品覆盖区间变化同步到 `task_state.coverage_start/end`；超时 running 由 `recover_stale_backfill_runs` 标 failed（TD-087）；补跑失败（含归一化异常）强制标 task_run failed 且不计入 live fail_streak。
- **更新日志**：`daily_update_log`（`log_date` 唯一）由 `services/update_log.py::write_daily_update_log` 按业务时区当日边界确定性 SQL 生成：`data_cutoff=max(evidence.review_date)`；`source_added` 统计 `env='live'` 且 `ingested_at` 当日的 evidence 按 source 分组（排除 backfill），并叠加 `suggest_term.fetched_date=业务日` 的联想词数；已配置采集源补 0；`new_clusters` 当日 `cluster.created_at` 数；`published_clusters` 当日 `cluster_version.published_at` 的不同 `cluster_id` 数；upsert 幂等；提交后 `invalidate_public_caches(reason="update_log")`；后台 `POST /api/admin/logs/generate` 与 CLI `logs generate` 都写审计 `update_log_generated`（CLI role=cli、path=cli:logs generate、user_id=null）并复用同一 service，DR-046 step 8 已自动调用。
- **公开与页脚**：`GET /api/update-log/latest` 返回最新 `daily_update_log`（`{item|null}`，无用户/评论数据）；前端 `lib/api.ts::getLatestUpdateLogCached`（30s SSR 缓存，随公共失效清空）供首页/档案页/需求卡/搜索页页脚显示 `数据截止 + 各源新增 + 新建簇 + 发布簇`，与后台 `/admin/tasks` 更新日志表读同一行；无日志时页脚不编造数字；有日志时页脚“数据截止”取日志行的 `data_cutoff`（与后台日志一致；若新证据入库但尚未重新生成日志，页脚可能落后于页面正文的实时截止日，属每日日志口径的已知取舍，DR-046 每日生成后保持一致）。
- **后台页面/代理**：`/admin/tasks` 服务端鉴权 + `AdminTasksWorkbench`（任务监控表、补跑表单、更新日志表/立即生成、最近运行）；`/admin` 入口；`/api/admin/[...path]` 白名单扩展 `tasks|logs`；审计 `task_rerun_requested`/`update_log_generated`；无新公开页面。
- **配置**：新增 `config/tasks.yaml` + `tasks_config.py`（`_bootstrap` 加载校验，重复 key/非 appstore rerun/区间错误不启动）。

🟡 搜索纠错（`POST /api/search/corrections`）是权限矩阵唯一的游客写例外（DR-034 K6）：仅允许提交“搜索词→产品”纠错，字段白名单 + 产品存在性 + 幂等键 + 两级计数闸限流（全站总闸始终生效，按客户端闸默认关闭；Hotfix A / D17-P1），写入 `feedback` 候选池待运营；不返回任何用户数据，不改变收藏/反馈（普通）需登录的规则。

---

## 9. 任务编排

```
03:00 scheduler 触发 daily_collect
  1. refresh_products     复查产品列表与评分（iTunes Search，12 次请求）
  2. collect_reviews      逐产品拉评论 RSS（47 款 × ≤5 页）
  3. collect_suggest      百度联想（品类词 + 主题词，去重后约 200 次请求）
  4. normalize_and_dedup  归一化日期、截断、去重、写 evidence
  5. embed_pending        批量嵌入（批 ≤8，失败入待处理队列）
  6. classify_themes      主题归类（规则优先，未命中入候选池）
  7. cluster_and_metrics  归簇 + 指标 + 快照
  8. write_daily_log      更新日志（数据截止日、各源新增、新建/发布簇数）
```

🟡 五任务串行（2、3 可并行但串行更省内存），原经验预算 40 分钟；每步写 `task_run`，失败按源熔断（连续 3 次告警），断点续跑依赖 `task_state.cursor`。

🟡 **实际预算（M2 收口 TD-025 决策）**：CPU 形态 bge-m3 实测 1.5–3.0 条/秒，1.05 万条约 58 分钟，比 40 分钟经验预算慢；接受 **1–2 小时夜跑窗口**，03:00 起跑仍可在天亮前完成；GPU / TEI 参数调优留二期，不阻塞本期。

🔴 回填（A6）：`env='backfill'`，**按每款产品 RSS 的实际覆盖区间**执行，不写死 30 天；回填数据不计入"本次新增"，前台统计照常计入（它是真实历史评论）。回填与 live 在 `evidence.env` 上可区分，报表可分离查看。

🟢 **DR-045 已落地的任务编排能力**：任务监控实时聚合 `task_run/task_state`；手动补跑仅 `appstore_review`（异步后台 + `task_run.env=backfill/target_date`，按目标业务日过滤 RSS，`raw_review/evidence.env=backfill`，只归一化本批）；更新日志 `write_daily_update_log` 提供后台/CLI 生成与公开最新读取。

🟢 **DR-046 每日调度落地细节**：`config/daily.yaml` 配置 `enabled/run_time(03:00)/scheduler_tick_seconds/worker_poll_seconds/step_timeout_seconds(7200)/claim_lease_seconds(21600)/max_daily_runtime_minutes/product_refresh_batch_size/steps`（八步固定顺序）；`scheduler.py` 按业务时区 tick，到点且业务日无 `daily_collect` 父 `task_run` 时创建 running 父任务（source=scheduler）后即返回，不跑长任务；`worker.py` 用 `FOR UPDATE SKIP LOCKED` 领取 running 父任务并执行八步：`refresh_products`（iTunes lookup 批量刷新评分/评分数/版本，lookup 缺字段保留旧值，只有实际变化才计 updated，`added_count=0`）→ `collect_reviews`（既有采集，today=业务日）→ `collect_suggest`（`collector/suggest.py` 公开 sugrec 端点，source=`suggest_baidu`，品类名+主题关键词种子写 `suggest_term`；独立 5s HTTP 客户端、连续失败熔断、端点必须含 `{seed}`）→ `normalize_and_dedup` → `embed_pending` → `classify_themes` → `cluster_and_metrics`（归簇+指标两个子 task_run）→ `write_daily_log`（DR-045，invalidate=True，也写自己的子 task_run）；每步调用既有 service 并保留自己的 task_run；父任务 `error_message` JSON 记录 `business_date/trigger/steps[{name,status,duration_ms,task_run_ids,detail,error}]`，`failed` 停止后续、`partial/degraded` 继续并最终 partial；步骤超时/中断后把遗留 running 子 task_run 标 failed；worker 重启按父 JSON 中 success/partial/degraded 步骤跳过，scheduler/worker 均独立心跳；业务日父任务创建用 PostgreSQL advisory lock 串行化（`ensure_daily_job`），worker/CLI 领取用 owner token + `claimed_at` 6h 租约、每步续租、结束时释放，并在写父 JSON 前校验 owner（fencing）；CLI `daily run [--date] [--steps]`/`daily status` 复用同一 service，`--steps` 只跑子集时父任务保持 running 并释放租约，后续可续跑。40 分钟目标与 TD-025 实测 1–2h 冲突按 K6 保留目标、记录实测。

---

## 10. 配置分层

| 层 | 位置 | 内容 | 改后生效 |
| --- | --- | --- | --- |
| 密钥与连接 | `.env` | `LLM_*`、`BGE_M3_ENDPOINT`、`DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`、`ADMIN_INIT_*`、`COOKIE_SECURE`、`HOME_HTML_CACHE_TTL_MS`（默认 300000）、`FRONTEND_WORKERS`（默认 4，范围 1–16）、`CORRECTION_MAX_BODY_BYTES`（纠错代理请求体上限，默认 2048，经 `docker-compose.yml` 透传给前端；Hotfix A）；Hotfix C：`API_WORKERS`（uvicorn 进程数，默认 8）、`POSTGRES_MAX_CONNECTIONS`（默认 200，compose 传给 postgres 启动参数）、`DB_POOL_SIZE` / `DB_MAX_OVERFLOW` / `DB_POOL_TIMEOUT_SECONDS`（默认 8 / 8 / 5，每 API 进程连接池）、`PROFILE_HTML_CACHE_TTL_MS` / `CLUSTER_HTML_CACHE_TTL_MS`（默认 300000，0 关闭）、`CLUSTER_META_CACHE_TTL_MS`（簇详情元数据缓存，默认 30000，0 关闭）、`SEARCH_RESULT_CACHE_TTL_MS`（默认 30000，0 关闭）、`PAGE_HTML_CACHE_MAX_ENTRIES`（默认 64）、`PAGE_HTML_CACHE_DEGRADED_TTL_MS`（默认 5000）、`SSR_DATA_CACHE_MAX_ENTRIES`（默认 256）、`API_FETCH_TIMEOUT_MS`（前端调 API 超时，默认 3000）、`AUTH_MAX_BODY_BYTES`（鉴权代理请求体上限，默认 4096，DR-041）、`LIVE_PROBE_PROXY_TIMEOUT_MS`（实时联想 Next 代理超时，默认 8000，DR-050）、`OPPORTUNITY_HTML_CACHE_TTL_MS` / `OPPORTUNITY_META_CACHE_TTL_MS`（机会简报页面 HTML 缓存 300000 / 元数据缓存 30000，DR-052） | 重启 |
| 静态业务配置 | `config/*.yaml` | 采集源清单、品类清单、榜单权重、超时与重试；`config/api.yaml`（DR-031：`home_page_size`、`list_max_page_size`、`list_cache_ttl_seconds`、`redis_timeout_seconds`、`cache_key_prefix`；DR-032：`profile_cache_ttl_seconds`、`profile_cache_prefix`、`profile_evidence_page_size`、`profile_evidence_max_page_size`、`profile_top_evidence_count`、`profile_feature_gap_count`、`profile_substitute_count`；DR-033：`cluster_cache_ttl_seconds`、`cluster_cache_prefix`、`cluster_evidence_page_size`、`cluster_evidence_max_page_size`、`cluster_reference_count`、`cluster_angle_config_file`）；`config/cluster_angles.yaml`（主题级方向提示，含 `default`）；DR-034：`config/search.yaml`（输入长度、意图阈值与权重/并列优先级、窗口天数、pg_trgm/向量/簇条数、7 天变化、纠错限流、参考表缓存 `reference_cache_ttl_seconds`、搜索日志后台批量落库 `search_log_flush_batch` / `search_log_flush_interval_seconds` / `search_log_max_buffer` / `search_log_flush_max_batches_per_tick`），`config/intent_terms.seed.yaml`（意图词初始种子，仅 `search seed-terms` 读取）；DR-041：`config/auth.yaml`（`max_failed_logins=5`、`lock_minutes=15`、`bcrypt_cost=12`、`password_min_length=8`、`password_max_bytes=72`、Cookie 名与路径、`audit_log_path`、`account_deletion_log_path`）；DR-042：`config/feedback.yaml`（反馈内容长度、幂等键长度、后台反馈列表默认/最大条数）；DR-043：`config/cluster.yaml` 后台审核列表/字段上限；`config/api.yaml` `cache_invalidate_channel`；`.env` `REDIS_URL`/`CACHE_INVALIDATE_CHANNEL` 透传 frontend；DR-044：`config/vocab_admin.yaml`（试跑抽样 1000/样例 20/超时 2.5s、草稿规则总量上限、主题 code 正则、主题/意图词字段与权重上限）；DR-045：`config/tasks.yaml`（受监控任务项、连续失败阈值 3、最近运行/日志条数上限、补跑 stale 分钟数）；DR-046：`config/daily.yaml`（03:00/轮询/步骤超时/批次/八步顺序）、`config/collector.yaml` suggest 段（端点/超时/重试/种子与结果上限）；DR-049：`config/watch.yaml`（5 词/人、每日写配额 10、启用源 Baidu+360、PII/黑名单）；DR-050：`config/live_probe.yaml`（查询 2–30 字、每源 5 条、总/单源 3s、缓存 600s、10/分钟+30/小时、熔断 300s、四源、PII/黑名单）；DR-051：`config/on_demand.yaml`（前 3 App、20 条、摘要 60 字、30s 超时、1 重试、1 活跃/3 日/50 全局、7 天展示、轮询 2s、stale 15 分钟）；DR-052：`config/opportunity.yaml`（判定/置信度阈值、7 天窗口、证据/竞品/替代条数、验证动作、静态风险与方法论）；DR-053：`config/evidence_tags.yaml`（固定 7 类标签、批量/长度、规则预筛正则、PII 脱敏正则、提示词文件名、trace 路径）；DR-054：`config/export.yaml`（开关、分享有效期默认/最小/最大、前端可选项 `share_option_days`、单簇分享上限、token 字节数、文件名前缀；分享/打印路径为固定路由契约不配置） | 重启 |
| 动态业务配置 | 数据库配置表 | 主题词表、意图词表（`intent_term`）、榜单阈值、**采集目录（品类与产品清单）** | 后台保存或 CLI 即生效 |
| 提示词 | `prompts/*.md` | 摘要、簇定义、`conclusion.md`（DR-034 结论/格局/赛道/7 天变化模板；Hotfix A 后 12 分段） | 启动加载；下次调用/重启生效 |

🔴 启动时校验 `.env` 必需键，缺键直接退出并打印缺失键名（A.2 第 1 条）。代码中不得出现供应商名、模型名、端点的字面量。

---

## 11. 关键决策记录（ADR）

| 编号 | 决策 | 理由 | 反悔成本 |
| --- | --- | --- | --- |
| ADR-01 | 在线不调 LLM，模板渲染结论 | 延迟可控、零成本、无幻觉 | 低（接口位保留） |
| ADR-02 | 嵌入服务本项目自建（8083） | 生命周期自主，避免跨项目 teardown 连带失效 | 低（切回外部端点只改 `.env`） |
| ADR-03 | 嵌入用 CPU 形态，GPU 作可选 profile | 日批 1 万条 CPU 够用；WSL2 GPU 直通不稳，不值得在第一期引入 | 低（换镜像 + 改 dtype） |
| ADR-04 | 固定 bge-m3 revision | 保证历史向量与新向量同空间 | 高（需整库重算） |
| ADR-05 | 前台一律用业务日（评论发布日期） | RSS 有 1–2 天延迟，系统时间口径会切出空窗 | 高（影响所有统计） |
| ADR-06 | 不引入 Elasticsearch，`pg_trgm` + pgvector | 首版 12 万条量级足够，少一个运维组件 | 低（模型层可替换） |
| ADR-07 | 归簇阈值 0.85 + 同品类同主题二级判据 | 误合并会让证据强度虚高，是最致命的错误 | 中（阈值可调，误合并的簇难拆） |
| ADR-08 | 不切块，一条评论一个证据单元 | 语料是短评论，切块只会切断语义 | 低 |
| ADR-09 | 一期不做独立向量库 / 不做重排序模型 | 规则排序在 50 条候选上足够 | 低 |
| ADR-10 | 后台单角色 admin，不做权限配置化 | 单租户单人运营 | 低 |
| ADR-11 | DR-031 首页性能：前端页面 HTML 缓存 300s + 4 workers + 关闭逐请求 gzip（TD-051） | 首次 200 VU 压测单 worker 无页面缓存 P95=4.23s/错误率 4.74% 不达标；追加后同口径 P95=1.12s、错误率 0%（见 `benchmarks/k6-home.md`）；页面缓存属 K2 预案，多 worker 与关闭 gzip 为压测驱动的实现取舍 | 低（可调 `FRONTEND_WORKERS`/TTL，恢复 gzip 改回配置并复测；压测报告已留档） |
| ADR-12 | DR-032 档案页：只读最新产品快照 + SQL 明细、后端 Redis 300s 单层缓存、同页 query 参数下钻、共享 `EvidenceSummary` 60 字组件（K1–K6；Hotfix C 已修订：新增前端页面级 HTML 缓存 300s、降级页 5s，见 §4.6 与 ADR-15） | 不新增指标表/不实时重算，避免与 DR-023 指标口径分叉；档案页没有首页的 200 VU 压测瓶颈，单层缓存足够且发布后最坏 5 分钟可见；60 字只在一处收口，后续需求卡页复用；替代品与功能缺口均明确标注推断/主题级边界 | 低（缓存/条数均为 `config/api.yaml` 配置；需要实时性可减 TTL；替代品口径可后续替换） |
| ADR-13 | DR-033 需求卡页：头部只读最新发布版本快照、证据读实时成员；四块永不隐藏；独立证据接口分页分组；角度走主题配置模板；同赛道参照用低缺口推断并固定免责；详情 Redis 300s 单层缓存（K1–K6；Hotfix C 已修订：新增前端页面级 HTML 缓存 300s 与元数据缓存 30s、降级页 5s，见 §4.7 与 ADR-15） | 推进 TD-045（详情页读版本快照），避免未发布草稿外露；空字段兜底保证 GWT-1 四块完整；独立证据接口避免大簇一次返回过多；角度/参照不调模型、不编造事实，明确标注模板与推断边界；缓存与档案页/首页口径一致 | 低（角度模板与参照条数在配置中；证据成员未随版本冻结见 TD-056，发布失效钩子见 TD-050） |
| ADR-14 | DR-034 搜索三分支：词表进库 + 打分排序；结论模板渲染不调模型；SQL+`pg_trgm` 必走、向量仅候选不足 3 条时 500ms 可降级补充；档案 7 天变化横幅只对 `from=search` 展示；关注按钮仅提示；游客可提交纠错写 `feedback`（幂等 + 两级计数闸限流 + Redis 故障放行；限流口径经 D17-P1 修订）（K1–K6） | 意图词可由运营改库热修而不改代码；在线零模型延迟/成本/幻觉；避免为少量长尾口语查询增加向量服务耦合与首屏抖动；搜索入口的档案页需体现“最近 7 天变化”而不污染日常直接访问；关注能力等登录/监控上线后再落地；纠错进候选池让产品经理能低成本修正意图误判，同时用幂等/限流控刷写 | 中低（阈值/条数在 `config/search.yaml`，词表在 DB；上限不足可改配置/加缓存；补后台词表界面 TD-059、日志匿名化 TD-060、关注 TD-061、向量压测 TD-062） |
| ADR-15 | M3 收口性能（Hotfix C，D17-P5）：API 默认 8 进程、连接池可配置（8+8/5s）、参考表进程内缓存 30s 单飞、等待向量与结果算完后立即释放连接、搜索日志缓冲合并落库、档案/需求卡页面 HTML 缓存 300s、搜索页结果缓存 30s、Postgres 200 连接 | 200 VU 压测暴露前端 SSR CPU、连接池耗尽、慢盘逐条提交把池占满、参考表过期风暴、单进程 API 五个瓶颈；逐项修复后五场景全部达标且 0 错误（`benchmarks/k6-m3.md §7`）；页面/结果缓存与日志缓冲换取延迟与吞吐，牺牲不超过 TTL 的可见性延迟与极少量日志（TD-050/TD-074） | 低–中（进程数/连接池/缓存 TTL 全在 `.env` 与 `config/search.yaml` 可调；搜索日志缓冲为进程内，多进程各自批量） |
| ADR-16 | DR-052 机会简报：独立 `/opportunity/[id]`，只读已发布快照/证据/竞品；判定用确定性规则（优先验证/持续观察/暂不投入）+ 置信度 + 数据缺口；不调 LLM、不新增采集源、不做导出/分享（DR-054 再做）；Redis 300s + 页级 HTML 300s | PM 需要“下一步验证什么”，而不是更多图表；把判断与证据放在同一页且可回溯；不用模型保证数字与措辞可控；模板/阈值配置化便于运营调整；独立页面为后续导出/分享/决策日志留落点 | 低–中（阈值/模板在 `config/opportunity.yaml`；若规则需调整可改配置；导出/分享另立 DR-054） |
| ADR-17 | DR-053 结构化标签：`evidence_tag` 独立表；规则预筛 + 离线 LLM 批处理；输入脱敏 summary_60、quote 必须原文子串；pending → 人工批准/拒绝/合并 → approved 才进简报；审核/合并失效公共缓存 | 把“谁最痛/为什么换/想要什么”从运营手填变成可审核的结构化证据；引用校验与人工审核控制幻觉；独立表便于审计与聚合；不阻塞日批 | 低–中（标签/规则/批量在 `config/evidence_tags.yaml`，提示词在 `prompts/evidence_tags.md`；summary_60 信息不足见 TD-108） |
| ADR-18 | DR-054 证据包导出/分享：后端生成 Markdown/JSON（复用机会简报 schema）；PDF 走浏览器打印视图；分享用独立 `export_share` 表，token 只存 SHA-256、默认 30 天可撤销、实时读取已发布简报；导出/创建/撤销需登录，分享读取公开只读 | 不引入服务端 PDF 依赖与中文字体负担；后端唯一渲染口径避免前后端字段漂移；分享与导出日志分离，生命周期清晰；簇下架自动失效；公开只读满足协作需求；局限登记 TD-112~116 | 低–中（有效期/配额/开关在 `config/export.yaml`；分享/打印路径为固定路由契约；如需服务端 PDF/密码分享另立功能点） |

---

## 12. 性能测量口径

| 指标 | 口径 | 目标 |
| --- | --- | --- |
| 首屏渲染 | 浏览器发起请求 → LCP，含 SSR 与首屏数据 | P95 ≤ 1.5s |
| 常规 API | 网关收到请求 → 响应头返回 | P95 ≤ 500ms |
| 搜索 | 含 SQL 结构化过滤 + `pg_trgm` 必走召回、候选不足时的可降级向量补充与模板渲染 | P95 ≤ 800ms |
| 并发 | k6 200 VU 持续 5 分钟 | P95 ≤ 阈值 ×1.5，错误率 ≤ 0.5% |
| 批处理 | daily_collect 全链路 | ≤ 40 分钟 |

🟡 压测脚本与报告存 `benchmarks/`，压测前需确认 `campus-elf` 那套已停，否则数据无效。

🟡 M3 收口口径说明：200 VU 压测的“首屏”以 k6 HTTP 响应时间（SSR 整页返回）作为验收代理指标，未单独采集浏览器 LCP；层 3 在 staging 补浏览器 LCP 采样（见 `docs/milestone-M3-closure.md` §5/§8）。

🟢 DR-031 实测（2026-12-26，`benchmarks/k6-home.md`）：200 VU × 5 分钟、sleep=1s、`DISCARD_BODIES=1`，compose 同网络 Linux k6 容器，请求 45,962、吞吐 152.53 req/s、**P50=127.41ms / P95=1123.12ms / P99=1776.44ms / max=4412.87ms**、错误率 0%、检查通过率 100%；frontend 内存峰值 297.8/768 MiB、CPU max 606.9%（4 workers），api CPU avg 9.4%。两项说明：(1) 压测时 `campus-elf` 容器未停（约 5.0 GiB、CPU 空载），按“带背景负载仍通过”记录，严格冷基线待停掉后复测；(2) `DISCARD_BODIES=1` 只丢弃 k6 侧响应体，服务端仍发送约 77KB HTML，页面内容断言由独立冒烟与后端测试覆盖。P99 超过 1.5s 但 GWT-3 只考核 P95。

🟢 DR-032 档案页：未单独跑 200 VU 压测（按 AGENTS §8.0 层 1 不做压测，留 M3 收口统一压测）；已通过本地真容器 SSR 冒烟与后端 Redis 300s 缓存测试（命中/TTL/坏 JSON/Redis 故障降级）。档案页只做后端单层缓存，无前端 HTML 缓存（Hotfix C 已修订：新增前端页面级 HTML 缓存 300s、降级页 5s，见 §4.6/ADR-15；M3 收口压测复测见 §12）；M3 收口已按 k6 HTTP 口径复测（档案页 P95 196 ms，见 §12；浏览器 LCP 未单独采样，层 3 补）。

🟢 DR-033 需求卡页：未单独跑 200 VU 压测（按 AGENTS §8.0 层 1 不做压测，留 M3 收口统一压测）；已通过真库测试覆盖详情 Redis 300s 缓存命中/TTL/坏 JSON/故障降级与证据接口不缓存；真容器 SSR 冒烟验证 375px 与 1280px 无横向溢出、四块首屏可见、渲染摘要最大 18 字（≤60）。需求卡详情只做后端单层缓存，无前端 HTML 缓存（Hotfix C 已修订：新增前端页面级 HTML 缓存 300s、元数据缓存 30s、降级页 5s，见 §4.7/ADR-15；M3 收口压测复测见 §12）；M3 收口已按 k6 HTTP 口径复测（档案页 P95 196 ms，见 §12；浏览器 LCP 未单独采样，层 3 补）。

🟢 DR-034 搜索：M3 收口已按 k6 复测（搜索接口 P95 73 ms、搜索页 P95 433 ms，见 §12；浏览器 LCP 未单独采样，层 3 补；已登记 TD-062 的召回质量留二期）；已通过 dev 真容器功能冒烟（verify/explore/fallback/307 跳转/纠错 404 透传）与 Chrome CDP 375×812、1280×812 无横向溢出检查；搜索响应不缓存，在线不调模型，向量召回仅候选不足 3 条时补充且 500ms 超时可跳过（可能影响长尾口语查询召回，须在 M3 收口压测时观测）。

🟢 M3 收口压测与 Hotfix C 复测（2026-12-27 基线 / 2026-12-30 最终构建，`benchmarks/k6-m3.md §7`）：首次 200 VU × 5 分钟的严格基线里只有首页达标（P95 0.84s），档案页 2.39s、需求卡 5.62s、搜索页 3.03s（98.5% 降级页）、搜索接口 15.42s（7×500）不达标。独立复审判为 D17-P5 后按上表 Hotfix C 修复（API 8 进程、连接池可配置并校验、参考表单飞缓存、等待向量前释放连接、结果算完立即释放连接、搜索日志缓冲批量 + 定时落库、档案/需求卡页面 HTML 缓存 300s 与元数据 30s、搜索页结果缓存 30s、Postgres 200 连接），两轮独立审查问题修复后的最终构建复测五个场景**全部达标且错误率 0%**：首页 P95 **89ms**、档案页 **196ms**、需求卡页 **193ms**、搜索页 **433ms**、搜索接口 **73ms**（verify 110ms / explore 51ms / fallback 49ms），均远低于原阈值（1.5s / 0.8s）；另在 200 VU × 30s 带响应体内容断言中验证首页/档案/需求卡/搜索页 checks 全部通过（无降级页），逐阶段前后端错误日志计数 14 个阶段全为 0（证据见 `benchmarks/k6-m3-final-checks.txt` 与 `benchmarks/k6-m3-rerun.tsv`）。

---

## 13. 已知风险

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| 评论 RSS 每 App 仅约 250 条，覆盖 18–1916 天不等 | 跨产品"近 30 日"不可比 | 强制展示覆盖区间 + 样本不足不参与排序（4.1） |
| App Store RSS 可能变更或限流 | 采集中断 | 沿用上次快照 + 页面显示"数据更新延迟"；熔断告警 |
| 无 HTTPS | Cookie 明文传输 | 后台限内网/SSH 隧道；`tech-debt.md` 登记；第三方验收前必补 |
| 嵌入服务 CPU 吞吐 | 日批变慢 | 批 ≤8、异步队列；超 60 分钟再切 GPU profile |
| 缺口分公式未经日志校准 | 排序失真 | 两周后校准（4.2） |
| 内存 11.0G / WSL 12G | OOM | compose 硬限 + 压测记录峰值，超限回调并记 TD；`embeddings` 单项 3.5G 是最大头 |
| Docker Hub 直连不可用（本机） | 首次构建拉不到基础镜像 | 用可用镜像站拉取后本地 `docker tag` 成官方名，不改 Docker Desktop 守护进程配置 |