# -*- coding: utf-8 -*-
"""记录飞书机器人最近一次会话，供其他进程主动推送（新闻快讯等）。

飞书 App Bot 主动推送需要 ``chat_id`` 或用户 ``open_id``。本仓库当前只配置了
App Bot + Stream（没有 ``FEISHU_CHAT_ID``），所以机器人每次收到消息时把会话记到
``data/cache/bot/feishu_last_contact.json``；新闻快讯进程读取它作为默认收件人。
用户只要在飞书里给机器人发过一条消息，后续就能收到主动推送。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONTACT_PATH = PROJECT_ROOT / "data" / "cache" / "bot" / "feishu_last_contact.json"


def record_contact(
    *,
    chat_id: str,
    user_id: str = "",
    chat_type: str = "",
    path: Optional[Path] = None,
) -> Dict[str, Any]:
    """写最近会话；``chat_id`` 为空时直接忽略（不让坏数据覆盖旧值）。"""
    chat_id = str(chat_id or "").strip()
    if not chat_id:
        return {}
    target = path or CONTACT_PATH
    payload = {
        "chat_id": chat_id,
        "user_id": str(user_id or "").strip(),
        "chat_type": str(chat_type or "").strip(),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(target)
    return payload


def load_contact(path: Optional[Path] = None) -> Dict[str, Any]:
    target = path or CONTACT_PATH
    if not target.is_file():
        return {}
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}
