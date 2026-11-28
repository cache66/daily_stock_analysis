#!/usr/bin/env bash
# 安装/卸载政策快讯常驻服务（systemd --user，不需要 root）。
#
# 用法：
#   bash scripts/install_news_flash_service.sh            # 安装并启动
#   bash scripts/install_news_flash_service.sh --uninstall
#   bash scripts/install_news_flash_service.sh --dry-run  # 只打印将要写入的 unit
#
# 说明：
# - unit 文件用**当前仓库路径**生成，仓库里不含任何写死的机器路径；
# - 用户级 systemd 默认在你登录后才跑；要开机即起（不登录也能起），执行一次
#   `loginctl enable-linger "$USER"`（可能需要管理员授权）。
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
venv_python="$repo_root/.venv-linux/bin/python"
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
unit_name="dsa-news-flash.service"
unit_path="$unit_dir/$unit_name"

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
  systemctl --user disable --now "$unit_name" 2>/dev/null || true
  rm -f "$unit_path"
  systemctl --user daemon-reload
  echo "已卸载 $unit_name"
  exit 0
fi

if [[ ! -x "$venv_python" ]]; then
  echo "找不到 $venv_python；请先创建虚拟环境（python -m venv .venv-linux）" >&2
  exit 1
fi

unit_content=$(cat <<UNIT
[Unit]
Description=Daily Stock Analysis - News Flash Watcher
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
Type=simple
WorkingDirectory=$repo_root
ExecStart=$venv_python $repo_root/scripts/news_flash_watch.py --loop
Environment=PYTHONUNBUFFERED=1
Restart=on-failure
RestartSec=30
TimeoutStopSec=30

[Install]
WantedBy=default.target
UNIT
)

if [[ "$mode" == "dry-run" ]]; then
  echo "将写入：$unit_path"
  echo "-----"
  echo "$unit_content"
  exit 0
fi

mkdir -p "$unit_dir"
printf '%s\n' "$unit_content" > "$unit_path"
systemctl --user daemon-reload
systemctl --user enable --now "$unit_name"
echo "已安装并启动 $unit_name"
echo "查看状态：systemctl --user status $unit_name"
echo "查看日志：journalctl --user -u $unit_name -f"
