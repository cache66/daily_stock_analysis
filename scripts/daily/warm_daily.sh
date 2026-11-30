#!/usr/bin/env bash
# 每日 18:40 缓存「补数 + 预热」（为个人策略矩阵加速；不做分析、不落快照）。
#
# 步骤：① 按交易日批量补历史缓存（Tushare daily(trade_date)，分钟级）
#       ② 预热 K 线 / 业绩缓存（参数与 run_personal_strategy_matrix 的预热步骤一致）
# 安装（本机）：crontab 行
#   40 18 * * 1-5 bash <repo>/scripts/daily/warm_daily.sh
# 幂等：补数只补缺；预热全命中缓存时秒级完成；非交易日为无害空跑。
set -u

REPO_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$REPO_ROOT" || exit 1

PY="./.venv-linux/bin/python"
[ -x "$PY" ] || PY="./.venv/bin/python"
[ -x "$PY" ] || PY="python3"

LOG=data/run_logs/warm_daily.log
mkdir -p data/run_logs
TODAY=$(date '+%F')
COMPACT=$(date '+%Y%m%d')

echo "[warm_daily] start $TODAY $(date '+%T')" >>"$LOG"

# ① 按日批量补数；今天工作日但数据未就绪时，10 分钟后重试一次
PATCH_OUT=$("$PY" scripts/patch_history_cache_by_date.py --snapshot-date "$TODAY" --lookback-days 8 2>&1)
echo "$PATCH_OUT" >>"$LOG"
if [ "$(date '+%u')" -le 5 ] && ! printf '%s' "$PATCH_OUT" | grep -q "$COMPACT"; then
  echo "[warm_daily] today=$COMPACT 未出现在补数结果，10 分钟后重试（数据源延迟）" >>"$LOG"
  sleep 600
  PATCH_OUT=$("$PY" scripts/patch_history_cache_by_date.py --snapshot-date "$TODAY" --lookback-days 8 2>&1)
  echo "$PATCH_OUT" >>"$LOG"
fi

# ② 预热（与矩阵 runner 的预热参数一致）
"$PY" scripts/warm_local_strategy_cache.py \
  --snapshot-date "$TODAY" \
  --output-root data/runtime/cache_prewarm \
  --top-n 0 \
  --earnings-top-n 300 \
  --kline-days 160 \
  --event-catalog-max-age-minutes 15 \
  --log-level INFO >>"$LOG" 2>&1
WARM_RC=$?

echo "[warm_daily] done exit=$WARM_RC $(date '+%F %T')" >>"$LOG"
exit "$WARM_RC"
