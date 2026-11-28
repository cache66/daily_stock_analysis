# -*- coding: utf-8 -*-
"""政策/产业快讯推送的离线测试（不联网、不发飞书、不写仓库文件）。"""

from __future__ import annotations

from datetime import datetime

from src.services import news_flash_service as nf


def _item(title: str, summary: str = "", *, published: str = "2026-11-27 11:30:00", source: str = "eastmoney"):
    return {
        "title": title,
        "summary": summary,
        "published_at": published,
        "published_date": published[:10],
        "source": source,
        "source_label": "东财快讯" if source == "eastmoney" else "同花顺直播",
        "url": "",
    }


def _evaluation(**overrides):
    base = {
        "important": True,
        "category": "政策",
        "strength": 4,
        "horizon": "中期",
        "thesis": "部委级支持政策",
        "sectors": ["机器人"],
        "stocks": [],
        "risk": "落地节奏不确定",
    }
    base.update(overrides)
    return base


def test_news_id_stable_across_punctuation() -> None:
    left = nf.news_id({"title": "国家发改委：支持机器人产业！", "published_date": "2026-11-27"})
    right = nf.news_id({"title": "国家发改委 支持机器人产业", "published_date": "2026-11-27"})
    assert left == right
    assert left and len(left) == 16


def test_news_id_differs_by_day() -> None:
    first = nf.news_id({"title": "央行开展7天期逆回购操作", "published_date": "2026-11-26"})
    second = nf.news_id({"title": "央行开展7天期逆回购操作", "published_date": "2026-11-27"})
    assert first != second


def test_build_candidates_skips_noise_and_seen() -> None:
    policy = _item("国务院印发机器人产业发展规划")
    noise = _item("某公司回购股份用于股权激励")
    other = _item("球队夺冠庆典")
    seen_id = nf.news_id(policy)
    state = nf.default_state()
    state["seen"][seen_id] = "2026-11-27T10:00:00"

    candidates, skipped = nf.build_candidates([policy, noise, other], state)

    assert candidates == []
    assert set(skipped) == {nf.news_id(noise), nf.news_id(other)}


def test_build_candidates_keeps_policy_and_caps_items() -> None:
    items = [_item(f"国务院印发第{i}批试点通知") for i in range(5)]
    candidates, skipped = nf.build_candidates(items, nf.default_state(), max_items=3)
    assert len(candidates) == 3
    assert skipped == []
    assert all(item["category"] == "policy" for item in candidates)


def test_parse_evaluations_handles_code_fence_and_clamps_strength() -> None:
    text = """```json
    [
      {"id":"a","important":true,"strength":9,"category":"政策",
       "sectors":["机器人","减速器","伺服","电池"],
       "stocks":[{"code":"600519","name":"贵州茅台","reason":"示例"},{"code":"abc","name":"坏代码"}]}
    ]
    ```"""
    evaluations = nf.parse_evaluations(text)
    evaluation = evaluations["a"]
    assert evaluation["strength"] == 5
    assert evaluation["sectors"] == ["机器人", "减速器", "伺服"]
    assert evaluation["stocks"][0]["code"] == "600519"
    assert evaluation["stocks"][1]["code"] == ""
    assert evaluation["stocks"][1]["name"] == "坏代码"


def test_parse_evaluations_returns_empty_on_garbage() -> None:
    assert nf.parse_evaluations("抱歉，我无法回答") == {}
    assert nf.parse_evaluations(None) == {}


def test_normalize_evaluation_requires_strength() -> None:
    assert nf.normalize_evaluation({"important": True}) is None
    assert nf.normalize_evaluation({"important": True, "strength": "0"}) is None


def test_select_pushes_threshold_and_order() -> None:
    items = {
        "a": {"id": "a", "published_at": "2026-11-27 10:00:00"},
        "b": {"id": "b", "published_at": "2026-11-27 10:05:00"},
        "c": {"id": "c", "published_at": "2026-11-27 10:10:00"},
    }
    evaluations = {
        "a": _evaluation(strength=3),
        "b": _evaluation(strength=5),
        "c": _evaluation(important=False),
    }
    rows = nf.select_pushes(evaluations, items, min_strength=3)
    assert [row[0]["id"] for row in rows] == ["b", "a"]


def test_format_message_contains_strength_sectors_and_risk(monkeypatch) -> None:
    item = _item("工信部发布人形机器人创新发展指导意见", "支持关键零部件攻关")
    evaluation = _evaluation(stocks=[{"code": "600519", "name": "贵州茅台", "reason": "示例"}])
    monkeypatch.setattr(nf, "_verified_stocks", lambda stocks: stocks)

    message = nf.format_message(item, evaluation)

    assert "力度 ★★★★☆ 4/5" in message
    assert "利好方向：机器人" in message
    assert "相关个股：贵州茅台(600519)" in message
    assert "风险：落地节奏不确定" in message
    assert "不构成投资建议" in message


def test_verified_stocks_drops_unknown_codes(monkeypatch) -> None:
    monkeypatch.setattr(
        "src.services.stock_name_index.name_of",
        lambda code: "" if code == "999999" else "贵州茅台",
    )
    verified = nf._verified_stocks(
        [
            {"code": "600519", "name": "错误名字", "reason": "示例"},
            {"code": "999999", "name": "编造", "reason": "示例"},
            {"code": "", "name": "只有名字", "reason": "示例"},
        ]
    )
    assert [row["name"] for row in verified] == ["贵州茅台", "只有名字"]


