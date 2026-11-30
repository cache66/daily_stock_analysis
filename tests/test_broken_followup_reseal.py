# -*- coding: utf-8 -*-
"""炸板→再涨停：只描述事实，查不到不能影响主判定。"""

from __future__ import annotations

from typing import Any, List

import pytest

from src.services import broken_followup_service as bfs


class _FakeResult:
    def __init__(self, rows: List[Any]) -> None:
        self._rows = rows

    def fetchall(self) -> List[Any]:
        return self._rows


class _FakeSession:
    def __init__(self, rows: List[Any]) -> None:
        self._rows = rows

    def __enter__(self) -> "_FakeSession":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def execute(self, *args: Any, **kwargs: Any) -> _FakeResult:
        return _FakeResult(self._rows)


class _FakeManager:
    def __init__(self, rows: List[Any]) -> None:
        self._rows = rows

    def session_scope(self) -> _FakeSession:
        return _FakeSession(self._rows)


def test_reseal_returns_sorted_dates(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [("600000", "2026-11-28"), ("600000", "2026-11-25"), ("000001", "2026-11-27")]
    monkeypatch.setattr(
        "src.storage.DatabaseManager.get_instance", lambda: _FakeManager(rows), raising=True
    )

    result = bfs._reseal_after_break(["600000", "000001"], ["2026-11-25", "2026-11-27"], "2026-11-28")

    assert result["600000"] == ["2026-11-25", "2026-11-28"]
    assert result["000001"] == ["2026-11-27"]


def test_reseal_degrades_to_empty_on_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> Any:
        raise RuntimeError("db down")

    monkeypatch.setattr("src.storage.DatabaseManager.get_instance", boom, raising=True)

    # 再涨停只是附加事实：查不到不能抛给上层，也不能让炸板跟踪整体失败
    assert bfs._reseal_after_break(["600000"], ["2026-11-27"], "2026-11-28") == {}


def test_reseal_skips_query_without_codes_or_dates() -> None:
    assert bfs._reseal_after_break([], ["2026-11-27"], "2026-11-28") == {}
    assert bfs._reseal_after_break(["600000"], [], "2026-11-28") == {}
