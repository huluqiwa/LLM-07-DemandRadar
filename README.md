# 需求雷达 Demand Radar

面向产品经理的 Web 情报站：每天从 App Store 公开评论里采集真实用户抱怨，按主题归簇，产出竞品档案页、需求卡页与三分支搜索，证据可点回原文。

## 当前状态

阶段三 层 1（M4 启动前）：**M2 已收口**；**M3 已收口（负责人 2026-12-30 确认）**——DR-031 榜单首页（PR #35，`b6b6041`）、DR-032 竞品档案页（PR #38，`df225b4`）、DR-033 需求卡页（PR #41，`cb4dbde`）、**DR-034 搜索三分支（PR #44，`3fe1b18`）**。DR-034 新增 `intent_term` 意图词表（迁移 `0003`，`python -m app.cli search seed-terms` 幂等灌库）、`config/search.yaml` 与 `prompts/conclusion.md` 模板；`GET /api/search` 按意图分流到竞品档案页、验证假设或品类概览，低分兜底返回最接近 3 个簇 + 关注按钮 + 纠错入口，不返回“无法理解”或空白页；`POST /api/search/corrections` 游客纠错写 `feedback` 候选池（幂等 + 两级计数闸）。在线不调模型，数字全部来自 SQL。**全部 391 项后端测试、10 项前端缓存单测、32 项 Playwright E2E 通过；最终构建五场景 200 VU × 5 分钟压测全部达标**（首页 P95 89ms / 档案 196ms / 需求卡 193ms / 搜索页 433ms / 搜索接口 73ms，错误率 0%，带响应体内容断言无降级页）。收口复审 5 个问题由 Hotfix A（PR #47，`efdb3bc`）、Hotfix B（PR #48，`8fc0d3a`）、Hotfix C（PR #49，`713a7ad`）全部修复并合并；收口前补充复审修复、覆盖率并发配置与验收记录随 **PR #51 (`6ba7032`)** 合并；**M3 收口验收记录 `docs/milestone-M3-closure.md`，负责人 2026-12-30 已确认 M3 收口并同意 TD-077 替代口径（TD-077 关闭）**；技术债共 77 条（TD-001~TD-077）。下一步 M4：DR-041 鉴权登录（设计简报先行）。**未上线**（层 3 未启动，本期无域名无 HTTPS）。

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
| M3 收口验收记录（待负责人确认） | `docs/milestone-M3-closure.md` |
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
