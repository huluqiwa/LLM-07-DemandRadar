# 需求雷达 Demand Radar

面向产品经理的 Web 情报站：每天从 App Store 公开评论里采集真实用户抱怨，按主题归簇，产出竞品档案页、需求卡页与三分支搜索，证据可点回原文。

## 当前状态

阶段二（文档落盘）已完成，**尚未开始编码**。下一个功能点：DR-001 工程骨架。**未上线**（层 3 未启动，本期无域名无 HTTPS）。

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

待 DR-001 完成后补充（`docker compose up -d` + 健康检查命令）。当前 `.env` 只有大模型四个键，数据库、Redis、嵌入端点、JWT 与管理员初始化将在 DR-001 补齐。