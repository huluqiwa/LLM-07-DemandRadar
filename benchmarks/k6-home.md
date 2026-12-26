# benchmarks/k6-home.md — 榜单首页 200 VU 压测报告（DR-031 GWT-3）

> 测量时间：2026-12-26 17:12:48 ~ 17:17:48（CST）。被测：`GET http://frontend:3000/`（Next 16.5.3 SSR 首页，4 个 Node cluster worker + 进程内 HTML 缓存 300s + 后端 Redis 榜单缓存 300s）。
> 压测工具：k6 v2.4.0（linux/amd64，在 compose 同网络的临时容器内运行，挂载 `benchmarks/k6-home.js`），排除 Windows 宿主机 Docker 端口转发代理的吞吐瓶颈与额外 RTT。
> 脚本：`benchmarks/k6-home.js`（`VUS=200`、`DURATION=5m`、`SLEEP_SECONDS=1`、`DISCARD_BODIES=1`）。

## 1. 结果（GWT-3：200 VU 持续 5 分钟，P95 ≤ 1.5s、错误率 ≤ 0.5%）

| 指标 | 实测 | 目标 | 结论 |
| --- | --- | --- | --- |
| 并发 VU | 200 全程 | 200 VU × 5 分钟 | ✅ |
| 请求总数 / 吞吐 | 45,962 次 / 152.53 req/s | — | — |
| 检查通过率 | 100.00%（45,962/45,962，状态码 200） | — | ✅ |
| HTTP 错误率 | 0.00%（0 / 45,962） | ≤ 0.5% | ✅ |
| 延迟 P50（中位） | 127.41 ms | — | — |
| 延迟 P90 | 871.07 ms | — | — |
| 延迟 P95 | **1.12 s**（1123.12 ms） | ≤ 1.5 s | ✅ |
| 延迟 P99 | 1.78 s（1776.44 ms） | 仅记录 | — |
| 延迟 avg / min / max | 306.07 ms / 3.45 ms / 4.41 s | — | — |

压测期间容器资源占用（`docker stats` 每 5 秒采样，共 43 轮/容器；数据见 `benchmarks/k6-home-docker-stats.csv`）：

| 容器 | 内存峰值 / 限额 | CPU 峰值 | CPU 均值 |
| --- | --- | --- | --- |
| frontend | 297.8 MiB / 768 MiB | 606.9%（约 6.1 核） | 358.5% |
| api | 121.3 MiB / 1536 MiB | 99.1% | 9.4% |
| postgres | 78.1 MiB / 3072 MiB | 23.2% | 1.4% |
| redis | 10.0 MiB / 1024 MiB | 24.0% | 2.5% |

## 2. 结果说明与调优过程（如实记录）

1. **首次失败暴露真实瓶颈（2026-12-26 16:40，单 worker、宿主机 k6）**：200 VU × 5 分钟 P95 = 4.23s、错误率 4.74%，未达标。原因：单 Node 进程每请求重做 React SSR（约 12–18ms/req，单进程上限约 55 req/s），200 VU 排队。
2. **第一轮修复**：首页增加进程内页面级 HTML 缓存（`frontend/lib/home-html-cache.ts`，TTL 300s、过期单飞刷新、降级态只缓存 5s），保持 `force-dynamic` SSR 语义且缓存与后端 Redis TTL 对齐；下一步暴露宿主机 `k6 → 127.0.0.1:3000` 经 Docker Desktop 端口转发吞吐只有约 120–150 req/s（宿主机 30 秒测试 P95 仍在 0.9–2.1s 波动），不能代表服务端能力。
3. **改为同网络容器内压测 + 最终配置**：k6 跑在 compose 网络内直连 `frontend:3000`；前端用 `frontend/cluster-server.cjs` 启动 4 个 worker 共享端口；`next.config.mjs` 关闭每请求 gzip（`compress: false`，一期内网带宽充足，压缩留给层 3 网关，已登记技术债 TD-051）。同配置连续两次 5 分钟压测均通过：P95 = 774.07 ms（16:56 轮）与 1.12 s（17:12 轮）；上表为 17:12 轮（含 P99 口径）。
4. **环境备注（未隐瞒）**：按 `docs/design.md §12` 理想条件是停掉 `campus-elf` 项目容器后压测；执行时 `campus-elf` 仍在运行（约 5.0 GiB 内存，CPU 空载），未达到严格隔离。测试期间 demand-radar 各容器资源均未触顶（frontend 内存峰值 297.8/768 MiB），结果按“带背景负载仍通过”记录，偏保守；正式基线可在停掉后复测。
5. **响应体说明**：`DISCARD_BODIES=1` 仅让 k6 丢弃响应体以降低压测机开销，服务端仍返回完整约 77 KB HTML；首页内容断言（≥1 张需求卡、数据截止日、无“今天/今日”）由单独的带响应体冒烟与后端 245 项测试覆盖。

## 3. 复现命令

```powershell
# 1) 构建并启动（等待 frontend healthy）
docker compose build frontend
docker compose up -d frontend
docker compose ps frontend

# 2) 同网络容器内跑 k6（Linux 二进制放在 benchmarks/.bin，已被 .gitignore 忽略）
docker run --rm --network demand-radar_default `
  -v "${PWD}\benchmarks:/benchmarks" -w /benchmarks `
  -e HOME_URL=http://frontend:3000/ -e VUS=200 -e DURATION=5m -e SLEEP_SECONDS=1 -e DISCARD_BODIES=1 `
  demand-radar-backend:local /benchmarks/.bin/k6-linux/k6-v2.4.0-linux-amd64/k6 run `
  --no-color --summary-trend-stats 'avg,min,med,max,p(90),p(95),p(99)' `
  --summary-export /benchmarks/k6-home-summary.json /benchmarks/k6-home.js
```

## 4. 结论

GWT-3 达标：200 VU × 5 分钟，P95 = 1.12s ≤ 1.5s，错误率 0.00% ≤ 0.5%；容器资源未超限额。若后续压测 P95 接近阈值，可通过 `FRONTEND_WORKERS` 环境变量上调 worker 数（默认 4，实测 6/8 可进一步降延迟，内存仍有余量）或到层 3 用网关缓存/压缩。