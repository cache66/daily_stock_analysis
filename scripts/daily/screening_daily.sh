#!/usr/bin/env bash
# screening Top-N 每日采集（crontab 18:10 周一~五）。
#
# 幂等：同 (signal_type, signal_date) 重跑为替换式重生成；非交易日/收盘前会回落到
# 上一交易日。
# 安装（本机）：crontab 行
#   10 18 * * 1-5 bash <repo>/scripts/daily/screening_daily.sh
# 18:00 后跑是为了用 DeepSeek 错峰半价时段。
set -u

REPO_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$REPO_ROOT" || exit 1

PY="./.venv-linux/bin/python"
[ -x "$PY" ] || PY="./.venv/bin/python"
[ -x "$PY" ] || PY="python3"

LOG=data/run_logs/screening_snapshots.log
mkdir -p data/run_logs
echo "[screening] start $(date '+%F %T')" >>"$LOG"
SCREENING_ENABLED=true "$PY" scripts/collect_screening_snapshots.py \
  --strategies momentum_quality,shrink_pullback,dual_low --top-n 20 >>"$LOG" 2>&1
RC=$?
echo "[screening] done exit=$RC $(date '+%F %T')" >>"$LOG"
exit "$RC"
