# 需求雷达 Demand Radar

面向产品经理的 Web 情报站：每天从 App Store 公开评论里采集真实用户抱怨，按主题归簇，产出竞品档案页、需求卡页与三分支搜索，证据可点回原文。

## 当前状态

阶段三 层 1：**M2 语义与指标已由负责人于 2026-12-26 确认收口**（验收记录 `docs/milestone-M2-closure.md`）。M2 三个功能点已完成：**DR-021 主题归类**（13 主题，已归类 5501 / 未归类 4999，差评子集未命中率 28.4%）、**DR-022 需求簇生成**（4711 个簇 -> 合并 11 组后 30 个达标）、**DR-023 指标与每日快照**（业务日 `data_cutoff=2026-12-22`，活跃簇 4700 项快照（另留 11 条归档旧快照，TD-041），最高缺口分 57.73，极高档 0）；M2 收口工具 PR #30 完成 12 条反证写入与 30 个簇发布（`cluster_version` 30）。完整真实 LLM 评估通过（格式 100%、语义 90.48%、对抗 100%）；SQL 独立复算 5000 行 0 不一致；后端 226 个测试全绿。已进入 **M3 前台**：当前功能点 **DR-031 榜单首页**，设计简报 `docs/design-briefs/DR-031.md` 已产出、待负责人确认 K1–K6 后编码。**未上线**（层 3 未启动，本期无域名无 HTTPS）。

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
docker-compose.yml     六服务：api / worker / scheduler / postgres / redis / embeddings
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
