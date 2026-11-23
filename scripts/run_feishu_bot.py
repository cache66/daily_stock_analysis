#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞书 Stream 机器人常驻入口（只跑机器人，不起 Web 服务）。

用途：给 systemd / launchd 这类进程管理器用。手机在飞书里发指令 → 本机执行 → 回结果，
不需要公网 IP、不需要内网穿透（走飞书官方 WebSocket 长连接）。

前置条件（见 docs/bot/手机控制电脑-AB方案.md）：
1. `.env` 里配置 FEISHU_APP_ID / FEISHU_APP_SECRET，并设 FEISHU_STREAM_ENABLED=true；
2. 飞书开放平台里给应用开通「机器人」能力、订阅 `im.message.receive_v1`（长连接模式）并发布版本；
3. 已安装 `lark-oapi`（`./.venv-linux/bin/pip install lark-oapi`）。

退出码：0 正常退出；2 配置缺失（缺 App ID/Secret）。
"""

from __future__ import annotations

import logging
import signal
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("feishu_bot")


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - dotenv 是既有依赖
        return
    load_dotenv(PROJECT_ROOT / ".env")


def _mask(value: str) -> str:
    text = str(value or "")
    if len(text) <= 8:
        return "***" if text else "(空)"
    return f"{text[:6]}…{text[-4:]}"


def _fetch_tenant_token(app_id: str, app_secret: str, domain: str) -> str:
    import requests

    base = "https://open.larksuite.com" if domain == "lark" else "https://open.feishu.cn"
    resp = requests.post(
        f"{base}/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": app_id, "app_secret": app_secret},
        timeout=10,
    )
    payload = resp.json()
    if payload.get("code") != 0:
        raise RuntimeError(f"{payload.get('code')} {payload.get('msg')}")
    return str(payload.get("tenant_access_token") or "")


def _whoami(config) -> int:
    """打印本进程对应的飞书应用身份（排查「发给了另一个同名机器人」用）。"""
    import requests

    app_id = str(getattr(config, "feishu_app_id", "") or "")
    app_secret = str(getattr(config, "feishu_app_secret", "") or "")
    domain = str(getattr(config, "feishu_domain", "feishu") or "feishu")
    base = "https://open.larksuite.com" if domain == "lark" else "https://open.feishu.cn"
    if not app_id or not app_secret:
        print("缺少 FEISHU_APP_ID / FEISHU_APP_SECRET")
        return 2
    try:
        token = _fetch_tenant_token(app_id, app_secret, domain)
        resp = requests.get(
            f"{base}/open-apis/bot/v3/info",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
        payload = resp.json()
    except Exception as exc:  # noqa: BLE001 - 排查命令要给出可读原因
        print(f"查询失败：{exc}")
        return 2
    if payload.get("code") != 0:
        print(f"查询失败：{payload.get('code')} {payload.get('msg')}")
        return 2
    info = payload.get("bot") or {}
    print("app_id      :", app_id)
    print("bot_name    :", info.get("app_name") or "(未知)")
    print("bot_open_id :", info.get("open_id") or "(未知)")
    print("domain      :", domain)
    print("直达链接    :", f"https://applink.feishu.cn/client/bot/open?appId={app_id}")
    print()
    print("提示：飞书里可能同时存在多个同名机器人。用上面的直达链接打开会话，")
    print("     或用 bot_open_id 与开发者后台「事件与回调」里的机器人身份对照，")
    print("     即可确认自己发给了哪个应用。")
    return 0


def main() -> int:
    _load_env()
    try:
        from src.config import get_config

        config = get_config()
    except Exception as exc:  # noqa: BLE001 - 配置加载失败要给出可读原因
        logger.error("加载配置失败：%s", exc)
        return 2

    app_id = str(getattr(config, "feishu_app_id", "") or "")
    app_secret = str(getattr(config, "feishu_app_secret", "") or "")
    if not app_id or not app_secret:
        logger.error(
            "缺少飞书应用凭据：请先在 .env 里配置 FEISHU_APP_ID / FEISHU_APP_SECRET"
            "（飞书开放平台 → 应用 → 凭证与基础信息），并设 FEISHU_STREAM_ENABLED=true。"
        )
        return 2
    if not bool(getattr(config, "feishu_stream_enabled", False)):
        logger.warning(
            "FEISHU_STREAM_ENABLED 不是 true，但本进程是专用于 Stream 机器人的，继续启动。"
        )

    try:
        from bot.platforms import FEISHU_SDK_AVAILABLE, start_feishu_stream_background
    except Exception as exc:  # noqa: BLE001
        logger.error("导入飞书平台适配器失败：%s", exc)
        return 2
    if not FEISHU_SDK_AVAILABLE:
        logger.error("未安装 lark-oapi：请运行 ./.venv-linux/bin/pip install lark-oapi")
        return 2

    logger.info("启动飞书 Stream 机器人：app_id=%s domain=%s", _mask(app_id),
                getattr(config, "feishu_domain", "feishu"))
    if not start_feishu_stream_background():
        logger.error("飞书 Stream 客户端启动失败（检查 App ID/Secret 是否正确、应用是否已发布）")
        return 2

    stop_flag = {"stop": False}

    def _handle(signum, _frame):
        logger.info("收到信号 %s，准备退出", signum)
        stop_flag["stop"] = True

    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)

    from bot.platforms import get_feishu_stream_client

    logger.info("飞书 Stream 机器人已启动，等待消息（Ctrl-C / systemctl stop 退出）")
    while not stop_flag["stop"]:
        time.sleep(1)
    client = get_feishu_stream_client()
    if client is not None:
        client.stop()
    return 0


if __name__ == "__main__":
    if "--whoami" in sys.argv[1:]:
        _load_env()
        from src.config import get_config

        raise SystemExit(_whoami(get_config()))
    raise SystemExit(main())
