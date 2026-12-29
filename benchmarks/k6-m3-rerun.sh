#!/usr/bin/env bash
# Hotfix C 最终复测脚本（D17-P5；复审后 F4 证据补强）：
# 1) 低并发内容冒烟（VUS=2 × 8s，带响应体，断言页面内容标记）
# 2) 五场景 200 VU × 5 分钟压测（DISCARD_BODIES=1）+ 逐场景统计前端报错/API 500/连接池超时日志
# 3) 200 VU × 30s 带响应体内容断言（档案/需求卡/搜索页，直接证明高并发下未返回降级页）
set -u
cd "$(dirname "$0")/.."
BW="$(cygpath -m "$PWD")/benchmarks"
K6="/benchmarks/.bin/k6-linux/k6-v2.4.0-linux-amd64/k6"
LOG="benchmarks/k6-m3-rerun.log"
TSV="benchmarks/k6-m3-rerun.tsv"
: > "$LOG"
printf 'phase\tscenario\tstart\tend\tfrontend_errors\tapi_500_or_pool\n' > "$TSV"

k6run() { # phase scenario vus dur discard tag
  local phase=$1 s=$2 vus=$3 dur=$4 discard=$5 tag=$6
  local start_iso start_epoch end_iso fe api_err
  start_iso=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  echo "=== [$phase/$tag] $s vus=$vus dur=$dur discard=$discard start=$start_iso" >> "$LOG"
  MSYS_NO_PATHCONV=1 docker run --rm --network demand-radar_default \
    -v "$BW:/benchmarks" -w /benchmarks \
    -e SCENARIO="$s" -e VUS="$vus" -e DURATION="$dur" -e SLEEP_SECONDS=1 -e DISCARD_BODIES="$discard" \
    demand-radar-backend:local "$K6" run --no-color \
    --summary-trend-stats 'avg,min,med,max,p(90),p(95),p(99)' \
    --summary-export "/benchmarks/k6-m3-final-$tag.json" /benchmarks/k6-m3.js >> "$LOG" 2>&1
  end_iso=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  fe=$(docker compose logs frontend --since "$start_iso" 2>/dev/null | grep -cE 'api status=|api error=|unexpected shape|degraded' || true)
  api_err=$(docker compose logs api --since "$start_iso" 2>/dev/null | grep -cE '" 500 |Traceback|QueuePool limit' || true)
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$phase" "$s" "$start_iso" "$end_iso" "$fe" "$api_err" >> "$TSV"
}

echo "== 1) content smoke (VUS=2 x 8s, bodies kept) ==" >> "$LOG"
for s in home profile cluster search_ssr search_api; do
  k6run smoke "$s" 2 8s 0 "smoke-$s"
done

echo "== 2) 200 VU x 5m perf runs + docker stats + log counts ==" >> "$LOG"
SAMPLE_CSV="benchmarks/k6-m3-docker-stats-final.csv"
rm -f "$SAMPLE_CSV"
bash benchmarks/sample-docker-stats.sh "$PWD/$SAMPLE_CSV" 1900 &
SAMPLER_PID=$!
for s in home profile cluster search_ssr search_api; do
  k6run perf "$s" 200 5m 1 "perf-$s"
done
kill "$SAMPLER_PID" 2>/dev/null || true
wait "$SAMPLER_PID" 2>/dev/null || true

echo "== 3) 200 VU x 30s content assertions (bodies kept) ==" >> "$LOG"
for s in home profile cluster search_ssr; do
  k6run load-content "$s" 200 30s 0 "loadcontent-$s"
done

echo DONE >> "$LOG"