def _run(config, state, items, evaluations, now, send=None):
    monkeypatch_calls = []

    def evaluate(candidates):
        if isinstance(evaluations, Exception):
            raise evaluations
        return evaluations

    def fake_send(message):
        monkeypatch_calls.append(message)
        return True if send is None else send(message)

    summary = nf.run_once(
        config=config,
        state=state,
        fetch_items=lambda cfg: items,
        evaluate=evaluate,
        send=fake_send,
        now=now,
    )
    return summary, monkeypatch_calls


def test_run_once_pushes_and_dedups(monkeypatch) -> None:
    records: list = []
    monkeypatch.setattr(nf, "append_daily", lambda date_str, rows: records.extend(rows))
    item = _item("国务院印发机器人产业发展规划")
    item_id = nf.news_id(item)
    config = nf.FlashConfig(min_strength=3)
    state = nf.default_state()
    now = datetime(2026, 11, 27, 11, 35)

    summary, messages = _run(config, state, [item], {item_id: _evaluation()}, now)

    assert summary["pushed"] == 1
    assert len(messages) == 1
    assert item_id in state["seen"]
    assert len(state["pushes"]) == 1
    assert records and records[0]["id"] == item_id

    second, second_messages = _run(config, state, [item], {item_id: _evaluation()}, now)
    assert second["candidates"] == 0
    assert second_messages == []


def test_run_once_respects_hour_limit(monkeypatch) -> None:
    monkeypatch.setattr(nf, "append_daily", lambda date_str, rows: None)
    item = _item("国务院印发机器人产业发展规划")
    item_id = nf.news_id(item)
    now = datetime(2026, 11, 27, 11, 35)
    config = nf.FlashConfig(min_strength=3, max_pushes_per_hour=1)
    state = nf.default_state()
    state["pushes"] = [now.isoformat(timespec="seconds")]

    summary, messages = _run(config, state, [item], {item_id: _evaluation()}, now)

    assert summary["rate_limited"] == 1
    assert summary["pushed"] == 0
    assert messages == []


def test_run_once_retries_llm_failure_then_marks_seen(monkeypatch) -> None:
    monkeypatch.setattr(nf, "append_daily", lambda date_str, rows: None)
    item = _item("国务院印发机器人产业发展规划")
    item_id = nf.news_id(item)
    config = nf.FlashConfig(min_strength=3)
    state = nf.default_state()
    now = datetime(2026, 11, 27, 11, 35)

    for _ in range(3):
        _run(config, state, [item], RuntimeError("llm down"), now)

    assert item_id in state["seen"]
    assert item_id not in state["attempts"]


def test_run_once_marks_noise_seen_without_llm(monkeypatch) -> None:
    monkeypatch.setattr(nf, "append_daily", lambda date_str, rows: None)
    noise = _item("某公司回购股份用于股权激励")
    config = nf.FlashConfig(min_strength=3)
    state = nf.default_state()
    now = datetime(2026, 11, 27, 11, 35)

    summary, messages = _run(config, state, [noise], {}, now)

    assert summary["candidates"] == 0
    assert nf.news_id(noise) in state["seen"]
    assert messages == []


def test_run_once_bootstrap_skips_stale_news(monkeypatch) -> None:
    """首次启动只评估最近的条目，昨天的旧闻不推（用户 2026-11-27 场景：中午/晚上实时看）。"""
    monkeypatch.setattr(nf, "append_daily", lambda date_str, rows: None)
    old = _item("国务院印发机器人产业发展规划", published="2026-11-27 09:00:00")
    fresh = _item("国常会再提资本市场稳定", published="2026-11-27 17:30:00")
    config = nf.FlashConfig(min_strength=3, fresh_minutes=90)
    state = nf.default_state()
    now = datetime(2026, 11, 27, 18, 0)

    summary, messages = _run(config, state, [old, fresh], {nf.news_id(fresh): _evaluation()}, now)

    assert summary["bootstrapped_skipped"] == 1
    assert nf.news_id(old) in state["seen"]
    assert nf.news_id(fresh) in state["seen"]
    assert summary["evaluated"] == 1
    assert len(messages) == 1


def test_active_window() -> None:
    config = nf.FlashConfig(active_hours="08:00-23:30")
    assert nf.in_active_window(datetime(2026, 11, 27, 12, 0), config)
    assert not nf.in_active_window(datetime(2026, 11, 27, 3, 0), config)
    overnight = nf.FlashConfig(active_hours="20:00-02:00")
    assert nf.in_active_window(datetime(2026, 11, 27, 1, 0), overnight)
    assert not nf.in_active_window(datetime(2026, 11, 27, 12, 0), overnight)


def test_flash_config_from_env(monkeypatch) -> None:
    monkeypatch.setenv("NEWS_FLASH_INTERVAL_SECONDS", "120")
    monkeypatch.setenv("NEWS_FLASH_MIN_STRENGTH", "4")
    monkeypatch.setenv("NEWS_FLASH_SOURCES", "eastmoney,sina")
    monkeypatch.setenv("NEWS_FLASH_DRY_RUN", "true")
    monkeypatch.setenv("NEWS_FLASH_ENABLED", "false")
    config = nf.FlashConfig.from_env()
    assert config.interval_seconds == 120
    assert config.min_strength == 4
    assert config.sources == ("eastmoney", "sina")
    assert config.dry_run is True
    assert config.enabled is False
