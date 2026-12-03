# -*- coding: utf-8 -*-
"""热榜取数健壮性：push2 报价被掐不能把整组榜单丢掉。

背景（2026-12-01）：盘中 ``push2.eastmoney.com`` 返回
``ConnectionError: ('Connection aborted.', RemoteDisconnected(...))``，
akshare 的 ``stock_hot_rank_em`` 两步取数（榜单 + 报价）任一步失败就整体抛错，
于是「人气榜 0 只」。改造后：榜单接口失败才算失败，报价失败只降级到本地数据。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List

import pytest

from src.services import hot_board_service as hot


class _Resp:
    def __init__(self, payload: Any, status: int = 200) -> None:
        self._payload = payload
        self.status_code = status

    def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _remote_closed() -> Exception:
    return ConnectionError(
        "('Connection aborted.', RemoteDisconnected('Remote end closed connection without response'))"
    )


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    """退避重试不在单测里真睡。"""
    monkeypatch.setattr(hot.time, "sleep", lambda _seconds: None)


def test_request_with_retry_recovers_from_remote_disconnect(monkeypatch):
    calls: List[int] = []

    def fake_request(method, url, **kwargs):
        calls.append(1)
        if len(calls) < 3:
            raise _remote_closed()
        return _Resp({"ok": True})

    monkeypatch.setattr(hot, "_http_request", fake_request)
    response = hot._request_with_retry("POST", "https://example/rank", call_name="人气榜")

    assert response.json() == {"ok": True}
    assert len(calls) == 3


def test_request_with_retry_gives_up_with_readable_reason(monkeypatch):
    calls: List[int] = []

    def always_fail(method, url, **kwargs):
        calls.append(1)
        raise _remote_closed()

    monkeypatch.setattr(hot, "_http_request", always_fail)

    with pytest.raises(hot.HotBoardFetchError) as excinfo:
        hot._request_with_retry("POST", "https://example/rank", call_name="人气榜")

    message = str(excinfo.value)
    assert "连试 3 次仍失败" in message
    assert "东财主动断开连接" in message
    assert len(calls) == hot.FETCH_ATTEMPTS


def test_describe_fetch_error_covers_timeout_and_tls():
    assert "超时" in hot.describe_fetch_error(TimeoutError("read timed out"))
    assert "TLS/代理异常" in hot.describe_fetch_error(RuntimeError("SSLError: bad handshake"))


def test_load_hot_rank_degrades_to_local_when_quote_fails(monkeypatch):
    rank_payload = {
        "status": 0,
        "data": [{"sc": "SZ002242", "rk": 1}, {"sc": "SH600519", "rk": 2}],
    }

    def fake_request(method, url, **kwargs):
        if method == "POST":
            return _Resp(rank_payload)
        raise _remote_closed()

    monkeypatch.setattr(hot, "_http_request", fake_request)
    monkeypatch.setattr(hot, "_local_names", lambda: {"002242": "九阳股份", "600519": "贵州茅台"})
    monkeypatch.setattr(hot, "_local_changes", lambda date, codes: {"002242": 5.5, "600519": -1.2})

    warnings: List[str] = []
    rows = hot.load_hot_rank(quote_date="2026-12-01", warnings=warnings)

    assert [row["code"] for row in rows] == ["002242", "600519"]
    assert [row["name"] for row in rows] == ["九阳股份", "贵州茅台"]
    assert [row["change_pct"] for row in rows] == [5.5, -1.2]
    assert rows[0]["rank"] == 1
    assert any("人气榜" in item and "报价接口没取到" in item for item in warnings)


def test_load_hot_rank_prefers_push2_quotes(monkeypatch):
    rank_payload = {"status": 0, "data": [{"sc": "SZ002242", "rk": 1}]}
    quote_payload = {"data": {"diff": [{"f12": "002242", "f14": "九阳股份", "f2": 12.3, "f3": 4.4}]}}

    def fake_request(method, url, **kwargs):
        return _Resp(rank_payload if method == "POST" else quote_payload)

    monkeypatch.setattr(hot, "_http_request", fake_request)
    monkeypatch.setattr(hot, "_local_names", lambda: {})
    monkeypatch.setattr(hot, "_local_changes", lambda date, codes: {})

    warnings: List[str] = []
    rows = hot.load_hot_rank(quote_date="2026-12-01", warnings=warnings)

    assert rows == [{"code": "002242", "name": "九阳股份", "rank": 1, "price": 12.3, "change_pct": 4.4}]
    assert warnings == []


def test_build_hot_board_keeps_rows_with_warning_when_quote_fails(monkeypatch):
    rank_payload = {"status": 0, "data": [{"sc": "SZ002242", "rk": 1}]}
    up_payload = {"status": 0, "data": [{"sc": "SZ002968", "rk": 3, "hrc": 99}]}

    def fake_request(method, url, **kwargs):
        if method == "POST":
            return _Resp(up_payload if url.endswith(hot.EM_UP_ENDPOINT) else rank_payload)
        raise _remote_closed()

    monkeypatch.setattr(hot, "_http_request", fake_request)
    monkeypatch.setattr(hot, "_local_names", lambda: {"002242": "九阳股份", "002968": "新大正"})
    monkeypatch.setattr(hot, "_local_changes", lambda date, codes: {})
    monkeypatch.setattr(hot, "load_hot_keywords", lambda code, top=2: [])

    payload = hot.build_hot_board("2026-12-01", top=5, fetch_keywords=False, fetch_business=False)

    assert payload["status"] == "ok"
    assert payload["failures"] == []
    assert [row["name"] for row in payload["rows"]] == ["九阳股份"]
    assert [row["name"] for row in payload["up_rows"]] == ["新大正"]
    assert any("报价接口没取到" in item for item in payload["warnings"])


def test_build_hot_board_reports_failure_when_rank_endpoint_dies(monkeypatch):
    def fake_request(method, url, **kwargs):
        raise _remote_closed()

    monkeypatch.setattr(hot, "_http_request", fake_request)

    payload = hot.build_hot_board("2026-12-01", top=5, fetch_keywords=False, fetch_business=False)

    assert payload["status"] == "limited"
    assert len(payload["failures"]) == 2
    assert all("东财主动断开连接" in item for item in payload["failures"])
    assert payload["warnings"] == []
    assert hot.is_empty_payload(payload) is True


def test_failed_attempt_is_recorded_then_cleared(monkeypatch, tmp_path):
    monkeypatch.setattr(hot, "CACHE_DIR", tmp_path)
    good = {"schema": hot.SCHEMA, "generated_at": "2026-12-01T10:00:00", "rows": [{"code": "002242"}]}
    hot.save_hot_board("2026-12-01", good)

    failed = {"schema": hot.SCHEMA, "generated_at": "2026-12-01T11:00:00", "rows": [], "failures": ["人气榜: x"]}
    hot.save_hot_board("2026-12-01", failed)

    assert hot.failed_cache_path("2026-12-01").is_file()
    assert hot.last_failed_attempt("2026-12-01") == datetime(2026, 12, 1, 11, 0, 0)
    # 好快照没被覆盖
    assert hot.load_hot_board("2026-12-01")["generated_at"] == "2026-12-01T10:00:00"

    good_again = {"schema": hot.SCHEMA, "generated_at": "2026-12-01T11:10:00", "rows": [{"code": "600519"}]}
    hot.save_hot_board("2026-12-01", good_again)

    assert not hot.failed_cache_path("2026-12-01").is_file()
    assert hot.last_failed_attempt("2026-12-01") is None


def test_last_failed_attempt_ignores_broken_file(monkeypatch, tmp_path):
    monkeypatch.setattr(hot, "CACHE_DIR", tmp_path)
    hot.failed_cache_path("2026-12-01").write_text("{not json", encoding="utf-8")
    assert hot.last_failed_attempt("2026-12-01") is None


def test_retry_gate_allows_retry_after_failure_window(tmp_path, monkeypatch):
    """脚本侧闸门：快照还新，但上一轮整体抓空且已过 10 分钟 → 补抓。"""
    import scripts.build_hot_board as script

    monkeypatch.setattr(hot, "CACHE_DIR", tmp_path)
    good = {"schema": hot.SCHEMA, "generated_at": (datetime.now() - timedelta(minutes=20)).isoformat(timespec="seconds"), "rows": [{"code": "002242"}]}
    hot.save_hot_board("2026-12-01", good)
    failed = {
        "schema": hot.SCHEMA,
        "generated_at": (datetime.now() - timedelta(minutes=12)).isoformat(timespec="seconds"),
        "rows": [],
        "failures": ["人气榜: 东财主动断开连接"],
    }
    hot.save_hot_board("2026-12-01", failed)

    built: List[str] = []

    def fake_build(as_of, **kwargs):
        built.append(as_of)
        return {"schema": hot.SCHEMA, "status": "ok", "rows": [{"code": "002242", "name": "九阳股份"}], "up_rows": []}

    monkeypatch.setattr(script, "build_hot_board", fake_build)
    monkeypatch.setattr(script, "save_hot_board", lambda as_of, payload: tmp_path / "x.json")

    code = script.main(["--as-of", "2026-12-01", "--if-older-than", "50", "--no-ai", "--no-keywords"])

    assert code == 0
    assert built == ["2026-12-01"]


def test_retry_gate_still_skips_when_no_failure(tmp_path, monkeypatch):
    import scripts.build_hot_board as script

    monkeypatch.setattr(hot, "CACHE_DIR", tmp_path)
    good = {"schema": hot.SCHEMA, "generated_at": (datetime.now() - timedelta(minutes=20)).isoformat(timespec="seconds"), "rows": [{"code": "002242"}]}
    hot.save_hot_board("2026-12-01", good)

    built: List[str] = []
    monkeypatch.setattr(script, "build_hot_board", lambda as_of, **kwargs: built.append(as_of))

    code = script.main(["--as-of", "2026-12-01", "--if-older-than", "50", "--no-ai", "--no-keywords"])

    assert code == 0
    assert built == []


@pytest.mark.parametrize("fetch_business", [True, False])
def test_business_refresh_honors_ttl_entrypoint_and_offline_mode(monkeypatch, fetch_business):
    from src.services import stock_business_service as business
    row = {"code": "000823", "name": "样本电子", "rank": 1, "rank_jump": 100}
    monkeypatch.setattr(hot, "load_hot_rank", lambda **kwargs: [row])
    monkeypatch.setattr(hot, "load_hot_up", lambda **kwargs: [row])
    monkeypatch.setattr(hot, "resolve_quote_date", lambda day: day)
    monkeypatch.setattr(business, "cached_business", lambda code: {"main_business": "旧缓存"})
    calls = []
    monkeypatch.setattr(business, "load_business", lambda code: calls.append(code) or {"main_business": "过期检查后资料"})
    value = hot.build_hot_board("2026-12-02", fetch_keywords=False, fetch_business=fetch_business)
    assert calls == (["000823"] if fetch_business else [])
    assert value["rows"][0]["business"]["main_business"] == ("过期检查后资料" if fetch_business else "旧缓存")
    assert value["rows"][0]["business"] is value["up_rows"][0]["business"]
