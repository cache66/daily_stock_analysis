# -*- coding: utf-8 -*-
"""飞书最近会话记录测试（供新闻快讯主动推送）。"""

from __future__ import annotations

from src.services import feishu_contact_store as store


def test_record_and_load_contact(tmp_path) -> None:
    path = tmp_path / "contact.json"
    store.record_contact(chat_id="oc_demo", user_id="ou_demo", chat_type="private", path=path)

    contact = store.load_contact(path)

    assert contact["chat_id"] == "oc_demo"
    assert contact["user_id"] == "ou_demo"
    assert contact["chat_type"] == "private"
    assert contact["updated_at"]


def test_empty_chat_id_does_not_overwrite(tmp_path) -> None:
    path = tmp_path / "contact.json"
    store.record_contact(chat_id="oc_demo", path=path)
    store.record_contact(chat_id="", path=path)
    assert store.load_contact(path)["chat_id"] == "oc_demo"


def test_load_missing_or_broken_file(tmp_path) -> None:
    path = tmp_path / "missing.json"
    assert store.load_contact(path) == {}
    path.write_text("{not-json", encoding="utf-8")
    assert store.load_contact(path) == {}


def test_bot_remembers_last_contact(monkeypatch) -> None:
    from bot.models import BotMessage, ChatType
    from bot.platforms.feishu_stream import FeishuStreamHandler

    captured = {}
    monkeypatch.setattr(
        "src.services.feishu_contact_store.record_contact",
        lambda **kwargs: captured.update(kwargs),
    )
    message = BotMessage(
        platform="feishu",
        message_id="om_demo",
        user_id="ou_demo",
        user_name="demo",
        chat_id="oc_demo",
        chat_type=ChatType.PRIVATE,
        content="hi",
    )

    FeishuStreamHandler._remember_contact(message)

    assert captured["chat_id"] == "oc_demo"
    assert captured["user_id"] == "ou_demo"
    assert captured["chat_type"] == "private"
