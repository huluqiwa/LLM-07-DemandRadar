#!/usr/bin/env bash
# 采样 demand-radar 各容器的 docker stats（约每 5 秒一轮），追加写成 CSV，供压测报告引用。
# 用法：benchmarks/sample-docker-stats.sh <out.csv> [duration_seconds]
#   out.csv            输出文件（不存在会新建并写表头）
#   duration_seconds   采样时长，默认 1800 秒
# 说明：docker stats --no-stream 单次调用本身约 2 秒，所以实际间隔约 5–7 秒。
set -euo pipefail

OUT="${1:?usage: sample-docker-stats.sh <out.csv> [duration_seconds]}"
DURATION="${2:-1800}"

if [ ! -f "$OUT" ]; then
  echo "ts,name,mem_usage,mem_percent,cpu_percent" > "$OUT"
fi

END=$(( $(date +%s) + DURATION ))
while [ "$(date +%s)" -lt "$END" ]; do
  ts="$(date +%H:%M:%S)"
  names="$(docker ps --filter 'name=demand-radar-' --format '{{.Names}}')"
  if [ -n "$names" ]; then
    # shellcheck disable=SC2086  # names 需要按空格拆成多个参数
    docker stats --no-stream --format '{{.Name}},{{.MemUsage}},{{.MemPerc}},{{.CPUPerc}}' $names 2>/dev/null |
      while IFS= read -r line; do
        echo "$ts,$line" >> "$OUT"
      done
  fi
  sleep 5
done
