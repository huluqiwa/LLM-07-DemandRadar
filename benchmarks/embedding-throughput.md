# benchmarks/embedding-throughput.md — 本地 bge-m3（CPU）嵌入吞吐实测（M1 收口，TD-008 / TD-014）

> 测量日期：2026-12-24。环境：本机 Windows + WSL2 Docker Desktop（16 核 CPU，WSL 内存上限 12G），
> 容器 `demand-radar-embeddings-1`（`ghcr.io/huggingface/text-embeddings-inference:cpu-1.9.4`，bge-m3，ONNX float32，
> `--max-batch-tokens 2048 --max-client-batch-size 8`，`mem_limit 3.5G`），客户端批大小 `BGE_M3_BATCH_SIZE=8`，
> 送嵌入文本截断 `embed_max_chars=300`。数据集：开发库 `evidence` 9750 条 App Store 评论（平均正文 33 字，中位 19 字，最长 792 字）。

## 1. 实测数据（来源：`task_run` 表，2026-12-24）

| task_run | 任务 | 条数 | 耗时 | 吞吐 | 备注 |
| --- | --- | --- | --- | --- | --- |
| 7 | `embed_pending`（首次冷启动，`--limit 8`） | 8 | 21.5s | 0.37 条/秒 | 含模型首次推理冷启动 |
| 8 | `embed_pending`（`--limit 16`） | 16 | 14.0s | 1.14 条/秒 | 2 批 |
| 10 | `embed_pending`（`--limit 976`，批 8） | 976 | 655.3s | **1.49 条/秒**（≈5.4s/批） | 整批均值，长文本混杂 |
| 15 | `embed_pending`（全量补齐，批 8，2026-12-24 01:41:30 ~ 02:29:55） | 8750 | 2905s（48 分 25 秒） | **3.01 条/秒**（≈2.7s/批） | 全量补齐，`evidence` 9750/9750 全部有向量；`task_run.status=success` |

| 18 | `embed_pending`（补 3 款新增证据，批 8，2026-12-24 02:49:45 ~ 02:54:52） | 750 | 307.7s（5 分 08 秒） | **2.44 条/秒** | 补齐后 `evidence` 10500/10500 全部有向量 |

- 内存：`docker stats` 运行中 `3.02 GiB / 3.5 GiB`（与 design §2.1 实测 3.23G 同量级，限额 3.5G 够用但余量仅约 0.5G）。
- CPU：`docker stats` 运行中 `~1493%`（约 15 核打满），说明瓶颈就是 CPU 推理，不是客户端/网络。
- 其它统计（同一批 9750 条证据）：评分平均 2.87 星、无缺失；1767 条 `summary_60 != body`（被截断或去 emoji）。

## 2. 结论（对应 TD-008 / TD-014）

| 问题 | 实测结论 |
| --- | --- |
| TD-008：CPU 形态吞吐 | **1.5–3.01 条/秒**（全量 8750 条 48 分 25 秒，3.01 条/秒；补 750 条 5 分 08 秒，2.44 条/秒）。1 万条短评论约 **55–110 分钟**；比 design §2.1 的经验值（1 万条 10–25 分钟）慢约 4 倍。日批若真到 1 万条会超过 design §9「全链路 ≤40 分钟」的预算 → 新登记 **TD-025**：M2 收口前评估（切 GPU profile / 调 `--max-batch-tokens` 与客户端批上限 / 或接受夜跑窗口） |
| TD-014：内存 | 峰值 3.02 GiB / 3.5 GiB，运行稳定未 OOM；维持 3.5G 限额，不再上调 |

复现命令（容器内）：

```powershell
docker compose exec -T api python -m app.cli evidence embed --limit 8     # 单批冒烟
docker compose exec -T postgres sh -lc 'psql -U "$POSTGRES_USER" -d demand_radar -Atc "select id,task_name,added_count,started_at,finished_at from task_run order by id desc limit 5"'
```