# handoff.md — 交接文档

> 每个功能点完成后必须更新本文件第 1 节。任何 AI 工具接手前先读：`AGENTS.md` → `docs/spec.md` → `docs/milestone.md` → 本文件。

## 1. 当前状态（2026-12-23 更新）

| 项 | 状态 |
| --- | --- |
| 当前阶段 | 阶段三（功能点循环） |
| 当前里程碑 | M0 工程骨架 — **全部功能点已完成，待里程碑收口（8.5）** |
| 当前功能点 | **DR-001 工程骨架**：已合并（PR #1，squash `c63cc93`），main 推送 CI 绿；**未做独立审查**（TD-015） |
| 分支 | `main`（工作区干净） |
| 最近 CI | PR #1 四项全绿；main 推送 CI 绿（run 51368283182：变更范围识别 / 密钥扫描 / 后端门禁 / 前端门禁 全部 success） |
| 未提交改动 | 无 |
| 一期交付 | **未上线**（层 3 未启动，符合预期） |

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

## 6. 未处置技术债

见 `docs/tech-debt.md`，当前 15 条。DR-001 新增 3 条：TD-013（`uv.lock` 与 `package-lock.json` 的锁文件策略）、TD-014（embeddings 3.5G 内存与 CPU 吞吐未压测）、TD-015（DR-001 未做独立子 Agent 审查）。

## 7. 下一步

1. M0 收口（8.5）：逐条核对 DR-001 GWT-1~5 证据；过一遍 TD-013/014/015/006；确认后进入 M1。
2. DR-011 起进入数据层（M1 第一个功能点）：`alembic` 骨架 + design.md §3 全部表与索引（pgvector HNSW + pg_trgm GIN）；先数据后接口再界面。
3. 未关闭的外部输入：B1（服务器规格）、B2（域名证书）、B3（告警渠道）——都不阻塞 M0–M3。