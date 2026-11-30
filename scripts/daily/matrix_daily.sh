#!/usr/bin/env bash
# 个人策略矩阵（crontab 19:05 周一~五）：跑矩阵 + 后置同步 + 工作台后处理。
#
# 这是每日链路的主入口，末尾会调用 scripts/run_workbench_postprocess.sh 跑 30+ 个
# 研究后处理步骤（回执见 data/cache/workbench/receipts/<日期>/）。
# 安装（本机）：crontab 行
#   5 19 * * 1-5 bash <repo>/scripts/daily/matrix_daily.sh
set -u

REPO_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$REPO_ROOT" || exit 1

PY="./.venv-linux/bin/python"
[ -x "$PY" ] || PY="./.venv/bin/python"
[ -x "$PY" ] || PY="python3"

LOG=data/run_logs/matrix_daily.log
mkdir -p data/run_logs
TODAY=$(date '+%F')

exec 9>data/run_logs/.matrix_daily.lock
if ! flock -n 9; then
  echo "[matrix_daily] 已有任务在跑，跳过 $TODAY $(date '+%T')" >>"$LOG"
  exit 0
fi

IS_OPEN=$("$PY" scripts/is_trading_day.py --date "$TODAY" 2>>"$LOG")
if [ "$IS_OPEN" = "closed" ]; then
  echo "[matrix_daily] $TODAY 非交易日，跳过 $(date '+%T')" >>"$LOG"
  exit 0
fi
# 只有明确休市才跳过：日历查不到（unknown）时按交易日继续，宁可多跑不可漏一天。
if [ "$IS_OPEN" != "open" ]; then
  echo "[matrix_daily] 交易日历不可用（$IS_OPEN），按交易日继续 $(date '+%T')" >>"$LOG"
fi

echo "[matrix_daily] start snapshot=$TODAY $(date '+%T') (trade_cal=$IS_OPEN)" >>"$LOG"
"$PY" scripts/run_personal_strategy_matrix.py --snapshot-date "$TODAY" >>"$LOG" 2>&1
RC=$?
if [ "$RC" = "0" ]; then
  echo "[matrix_daily] post: stock_daily sync + dividend_t_watch + screen_deep_recovery + daily_review_export $(date '+%T')" >>"$LOG"
  # 全市场日线（Tushare 一次一日全量，约 5,200 行）：信号票 rebuild 只覆盖 250 只左右，
  # 不补全市场会让横截面/今日涨幅失真；失败不阻断后续步骤
  if timeout 600 "$PY" scripts/sync_full_market_daily.py --date "$TODAY" >>"$LOG" 2>&1; then
    echo "[matrix_daily] full market daily sync ok $(date '+%T')" >>"$LOG"
  else
    echo "[matrix_daily] full market daily sync failed（东财/Tushare 受限时降级，继续）$(date '+%T')" >>"$LOG"
  fi
  # stock_daily=评估/复盘唯一价格真源：把最近 10 天窗口内信号代码的前复权尾巴补齐
  # 2026-11-02 加 timeout：10-26 曾因 Baostock 单只 60s 超时逐只卡死，占用 flock
  # 7 天导致后续每日复盘全部跳过
  # 2026-11-08 加数据源回退：Baostock 黑名单时先补失败清单，再用 akshare(qfq) 重试
  # 2026-11-19 改：baostock 失败后改为「失败清单分片 + akshare」重试（单只约 6-7s，
  # 200+ 只单次 900s 必断；分片包装器见 scripts/rebuild_stock_daily_qfq_sharded.sh）
  if ./scripts/rebuild_stock_daily_qfq_sharded.sh "$(date -d '10 days ago' '+%F')" "$TODAY" 100 3 >>"$LOG" 2>&1; then
    echo "[matrix_daily] rebuild ok (sharded) $(date '+%T')" >>"$LOG"
  else
    echo "[matrix_daily] rebuild 回退仍失败（剩余见失败清单），继续后续步骤 $(date '+%T')" >>"$LOG"
  fi
  # 2026-11-11 接入：触板事件(涨停/炸板)落库，东财接口只留最近约 15 个交易日，
  # 必须每日累积才能算「近 10/20 日试盘次数」
  "$PY" scripts/sync_limit_touch.py >>"$LOG" 2>&1
  "$PY" scripts/dividend_t_watch.py >>"$LOG" 2>&1
  "$PY" scripts/screen_deep_recovery.py >>"$LOG" 2>&1
  "$PY" scripts/daily_review_export.py --days 21 >>"$LOG" 2>&1
  # 2026-10-03 接入：成功度总览 + 作战计划（AI 审核仅在本机 dsa-web 服务在线时启用）
  "$PY" scripts/strategy_scoreboard.py >>"$LOG" 2>&1
  AI_FLAG=""
  if [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:8000/ 2>/dev/null)" = "200" ]; then
    AI_FLAG="--ai-review"
  fi
  "$PY" scripts/daily_action_plan.py --update-profile "$AI_FLAG" >>"$LOG" 2>&1
fi
echo "[matrix_daily] done snapshot=$TODAY exit=$RC $(date '+%F %T')" >>"$LOG"
# 完成证据以上面的 done 为准；实际研究后处理顺序由仓库脚本维护。
POST_RC=0
bash scripts/run_workbench_postprocess.sh "$TODAY" "$PY" >>"$LOG" 2>&1 || POST_RC=$?
echo "[matrix_daily] workbench complete exit=$POST_RC $(date '+%F %T')" >>"$LOG"
if [ "$RC" != "0" ]; then exit "$RC"; fi
exit "$POST_RC"
