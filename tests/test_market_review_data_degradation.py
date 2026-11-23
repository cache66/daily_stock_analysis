# -*- coding: utf-8 -*-
"""Regression tests for daily-review data degradation handling.

The daily market review relies on a few single-source Eastmoney endpoints
(concept rankings, limit-up pools). These tests lock in two guarantees:

1. transient failures are retried a bounded number of times with a timeout;
2. when a data block still cannot be fetched, the report says so instead of
   silently omitting it.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from data_provider import akshare_fetcher
from src.market_analyzer import MarketAnalyzer, MarketOverview


def _make_analyzer(report_language: str = "zh") -> MarketAnalyzer:
    analyzer = object.__new__(MarketAnalyzer)
    analyzer.region = "cn"
    analyzer.config = SimpleNamespace(report_language=report_language)
    return analyzer


def test_concept_rankings_empty_result_records_warning() -> None:
    analyzer = _make_analyzer()
    analyzer.data_manager = SimpleNamespace(get_concept_rankings=lambda n=5: ([], []))
    overview = MarketOverview(date="2026-11-18")

    analyzer._get_concept_rankings(overview)

    assert overview.data_warnings
    assert "概念板块" in overview.data_warnings[0]
    assert "数据完整性提示" in analyzer._build_data_warnings_block(overview)


def test_concept_rankings_exception_records_warning() -> None:
    analyzer = _make_analyzer()

    def boom(n: int = 5):
        raise RuntimeError("eastmoney timeout")

    analyzer.data_manager = SimpleNamespace(get_concept_rankings=boom)
    overview = MarketOverview(date="2026-11-18")

    analyzer._get_concept_rankings(overview)

    assert any("eastmoney timeout" in warning for warning in overview.data_warnings)


def test_data_warnings_block_is_empty_without_warnings() -> None:
    analyzer = _make_analyzer()
    assert analyzer._build_data_warnings_block(MarketOverview(date="2026-11-18")) == ""


def test_data_warnings_block_uses_english_when_review_is_english() -> None:
    analyzer = _make_analyzer(report_language="en")
    overview = MarketOverview(date="2026-11-18")
    overview.data_warnings.append("Concept-theme rankings unavailable.")

    block = analyzer._build_data_warnings_block(overview)

    assert "Data Integrity Notes" in block
    assert "Concept-theme rankings unavailable." in block


def test_akshare_retry_helper_retries_then_succeeds() -> None:
    calls: list[str] = []

    def flaky(*args, **kwargs):
        calls.append(kwargs.get("call_name", ""))
        if len(calls) == 1:
            raise TimeoutError("boom")
        return "ok"

    with patch.object(akshare_fetcher, "_akshare_call_with_timeout", flaky), patch.object(
        akshare_fetcher.time, "sleep", return_value=None
    ):
        result = akshare_fetcher.akshare_call_with_timeout_retry(
            lambda: None,
            timeout=1.0,
            call_name="unit-test",
            attempts=2,
        )

    assert result == "ok"
    assert len(calls) == 2


def test_akshare_retry_helper_raises_after_attempts() -> None:
    calls: list[int] = []

    def always_fail(*args, **kwargs):
        calls.append(1)
        raise TimeoutError("boom")

    with patch.object(akshare_fetcher, "_akshare_call_with_timeout", always_fail), patch.object(
        akshare_fetcher.time, "sleep", return_value=None
    ):
        with pytest.raises(TimeoutError):
            akshare_fetcher.akshare_call_with_timeout_retry(
                lambda: None,
                timeout=1.0,
                call_name="unit-test",
                attempts=3,
            )

    assert len(calls) == 3
