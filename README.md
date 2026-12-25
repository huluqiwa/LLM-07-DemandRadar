# 需求雷达 Demand Radar

面向产品经理的 Web 情报站：每天从 App Store 公开评论里采集真实用户抱怨，按主题归簇，产出竞品档案页、需求卡页与三分支搜索，证据可点回原文。

## 当前状态

阶段三（功能点循环）进行中：M1 数据底座（DR-011 / DR-012 / DR-013）已于 2026-12-24 收口（验收记录 `docs/milestone-M1-closure.md`：evidence 10500 条、50 款产品、嵌入覆盖 100%）。M2 第一个功能点 **DR-021 主题归类** 已完成（2026-12-26，PR #17）：13 个主题词表（12 个具体抱怨 + 1 个泛化差评 `generic_rant`），10500 条证据已归类（全量命中 5501 / 未命中进候选池 4999）；按负责人拍板的 D11 口径，**差评子集（rating ≤3）未命中率 28.4% ≤ 30%**，TD-030 已关闭。下一步：DR-022 簇生成（设计简报已合并 PR #21，待负责人确认 K1–K7 后编码）。**未上线**（层 3 未启动，本期无域名无 HTTPS）。

## 先读哪份

| 你想知道 | 读这个 |
| --- | --- |
| 项目规则与开发纪律（最高约束） | `AGENTS.md` |
| 要做哪些功能、怎么算做完 | `docs/spec.md` |
| 先做什么后做什么、每步收口条件 | `docs/milestone.md` |
| 数据表、接口、指标公式、技术取舍 | `docs/design.md` |
| 接着干活从哪开始 | `docs/handoff.md` |
| 有哪些已知坑和欠账 | `docs/tech-debt.md` |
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
