# 需求雷达 Demand Radar

面向产品经理的 Web 情报站：每天从 App Store 公开评论里采集真实用户抱怨，按主题归簇，产出竞品档案页、需求卡页与三分支搜索，证据可点回原文。

## 当前状态

阶段三 层 1：**M2 已收口**；**M3 前三个功能点均已完成并合并**——DR-031 榜单首页（PR #35，`b6b6041`）、DR-032 竞品档案页（PR #38，`df225b4`）与 **DR-033 需求卡页（PR #41，`cb4dbde`，PR CI 与 main CI 全绿）**。DR-033 新增公开接口 `GET /api/clusters/{id}`（只读最新已发布 `cluster_version` 快照，Redis 300s 单层缓存，草稿/归档/缺快照统一 404）与 `GET /api/clusters/{id}/evidence`（按产品分组、星级筛选、分页，不返回 `evidence.body`）；前端 `/cluster/[id]` SSR 按固定区块展示顶部四块（定义/缺口分/趋势/信号强度，空值兜底）、反证（空显示“暂无反证记录”）、证据链（摘要 ≤60 字、可点回来源）、主题配置的可切入角度、同赛道低缺口参照产品（固定免责）；首页需求卡恢复 `/cluster/{id}` 链接（关闭 TD-049）；支持 404/降级页与 375px/1280px 无横向溢出。后端全量 279 个测试全绿；新增技术债 TD-056~TD-058，关闭 TD-049，扩展 TD-050/TD-045/TD-055。下一步按 milestone 进入 **DR-034 搜索三分支**（先设计简报待确认）；性能压测与 Playwright E2E 留 M3 收口。**未上线**（层 3 未启动，本期无域名无 HTTPS）。

## 先读哪份

| 你想知道 | 读这个 |
| --- | --- |
| 项目规则与开发纪律（最高约束） | `AGENTS.md` |
| 要做哪些功能、怎么算做完 | `docs/spec.md` |
| 先做什么后做什么、每步收口条件 | `docs/milestone.md` |
| 数据表、接口、指标公式、技术取舍 | `docs/design.md` |
| 接着干活从哪开始 | `docs/handoff.md` |
| 有哪些已知坑和欠账 | `docs/tech-debt.md` |
| M2 收口验收证据 | `docs/milestone-M2-closure.md` |
| 采哪些 App | `docs/product-candidates.md` |

## 目录约定

根目录只放**工具必须在根才能工作**的文件，人读的文档一律在 `docs/`。

```
AGENTS.md              项目规则（AI 工具按约定只读根目录这份）
README.md              本文件
.env / .env.example    配置（.env 不入库，只入库键名）
.gitignore
docker-compose.yml     七服务：api / worker / scheduler / postgres / redis / embeddings / frontend
config/                程序读取的配置（产品清单、榜单权重等）
prompts/               提示词模板
backend/               FastAPI + 采集器 + 流水线 + 定时任务
frontend/              Next.js 15
evals/                 模型输出评估集
benchmarks/            k6 压测与吞吐报告
docs/                  全部过程文档（见上表）
```

## 启动

```powershell
docker compose up -d        # 需先停掉另一套项目（campus-elf）的容器，内存不够
docker compose ps           # 七个容器应全部 healthy
curl http://127.0.0.1:8000/healthz
```

初始化采集目录（仅首次 / 灾后重建）：`docker compose exec -T api python -m app.cli products seed`
手工采集一款产品：`docker compose exec -T api python -m app.cli collect reviews --track-id 6449834812`
证据入库与向量补齐：`docker compose exec -T api python -m app.cli evidence run`（先 normalize 再 embed；仅补空向量）

门禁命令、已知坑与下一步见 `docs/handoff.md`。
