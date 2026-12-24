#!/usr/bin/env bash
# 已有 matrix 包装器在生产者 done 后调用；只编排本地研究后处理，不新增调度器。
# 用法：bash scripts/run_workbench_postprocess.sh YYYY-MM-DD [python_executable]
set -uo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd -- "$repo_root" || exit 1
board_date=${1:?Usage: run_workbench_postprocess.sh YYYY-MM-DD [python_executable]}
python_bin=${2:-python3}
post_rc=0
# 同一轮后处理的所有步骤共用批次号：回执用它做依赖校验（跨批次的旧成功回执不能放行）
export WORKBENCH_BATCH_ID=${WORKBENCH_BATCH_ID:-"${board_date//-/}-$(date +%H%M%S)-$$"}

run_step() {
  local step=$1
  shift
  local step_rc
  if [ "${WORKBENCH_RECEIPTS_ENABLED:-true}" = "true" ]; then
    # 经回执包装器执行：写 data/cache/workbench/receipts/<日期>/<步骤>.json，
    # 并校验声明的依赖步骤本轮是否 success（未就绪则不执行、记 dependency_blocked）。
    "$python_bin" scripts/workbench_step_runner.py run --step "$step" --date "$board_date" -- "$python_bin" "$@"
    step_rc=$?
  else
    # 回滚开关：退回直接执行，不写回执
    "$python_bin" "$@"
    step_rc=$?
    echo "[workbench_postprocess] step=$step exit=$step_rc"
  fi
  if (( step_rc != 0 )); then post_rc=1; fi
  return "$step_rc"
}

sync_rc=0
run_step cache_sync scripts/sync_cache_to_stock_daily.py || sync_rc=$?
# 日线覆盖率守卫：残缺日会让 T+1/T+3/T+5 回填与横截面失真（失败不阻断）
run_step coverage scripts/check_daily_coverage.py --date "$board_date" || true
run_step outcomes scripts/evaluate_track_outcomes.py --as-of "$board_date" || true
regime_rc=0
run_step signal_regime scripts/build_signal_regime.py --as-of "$board_date" || regime_rc=$?
if (( sync_rc == 0 && regime_rc == 0 )); then
  run_step admission scripts/track_from_board.py --date "$board_date" || true
else
  post_rc=1
  echo "[workbench_postprocess] step=admission skipped=dependencies_not_ready"
fi
# 龙虎榜：先同步事件与席位并生成当日 seat_stats，再跑方法（lhb_seat 依赖它）
run_step lhb scripts/sync_lhb.py --date "$board_date" --sides buy,sell || true
run_step lhb_stats scripts/lhb_seat_stats.py --as-of "$board_date" || true
# 走强待确认的次日复核（§8.6.2）：续强 + 大单，依赖前一交易日扫描快照与当日龙虎榜
if [ "${CONFIRM_BREAKOUT_ENABLED:-true}" = "true" ]; then
  run_step confirm_breakout scripts/confirm_breakout.py --date "$board_date" --write || true
else
  echo "[workbench_postprocess] step=confirm_breakout skipped=disabled"
fi
# 方法层：发现 → 建跟踪 → 状态（失败不阻断后续统计，但会记录退出码）
run_step methods scripts/run_shortline_methods.py --date "$board_date" || true
# 研究观察：对有 event_ref 的跟踪回填 T+n 表现（事件锚点从公告日算，缺失回退报告期）
if [ "${OBSERVE_TRACKS_ENABLED:-true}" = "true" ]; then
  run_step observe_tracks scripts/observe_research_tracks.py \
    --as-of "$board_date" --limit "${OBSERVE_TRACKS_LIMIT:-200}" || true
else
  echo "[workbench_postprocess] step=observe_tracks skipped=disabled"
fi
# 长线候选自动建案（2026-12-18 起默认关闭）：旧逻辑每天把新候选塞成 pending，
# 首页 ⑦ 已改为月度长线池（见下方 longterm_pool）；需要旧研究案候选时才手工开启。
if [ "${LONGTERM_CANDIDATES_ENABLED:-false}" = "true" ]; then
  run_step longterm_candidates scripts/select_longterm_candidates.py \
    --as-of "$board_date" --limit "${LONGTERM_CANDIDATES_LIMIT:-5}" --allow-network --write || true
else
  echo "[workbench_postprocess] step=longterm_candidates skipped=disabled"
fi
# 长线披露指纹：有效报告期/公告日/机构报告期/户数截至日前进才记一条，
# 首页 ⑦ 区分「有新披露 / 本地记录未变 / 数据待更新」，缓存未变不代表没有新公告
if [ "${LONGTERM_EVIDENCE_ENABLED:-true}" = "true" ]; then
  run_step longterm_evidence scripts/refresh_longterm_evidence.py \
    --as-of "$board_date" --limit "${LONGTERM_EVIDENCE_LIMIT:-50}" --refresh-sources || true
else
  echo "[workbench_postprocess] step=longterm_evidence skipped=disabled"
fi
# 流通市值快照：两类超跌都要求「盘子小 + 换手活跃」，缺快照就整类跳过
if [ "${MARKET_CAP_ENABLED:-true}" = "true" ]; then
  run_step market_cap scripts/fetch_market_cap.py --as-of "$board_date" || true
else
  echo "[workbench_postprocess] step=market_cap skipped=disabled"
fi
# 全量触发扫描（§8.6.3）：超跌/横盘/走强一次刷完，只落快照不建案
if [ "${SCAN_TRIGGERS_ENABLED:-true}" = "true" ]; then
  run_step scan_triggers scripts/scan_triggers.py \
    --as-of "$board_date" --write --limit "${SCAN_TRIGGERS_LIMIT:-100}" || true
