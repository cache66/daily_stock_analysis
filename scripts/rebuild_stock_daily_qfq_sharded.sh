#!/usr/bin/env bash
# rebuild_stock_daily_qfq 分片包装器（2026-11-19）
#
# 背景：东财 push2his 被封后，akshare 回退每只约 6-7s，窗口内 200+ 只票需要 20+
# 分钟；单次 timeout 900s 必然中断，失败清单永远补不完（11-19 实测连续 8 个交易日
# 失败）。这里把失败清单切成小片，每片单独限时，只要求「整体有进展」。
#
# 用法：rebuild_stock_daily_qfq_sharded.sh <start-date> <end-date> [shard_size] [max_shards]
set -uo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd -- "$repo_root" || exit 1

start_date=${1:?Usage: rebuild_stock_daily_qfq_sharded.sh <start-date> <end-date> [shard_size] [max_shards]}
end_date=${2:?Usage: rebuild_stock_daily_qfq_sharded.sh <start-date> <end-date> [shard_size] [max_shards]}
shard_size=${3:-100}
max_shards=${4:-3}
python_bin=${PYTHON_BIN:-./.venv-linux/bin/python}
baostock_timeout=${BAOSTOCK_TIMEOUT:-900}
shard_timeout=${SHARD_TIMEOUT:-900}
failed=data/run_logs/rebuild_stock_daily_qfq_failed_codes.txt

echo "[rebuild_sharded] window=$start_date~$end_date shard=$shard_size max=$max_shards"

# 第一优先：baostock（单只快；被封时通常快速失败）
if timeout "$baostock_timeout" "$python_bin" scripts/rebuild_stock_daily_qfq.py \
  --start-date "$start_date" --end-date "$end_date"; then
  echo "[rebuild_sharded] ok (baostock)"
  exit 0
fi

# 回退：失败清单分片 + akshare(qfq)，每片独立超时，按「清单是否变小」判断进展
shard=0
while [ -s "$failed" ] && [ "$shard" -lt "$max_shards" ]; do
  shard=$((shard + 1))
  before=$(wc -l < "$failed")
  timeout "$shard_timeout" "$python_bin" scripts/rebuild_stock_daily_qfq.py \
    --retry-failed --source akshare --max-attempts 1 \
    --limit "$shard_size" \
    --start-date "$start_date" --end-date "$end_date"
  after=0
  if [ -s "$failed" ]; then
    after=$(wc -l < "$failed")
  fi
  echo "[rebuild_sharded] shard $shard: $before -> $after"
  if [ "$after" -ge "$before" ]; then
    echo "[rebuild_sharded] no progress this shard, stop"
    break
  fi
done

if [ -s "$failed" ]; then
  remaining=$(wc -l < "$failed")
  echo "[rebuild_sharded] still failing: $remaining codes (see $failed)"
  exit 2
fi

echo "[rebuild_sharded] ok (akshare sharded)"
exit 0
