# -*- coding: utf-8 -*-
"""机器人「自由聊天」的轻量回答器（不依赖 Agent 模式）。

为什么单独做一个：`/chat` 原本只在 `AGENT_MODE=true` 时可用，而 Agent 模式会让
**每日分析**也走 agent 管线（更慢更贵）。这里用同一套 LLM 配置做单轮问答，
只给机器人用，不影响主流程。

失败一律返回空串，由调用方决定提示文案，绝不把异常堆栈丢给用户。
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "你是用户的股票分析助手，运行在用户自己的机器上。要求：\n"
    "1) 回答简短直接，先给结论再给理由，避免套话；\n"
    "2) 不给具体买卖点位、不承诺收益，必要时提示风险；\n"
    "3) 不确定的数据不要编造，直说需要查数据；\n"
    "4) 可以用中文回答，个股用「代码 名称」格式。"
)

MAX_INPUT_CHARS = 800
MAX_OUTPUT_TOKENS = 700


def lightweight_reply(config: Any, text: str, *, max_tokens: int = MAX_OUTPUT_TOKENS) -> str:
    """单轮 LLM 回答；失败返回空串。"""
    question = (text or "").strip()
    if not question:
        return ""
    if len(question) > MAX_INPUT_CHARS:
        question = question[:MAX_INPUT_CHARS]

    model = _resolve_model(config)
    if not model:
        logger.warning("[BotChat] 未解析到可用模型，跳过自由聊天")
        return ""

    try:
        import litellm

        response = litellm.completion(
            model=model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": question},
            ],
            temperature=0.3,
            max_tokens=max_tokens,
        )
        content = response.choices[0].message.content or ""
        return str(content).strip()
    except Exception as exc:  # noqa: BLE001 - 聊天失败不应影响命令链路
        logger.warning("[BotChat] 轻量对话失败：%s", str(exc)[:160])
        return ""


def _resolve_model(config: Any) -> Optional[str]:
    try:
        from src.config import get_effective_agent_primary_model

        model = get_effective_agent_primary_model(config)
    except Exception:  # noqa: BLE001
        model = None
    if not model:
        model = getattr(config, "litellm_model", "") or ""
    return str(model).strip() or None
