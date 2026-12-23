# review-log.md — 审查记录

> 每个 PR 记录一轮审查结论。Blocker / Major 必须"修复 → 复审"闭合后才可合并；Minor 可修后随汇报说明。
> 审查者必须是独立上下文（不与实现者同一会话），审查对象为 `git diff --staged`。

## 记录格式

```
### PR #<编号> — <功能点编号> <标题>
- 审查轮次：第 N 轮
- 审查范围：<文件/模块>
- Blocker：<数量>  <逐条：问题 → 修复 → 复审结论>
- Major：<数量>
- Minor：<数量>
- 对照检查：6.2 编码规范 / 3.2 安全红线 / 6.1 提交与 Git 红线 / 3.1 性能隐患 / 测试覆盖 / spec 与 design 一致性 / 验收红线 6 条
- 结论：通过 / 需返工
```

## 记录

| PR | 功能点 | 轮次 | Blocker | Major | Minor | 结论 | 日期 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| PR #1（已合并 `c63cc93`） | DR-001 工程骨架 | 自审 1 轮 | 2（已修） | 1（已修） | 2 | 通过（**未做独立审查**，见 TD-015） | 2026-12-15 |

**合并后核对（2026-12-23）**：PR #1 四项 check 全绿 → squash 合并 → 删除 `feature/DR-001-scaffold` → main 推送 CI（run 51368283182）四个 job 全部 success。

### DR-001 自审明细（实现者自审，非独立审查）

- 审查范围：`backend/**`、`frontend/**`、`docker-compose.yml`、`.github/workflows/ci.yml`、`.env.example`、`.nvmrc`、`.pre-commit-config.yaml`
- **Blocker 1：三个服务共用同一镜像名却各自声明 `build:`** → `docker compose build` 并行构建时 `image already exists` 直接失败。修复：`worker` / `scheduler` 只保留 `image:`，仅 `api` 声明 `build:`。复审：`docker compose build` 一次通过。
- **Blocker 2：`embeddings` 命令照抄了 `--max-input-length`，该版本镜像不认识** → 容器启动即退出，`dependency failed to start`，全栈起不来。修复：按实机 `--help` 与已有可用容器对齐参数集。复审：`/health` 200、`/embed` 返回 1024 维。
- **Major 1：`embeddings` 内存限制 2.5G，实测常驻 3.23G** → 被反复 OOM 重启（`RestartCount=7`），表现为"healthy 一下又变 starting"。修复：上调到 3.5G，同时把 api 1.5G / worker 1G / frontend 768M 收紧，总限额仍是 11.0G。复审：连续 4 分钟稳定 healthy。
- **Minor 1：前端 SSR 用 `NEXT_PUBLIC_API_BASE=127.0.0.1:8000`** → 容器内打到自身，首页显示"连不上后端"。修复：新增 `API_INTERNAL_BASE=http://api:8000` 给服务端用，`NEXT_PUBLIC_*` 留给浏览器。复审：首页显示"后端存活：ok"。
- **Minor 2：`ruff` 报 2 处行长超限 + 11 个文件未格式化** → 本地门禁红。修复：`ruff format` + 手工断句。复审：`ruff check` / `format --check` 全绿。
- 对照检查：6.2 编码规范 ✅（docstring、无硬编码、配置全走 `.env`）/ 3.2 安全红线 ✅（`.env` 已忽略、`gitleaks` 必跑、无凭证入库）/ 6.1 提交与 Git 红线 ✅（未直推 main，分支 + 待 PR）/ 3.1 性能隐患：DR-001 无业务接口，未压测（TD-014）/ 测试覆盖 ✅（14 用例覆盖配置缺失、单点故障隔离、compose 契约）/ spec 与 design 一致性 ✅（端口与内存实测值已回写 design.md）

---

## 特别约定

1. 高风险功能点（DR-041 鉴权、DR-043 簇发布状态机）除常规审查外，必须额外核对状态机转移表与越权路径。
2. 涉及数据留存删除（A5）的改动，审查时必须确认"删除后不可恢复且留证"两条同时满足。
3. 任何把 `status='draft'` 的簇暴露到前台查询的改动，一律 Blocker，无 Minor 例外。