else
  echo "[workbench_postprocess] step=scan_triggers skipped=disabled"
fi
# 到期复核巡检：记逾期，连续 3 次没人复核自动降 quiescent（不自动关闭）
if [ "${REVIEW_SWEEP_ENABLED:-true}" = "true" ]; then
  run_step review_sweep scripts/review_research_tracks.py sweep \
    --as-of "$board_date" --limit "${REVIEW_SWEEP_LIMIT:-50}" || true
else
  echo "[workbench_postprocess] step=review_sweep skipped=disabled"
fi
# 股东户数抽查（Tushare 接口实测 1 次/小时，只抽 1 只；限频/失败不影响链路）
run_step holder_crosscheck scripts/fetch_sub_new_holders.py \
  --skip-legacy --tushare-crosscheck --tushare-limit 1 || true

stats_rc=0
run_step stats scripts/build_replay_stats.py --as-of "$board_date" || stats_rc=$?
run_step cards scripts/build_experience_cards.py --as-of "$board_date" || true
run_step board scripts/build_today_board.py --date "$board_date" || true
# 复盘缓存（东财涨停/炸板池）：失败只降级为日线近似，不阻塞后续步骤
run_step review scripts/build_market_review.py --date "$board_date" || true
# 当日快讯（东财/同花顺/新浪）：单源失败不阻断首页
run_step news scripts/fetch_market_news.py --date "$board_date" || true
# 今日热榜（东财人气/飙升榜 + 热度关键词 + AI 归纳）：只出注意力，不选票
run_step hot_board scripts/build_hot_board.py --as-of "$board_date" --refresh-news || true
# 聚焦池（注意力 × 资金 × 结构，10~15 只）：依赖 hot_board 与 review
run_step focus_pool scripts/build_focus_pool.py --as-of "$board_date" || true
# ⑧ 强势票（近 5 日涨幅，读本地行情库）：依赖行情同步与 review 打标
run_step strong_watch scripts/build_strong_watch.py --as-of "$board_date" || true
# 持续强板块跟踪（3/5/10/20 日窗口，多日持续口径，不按单日重排）：只读本地缓存
run_step sector_persistence scripts/build_sector_persistence.py --as-of "$board_date" || true
# 炸板窗口（③ 卡片要看的首封后跌破时间与炸板瞬间成交额）：只补缺失，失败不阻断
run_step break_windows scripts/fill_break_windows.py --date "$board_date" || true
# 长线观察池（月度低频，不是每日轮动）：同月已有快照会直接跳过；老成员未破硬门槛不换股
if [ "${LONGTERM_POOL_ENABLED:-true}" = "true" ]; then
  run_step longterm_pool scripts/build_longterm_pool.py --as-of "$board_date" --if-due || true
else
  echo "[workbench_postprocess] step=longterm_pool skipped=disabled"
fi
# 首屏预热：复盘/热榜/聚焦池/强势票/快讯都已就绪，先建一版首页缓存，让晚上打开
# 页面直接命中（页面只读缓存，缓存没有就只显示"生成中"）。后面那些慢步骤
# （龙虎榜明细、账本、周总结、炸板跟踪、补炸板时段）跑完会在文件末尾再建一次。
# 这里不写回执，避免污染 steps 校验。
echo "[workbench_postprocess] step=home_early 首屏预热"
"$python_bin" scripts/build_workbench_home.py --date "$board_date" || true
# 数据源体检（只记录可用性/降级，不阻断链路）
run_step source_health scripts/probe_akshare_health.py --date "$board_date" || true
# 外部关注度（千股千评）：默认关闭；开启后抓当天快照供 ⑨ 卡片只读展示
if [ "${EXTERNAL_COMMENT_ENABLED:-false}" = "true" ]; then
  run_step external_comment scripts/external_signal_snapshot.py || true
else
  echo "[workbench_postprocess] step=external_comment skipped=disabled"
fi
# 龙虎榜情形分类（位置+资金方向+席位性质）：只做观察与分桶前向统计
run_step lhb_patterns scripts/lhb_patterns.py --date "$board_date" || true
# 每日复盘总结（剔除科创/北交/ST、席位<1000万不计）：有钱在玩 / 割肉后接 / 在撤 / 散户盘
run_step lhb_daily scripts/lhb_daily_review.py --date "$board_date" || true
# 常客跟踪：反复上榜的票 + 每次上榜后的表现（只读长历史 CSV，不联网）
run_step lhb_tracker scripts/lhb_stock_tracker.py --date "$board_date" || true
# 复盘验证账本：把各档名单的 T+1/T+3 结果结账（真实前向 + 补录回溯）
run_step ledger scripts/build_review_ledger.py --as-of "$board_date" || true
# 周总结：日频数据按周聚合（情绪走势 / 账本本周vs上周 / 名单盈亏 / 常客 / 板块 / 待验证）
# 季度披露数据（股东户数、机构持仓）不进周总结，留给月/季总结
run_step weekly scripts/build_weekly_review.py --as-of "$board_date" || true
# 首页缓存预热：让浏览器冷启动直接命中 data/cache/workbench
# 最终首页才请求 AI 初筛并按缓存有效期补公司资料；首屏预热和页面请求均只读。
run_step home scripts/build_workbench_home.py --date "$board_date" --refresh-companies --ai-shortlist || true
# 炸板后跟踪（独立页面）：逐只拉资金流/炸板时段，现算很慢，夜间先落缓存
run_step broken_followup scripts/build_broken_followup.py --date "$board_date" || true
if (( sync_rc == 0 && regime_rc == 0 && stats_rc == 0 )); then
  run_step preview scripts/build_workbench_preview.py --date "$board_date" || true
else
  echo "[workbench_postprocess] step=preview skipped=dependencies_not_ready"
fi
exit "$post_rc"
