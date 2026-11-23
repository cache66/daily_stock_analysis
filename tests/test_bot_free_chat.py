# -*- coding: utf-8 -*-
"""自由聊天兜底（BOT_FREE_CHAT）的离线测试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bot.commands.base import BotCommand
from bot.dispatcher import CommandDispatcher
from bot.models import BotMessage, BotResponse, ChatType
from src.services import bot_chat_service


class _StubChatCommand(BotCommand):
    """把收到的文本原样回显，便于断言路由是否命中。"""

    def __init__(self) -> None:
        self.calls = []

    @property
    def name(self) -> str:
        return "chat"

    @property
    def aliases(self):
        return []

    @property
    def description(self) -> str:
        return "stub"

    @property
    def usage(self) -> str:
        return "/chat <text>"

    def execute(self, message: BotMessage, args):
        self.calls.append(list(args))
        return BotResponse.text_response("echo:" + " ".join(args))


def _message(content: str, *, chat_type=ChatType.PRIVATE, mentioned=False) -> BotMessage:
    return BotMessage(
        platform="feishu",
        message_id="m1",
        user_id="u1",
        user_name="tester",
        chat_id="c1",
        chat_type=chat_type,
        content=content,
        mentioned=mentioned,
    )


def _dispatcher(monkeypatch, *, free_chat: bool) -> tuple[CommandDispatcher, _StubChatCommand]:
    monkeypatch.setattr(
        "src.config.get_config",
        lambda: SimpleNamespace(bot_free_chat=free_chat, agent_mode=False),
    )
    dispatcher = CommandDispatcher()
    stub = _StubChatCommand()
    dispatcher.register(stub)
    return dispatcher, stub


def test_private_chat_text_is_routed_to_chat_when_enabled(monkeypatch) -> None:
    dispatcher, stub = _dispatcher(monkeypatch, free_chat=True)
    response = dispatcher.dispatch(_message("你好，今天怎么样"))
    assert response.text.startswith("echo:")
    assert stub.calls == [["你好，今天怎么样"]]


def test_disabled_keeps_silent_behavior(monkeypatch) -> None:
    dispatcher, stub = _dispatcher(monkeypatch, free_chat=False)
    response = dispatcher.dispatch(_message("你好"))
    assert response.text == ""
    assert stub.calls == []


def test_group_chat_requires_mention(monkeypatch) -> None:
    dispatcher, stub = _dispatcher(monkeypatch, free_chat=True)
    silent = dispatcher.dispatch(_message("随便聊聊", chat_type=ChatType.GROUP))
    assert silent.text == ""
    mentioned = dispatcher.dispatch(
        _message("随便聊聊", chat_type=ChatType.GROUP, mentioned=True)
    )
    assert mentioned.text.startswith("echo:")
    assert len(stub.calls) == 1


def test_command_still_wins_over_free_chat(monkeypatch) -> None:
    dispatcher, stub = _dispatcher(monkeypatch, free_chat=True)
    response = dispatcher.dispatch(_message("/chat 正常命令"))
    assert response.text.startswith("echo:")
    assert stub.calls == [["正常命令"]]


def test_overlong_text_is_ignored(monkeypatch) -> None:
    dispatcher, stub = _dispatcher(monkeypatch, free_chat=True)
    assert dispatcher.dispatch(_message("啊" * 501)).text == ""
    assert stub.calls == []


def test_lightweight_reply_returns_empty_without_model(monkeypatch) -> None:
    monkeypatch.setattr(bot_chat_service, "_resolve_model", lambda config: None)
    assert bot_chat_service.lightweight_reply(SimpleNamespace(), "你好") == ""


def test_lightweight_reply_swallows_llm_errors(monkeypatch) -> None:
    monkeypatch.setattr(bot_chat_service, "_resolve_model", lambda config: "fake/model")

    def _boom(*args, **kwargs):
        raise RuntimeError("boom")

    import litellm

    monkeypatch.setattr(litellm, "completion", _boom)
    assert bot_chat_service.lightweight_reply(SimpleNamespace(), "你好") == ""


def test_lightweight_reply_trims_input(monkeypatch) -> None:
    captured = {}

    monkeypatch.setattr(bot_chat_service, "_resolve_model", lambda config: "fake/model")

    def _fake_completion(**kwargs):
        captured["messages"] = kwargs["messages"]
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=" ok "))]
        )

    import litellm

    monkeypatch.setattr(litellm, "completion", _fake_completion)
    assert bot_chat_service.lightweight_reply(SimpleNamespace(), "x" * 2000) == "ok"
    user_message = captured["messages"][1]["content"]
    assert len(user_message) == bot_chat_service.MAX_INPUT_CHARS
