# handoff.md — 交接文档

> 每个功能点完成后必须更新本文件第 1 节。任何 AI 工具接手前先读：`AGENTS.md` → `spec.md` → `milestone.md` → 本文件。

## 1. 当前状态

| 项 | 状态 |
| --- | --- |
| 当前阶段 | 阶段二（文档落盘）已完成，等待确认后进入阶段三（功能点循环） |
| 当前里程碑 | M0 工程骨架（未开始） |
| 当前功能点 | 无（下一个：DR-001） |
| 分支 | 未初始化仓库（尚无 `git init`） |
| 最近 CI | 无 |
| 未提交改动 | 无 |
| 一期交付 | **未上线**，符合预期（层 3 未启动） |

**本轮（2026-12-15）产出**：`AGENTS.md`（说明书落盘）、`spec.md`（16 个功能点 + 验收标准）、`milestone.md`（M0–M4）、`design.md`（数据表/接口/参数/ADR）、`docs/tech-debt.md`、`docs/review-log.md`、`.env.example`、`.gitignore`。

## 2. 环境启动

```powershell
# 前置：Docker Desktop 已启动；另一套项目（campus-elf）容器必须已停止
cd E:\Practice_Project\Project_LLM\LLM-07-DemandRadar

# 关键：.env 需补齐 DATABASE_URL / REDIS_URL / BGE_M3_ENDPOINT / JWT_SECRET / ADMIN_* 五组键（DR-001 完成）
docker compose up -d
docker compose ps            # 六个服务应全为 healthy
curl http://127.0.0.1:8000/healthz
curl http://127.0.0.1:8083/health     # embeddings
```

| 服务 | 地址 |
| --- | --- |
| 前台 | http://127.0.0.1:3000 |
| API | http://127.0.0.1:8000 |
| 后台 | http://127.0.0.1:3000/admin |
| 嵌入 | http://127.0.0.1:8083 |
| 数据库 | 127.0.0.1:5432 |
| Redis | 127.0.0.1:6379 |

## 3. 门禁命令

```powershell
# 后端
uv run ruff check .
uv run mypy backend
uv run pytest -q
uv run alembic upgrade head; uv run alembic check

# 前端
pnpm -C frontend lint
pnpm -C frontend typecheck
pnpm -C frontend test
```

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

🟡 目录规则：**根目录只放"工具必须在根才能工作"的文件**（`AGENTS.md`、`.env`、`.env.example`、`.gitignore`、`docker-compose.yml`、README 与代码目录），**所有给人读的过程文档一律进 `docs/`**，`config/` 只放程序会读的配置。新增文件先问一句"这是给程序读还是给人读"，别往根目录扔。

## 5. 已知环境坑

1. **内存**：WSL2 上限 12G，本项目六服务硬限合计约 10.25G。`campus-elf` 一套若同时在跑会直接 OOM，开发前必须 `docker stop` 那一套。
2. **embeddings 首次启动慢**：需加载约 2.3G 权重，healthcheck 的 `start_period` 给 120s，否则会被误判失败并重启循环。
3. **模型缓存**：TEI 默认缓存在容器 `/data`，已挂 named volume，重建容器不会重复下载；换 `--revision` 会导致历史向量失效。
4. **端口占用**：8081 被 `campus-elf` 的 TEI 占用，本项目用 8083；5432/6379 也可能被占，compose 需绑定 `127.0.0.1` 并确认无冲突。
5. **评论时间**：RSS 返回美西时间（`-07:00`），入库必须转 UTC+8 后取 `date`，否则"近 7 日"会错一天。
6. **RSS 延迟**：最新评论通常滞后 1–2 天，前台文案一律"数据截止 X 日"，不写"今天"。
7. **工具链**：Python 3.13.16、uv 0.11.17、Node 22.23.2、pnpm 11.28、git 2.32、gh 已装；**k6 未安装**（TD-005），psql 未装（用容器内的）。

## 6. 未处置技术债

见 `docs/tech-debt.md`。当前 12 条，其中阻塞层 3 的有：TD-001（无 HTTPS）、TD-009（无服务器）。M0 收口前需关闭：TD-006（分支保护确认）。

## 7. 下一步

1. 等确认后执行 DR-001：`git init`、六服务 compose、`.env.example`、健康检查、CI。
2. DR-012 开工前需要 D9 的产品清单——已定稿（13 品类 47 款，见 `docs/product-candidates.md`），转写为 `config/products.seed.yaml` 作初始化种子；运行期以数据库为准，增删走 DR-047/CLI。
3. 仍待项目负责人拍板：B1（服务器）、B2（域名证书）、B3（告警渠道）——均不阻塞 M0–M3。