# handoff.md — 交接文档

> 每个功能点完成后必须更新本文件第 1 节。任何 AI 工具接手前先读：`AGENTS.md` → `docs/spec.md` → `docs/milestone.md` → 本文件。

## 1. 当前状态（2026-12-24 · M1 已收口）

| 项 | 状态 |
| --- | --- |
| 当前阶段 | 阶段三 层 2：**M1 里程碑收口已完成**（见 `docs/milestone-M1-closure.md`）；下一步 **M2 第一个功能点 DR-021 主题归类**（设计简报先行，待负责人确认开工） |
| 数据现状 | `product` 50 款（47 种子 + CLI 补 3 款：夸克扫描王 / 多抓鱼 / 每日瑜伽）、`evidence` 10500 条、嵌入覆盖 10500/10500 = 100%、coverage 50/50 与库一致、抽查 10 条链接 10/10 HTTP 200 |
| 技术债 | 25 条全部有处置：TD-008/014/015/016 已完成（TD-015 负责人拍板接受自审；TD-016 由 PR #13/#14 升级清零，Dependabot open 0），其余已采纳进排期或已延后写明复查时点 |
| 技术栈版本 | 后端 fastapi 0.168.4 / starlette 1.11.2 / pytest 9.2.0 / pytest-asyncio 1.5.0；前端 next 16.5.3 / eslint-config-next 16.5.3 / postcss 8.5.23；本地容器已按新依赖重建，7 容器 healthy |
| 分支 | `main`（工作区干净） |
| 最近 CI | PR #13 `4e60fc7`、PR #14 `c2515f8` 均绿；M1 收口文档 PR #15 见下 |
| 一期交付 | **未上线**（层 3 未启动） |

**M1→M2 门禁核对**：真实数据 10500 条 ≥ 1 万 ✅、覆盖区间 50/50 正确 ✅、嵌入覆盖 100% ≥ 99% ✅。允许进入 M2。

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

## 6. 未处置技术债

见 `docs/tech-debt.md`，当前 25 条（M1 收口评审：TD-008/TD-014 已完成；TD-006/015/016/019/021 更新处置；新增 TD-025 嵌入吞吐差距）。DR-013 更新：新增 TD-021（坏 payload / 合并重复行每次重扫，M1 收口复查）、TD-022（author_hash 无盐，M2 前评估）、TD-023（evidence.env 恒 live，随 DR-045）、TD-024（lang 固定 zh，M2 看占比）；TD-015 仍未做独立审查；TD-016 依赖告警待 M1 收口处置；TD-019 RSS 空 feed 观察结论待 M1 收口。

## 7. 下一步

1. **M2 第一个功能点：DR-021 主题归类**——先出 `docs/design-briefs/DR-021.md` 设计简报（≥ 2 候选方案、TDD 清单、测试策略）经负责人确认后再编码。
2. 顺序：DR-021 主题归类 → DR-022 簇生成 → DR-023 指标与快照；M2 收口前需关 TD-003/017/021/022/024/025 与外部输入 B3（告警渠道）。
3. 未关闭外部输入：B1（服务器规格）、B2（域名证书）不阻塞 M2，层 3 前必须关闭。
