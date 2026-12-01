#!/usr/bin/env bash
# 安装/卸载热榜盘中定时刷新（systemd --user，盘中每 10 分钟检查一次）。
#
# 用法：
#   bash scripts/install_hot_board_refresh.sh            # 安装并启动
#   bash scripts/install_hot_board_refresh.sh --uninstall
#   bash scripts/install_hot_board_refresh.sh --dry-run  # 只打印将要写入的 unit
#
# 说明：
# - 东财人气榜/飙升榜是实时数据，夜间只生成一次快照；本 timer 在交易时段内定期刷新，
#   让首页看到的是较新的热度。非交易时段不跑（脚本自己判断，见 ExecStart 的 wrapper）。
# - 不是每 10 分钟真抓：脚本以「快照超过 50 分钟」为主闸门，只有**上一轮整组抓空**
#   （被限流、写出 hot_<日期>.failed.json）时才用 10 分钟间隔补抓，避免被限流时
#   干等下一个整点。
# - 生成后还会重建聚焦池并清首页缓存，所以页面上直接可见。
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
venv_python="$repo_root/.venv-linux/bin/python"
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
service_name="dsa-hot-board.service"
timer_name="dsa-hot-board.timer"

mode="install"
for arg in "$@"; do
  case "$arg" in
    --uninstall) mode="uninstall" ;;
    --dry-run) mode="dry-run" ;;
    -h|--help)
      sed -n '2,14p' "${BASH_SOURCE[0]}"
      exit 0
      ;;
    *)
      echo "未知参数：$arg" >&2
      exit 1
      ;;
  esac
done

if [[ "$mode" == "uninstall" ]]; then
  systemctl --user disable --now "$timer_name" 2>/dev/null || true
  rm -f "$unit_dir/$service_name" "$unit_dir/$timer_name"
  systemctl --user daemon-reload
  echo "已卸载 $timer_name"
  exit 0
fi

if [[ ! -x "$venv_python" ]]; then
  echo "找不到 $venv_python；请先创建虚拟环境（python -m venv .venv-linux）" >&2
  exit 1
fi

service_content=$(cat <<UNIT
[Unit]
Description=Daily Stock Analysis - Hot Board Refresh
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory=$repo_root
# 快照超过 50 分钟才重建（避免和夜间步骤重复抓）；上一轮抓空则 10 分钟补一次；
# 重建后同步刷新聚焦池
ExecStart=/bin/bash -lc '$venv_python scripts/build_hot_board.py --if-older-than 50 --retry-after-failure 10 && $venv_python scripts/build_focus_pool.py'
TimeoutStartSec=600
UNIT
)

timer_content=$(cat <<UNIT
[Unit]
Description=Refresh hot board every 10 min in trading hours

[Timer]
# 交易时段每 10 分钟检查一次（09:00~15:50 每小时的 :00/:10/.../:50）；
# 是否真去抓由脚本自己决定（50 分钟主闸门 + 抓空后 10 分钟补抓）
OnCalendar=*-*-* 09..15:00/10
Persistent=true

[Install]
WantedBy=timers.target
UNIT
)

if [[ "$mode" == "dry-run" ]]; then
  echo "将写入：$unit_dir/$service_name"; echo "-----"; echo "$service_content"
  echo; echo "将写入：$unit_dir/$timer_name"; echo "-----"; echo "$timer_content"
  exit 0
fi

mkdir -p "$unit_dir"
printf '%s\n' "$service_content" > "$unit_dir/$service_name"
printf '%s\n' "$timer_content" > "$unit_dir/$timer_name"
systemctl --user daemon-reload
systemctl --user enable "$timer_name"
# 已经装过时 enable --now 不会重读新的 OnCalendar，必须 restart 才会生效
systemctl --user restart "$timer_name"
echo "已安装并启动 $timer_name"
echo "查看状态：systemctl --user status $timer_name"
echo "下次触发：systemctl --user list-timers dsa-hot-board.timer"