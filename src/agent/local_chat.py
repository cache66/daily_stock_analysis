# -*- coding: utf-8 -*-
"""进程内跑一次 Agent 对话（不经过 FastAPI）。

用途：夜间脚本（如 ``scripts/daily_action_plan.py --ai-review``）要逐只票问一次
Agent，原来走 HTTP 打本机 ``POST /api/v1/agent/chat``，结果那批请求全落在 web
服务进程里，和页面请求抢线程池与 CPU——2026-12-01 实测 19:30 一轮打了 319 次，
页面直接被拖到 30 秒超时。

这里把端点里那套「构造 executor + 组 context + 调 chat」抽成普通函数，脚本在自己
进程里跑，web 只服务页面。

契约与端点保持一致：``skills`` 同时作为 context.skills 与 selected_skill_ids，
``report_language`` 取配置默认值。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def run_local_chat(
    message: str,
    *,
    skills: Optional[List[str]] = None,
    session_id: Optional[str] = None,
    config: Any = None,
) -> Dict[str, Any]:
    """跑一轮 Agent 对话，返回 ``{ok, content, session_id, error}``。"""
    from src.agent.factory import build_agent_chat_executor
    from src.config import get_config

    cfg = config or get_config()
    skill_ids = [str(item) for item in (skills or []) if str(item).strip()]

    context: Dict[str, Any] = {"report_language": getattr(cfg, "report_language", None)}
    if skill_ids:
        context["skills"] = skill_ids

    executor = build_agent_chat_executor(cfg, skills=skill_ids or None)
    result = executor.chat(
        message=message,
        session_id=session_id or str(uuid.uuid4()),
        context=context,
        selected_skill_ids=skill_ids or None,
    )
    return {
        "ok": bool(getattr(result, "success", False)),
        "content": str(getattr(result, "content", "") or "").strip(),
        "session_id": session_id,
        "error": getattr(result, "error", None),
    }
