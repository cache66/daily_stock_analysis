#!/usr/bin/env bash
# 图形结构扫描（crontab 19:00 周一~五）：
#   ① 指数补数（000300，供 corr/β）
#   ② 上涨结构扫描（日常口径 --min-up-ratio 58，含伪强势检测）
#   ③ 保留票五段式快照（新闻催化 / 最新报告期+年度 / 技术 / 筹码 / 一句话）
#
# 时点说明：warm（18:40）通常 18:45 完成，19:00 起步早于 matrix（19:05），互不阻塞。
# 说明：58% 为日常放宽口径（多挖中型票）；60% 严格口径可自加参数。
# 用法：bash scripts/daily/structure_scan_daily.sh    （crontab：0 19 * * 1-5）
set -u

REPO_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$REPO_ROOT" || exit 1

PY="./.venv-linux/bin/python"
[ -x "$PY" ] || PY="./.venv/bin/python"
[ -x "$PY" ] || PY="python3"

TODAY=$(date +%F)
TAG=$(date +%Y%m%d)
LOG=data/run_logs/structure_scan_daily.log
mkdir -p data/run_logs
# 完成证据合同（与 matrix/screening/warm 一致）：done 行必须带 exit=<rc>，
# 退出码取「第一个失败步骤」，cron 也按该值返回；总览据此判 ok/failed，不再降级。
RC=0
{
  echo "===== start $TODAY $(date '+%T') ====="
  # 指数补数只影响 corr/β 输入：失败记告警、不判整批失败，避免拖累结构扫描主产出
  "$PY" scripts/backfill_index_daily.py --codes 000300 || echo "[warn] 指数补数失败（corr/β 可能沿用旧数据）"
  "$PY" scripts/screen_updays_structure.py --min-up-ratio 58 --date "$TODAY"
  scan_rc=$?
  if [ "$scan_rc" -ne 0 ]; then
    echo "[error] 上涨结构扫描失败 rc=$scan_rc"
    RC=$scan_rc
  fi
  CSV="data/strategy_review/screen_updays_structure_${TAG}.csv"
  if [ "$scan_rc" -ne 0 ]; then
    : # 扫描已失败，不再基于旧 CSV 生成快照，避免产物与当日扫描不一致
  elif [ -f "$CSV" ]; then
    "$PY" scripts/analyze_stock_profile.py --from-csv "$CSV" --status 保留 --date "$TODAY"
    profile_rc=$?
    if [ "$profile_rc" -ne 0 ]; then
      echo "[error] 五段式快照失败 rc=$profile_rc"
      RC=$profile_rc
    fi
  else
    echo "[warn] 未生成扫描 CSV（可能 0 命中），跳过快照"
  fi
  echo "===== done $(date '+%F %T') exit=$RC ====="
} >>"$LOG" 2>&1
exit "$RC"
