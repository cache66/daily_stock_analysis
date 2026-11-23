# -*- coding: utf-8 -*-
"""事件身份 v2 的纯函数测试。"""

from __future__ import annotations

import pytest

from src.services.event_identity import (
    VERDICT_DIFFERENT,
    VERDICT_SAME,
    VERDICT_UNDECIDED,
    build_event_identity,
    compare_events,
    normalize_code,
    normalize_date,
    text_similarity,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2026-02-28", "2026-02-28"),
        ("20260228", "2026-02-28"),
        ("2026/02/28", "2026-02-28"),
        ("2026.02.28", "2026-02-28"),
        (" 2026-2-8 ", "2026-02-08"),
        (None, None),
        ("", None),
        ("abc", None),
    ],
)
def test_normalize_date(raw, expected) -> None:
    assert normalize_date(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("600000", "600000"),
        ("SH600000", "600000"),
        ("sz000001", "000001"),
        ("600000.SH", "600000"),
        ("00700.HK", "00700"),
        ("AAPL", "AAPL"),
        (None, ""),
    ],
)
def test_normalize_code(raw, expected) -> None:
    assert normalize_code(raw) == expected


def test_event_key_is_stable_and_ignores_text_revision() -> None:
    first = build_event_identity(
        market="CN",
        code="sh600000",
        kind="Forecast",
        report_date="20251231",
        announcement_date="2026-01-30",
        text="预计净利润同比增长 50%",
    )
    revised = build_event_identity(
        market="cn",
        code="600000.SH",
        kind="forecast",
        report_date="2025-12-31",
        announcement_date="2026-01-30",
        text="预计净利润同比增长 55%（修正）",
    )
    assert first.key == revised.key
    assert first.digest != revised.digest
    assert first.confidence == "high"


def test_event_key_marks_unknown_fields() -> None:
    identity = build_event_identity(market="cn", code="600000", kind="forecast")
    assert identity.key == "ev2:cn:600000:unknown_report:forecast:unknown_announce"
    assert identity.confidence == "low"
    medium = build_event_identity(
        market="cn", code="600000", kind="forecast", report_date="2025-12-31"
    )
    assert medium.confidence == "medium"


def test_compare_different_code_or_kind() -> None:
    left = build_event_identity(market="cn", code="600000", kind="forecast")
    other_code = build_event_identity(market="cn", code="600001", kind="forecast")
    other_kind = build_event_identity(market="cn", code="600000", kind="quick_report")
    assert compare_events(left, other_code).verdict == VERDICT_DIFFERENT
    assert compare_events(left, other_code).reason == "different_code"
    assert compare_events(left, other_kind).verdict == VERDICT_DIFFERENT
    assert compare_events(left, other_kind).reason == "different_kind"


def test_compare_different_report_period() -> None:
    left = build_event_identity(
        market="cn", code="600000", kind="forecast", report_date="2025-09-30"
    )
    right = build_event_identity(
        market="cn", code="600000", kind="forecast", report_date="2025-12-31"
    )
    result = compare_events(left, right)
    assert result.verdict == VERDICT_DIFFERENT
    assert result.reason == "different_report_period"


def test_compare_same_announcement_date() -> None:
    left = build_event_identity(
        market="cn", code="600000", kind="forecast", announcement_date="2026-01-30"
    )
    right = build_event_identity(
        market="cn", code="600000", kind="forecast", announcement_date="20260130"
    )
    result = compare_events(left, right)
    assert result.verdict == VERDICT_SAME
    assert result.reason == "same_announcement_date"


def test_compare_uses_text_when_announcement_dates_differ() -> None:
    left = build_event_identity(
        market="cn", code="600000", kind="forecast", announcement_date="2026-01-30"
    )
    right = build_event_identity(
        market="cn", code="600000", kind="forecast", announcement_date="2026-01-31"
    )
    same = compare_events(
        left,
        right,
        left_text="预计2025年度净利润同比增长50%至60%",
        right_text="预计2025年度净利润同比增长50%至60%（转载）",
    )
    assert same.verdict == VERDICT_SAME
    assert same.reason == "similar_text"
    assert same.similarity is not None and same.similarity >= 0.6

    different = compare_events(
        left,
        right,
        left_text="预计2025年度净利润同比增长50%至60%",
        right_text="预计2025年度净利润同比下降30%",
    )
    assert different.verdict == VERDICT_DIFFERENT
    assert different.reason == "different_text"


def test_compare_without_text_is_undecided() -> None:
    left = build_event_identity(
        market="cn", code="600000", kind="forecast", announcement_date="2026-01-30"
    )
    right = build_event_identity(
        market="cn", code="600000", kind="forecast", announcement_date="2026-01-31"
    )
    result = compare_events(left, right)
    assert result.verdict == VERDICT_UNDECIDED
    assert result.reason == "different_announcement_date_without_text"

    bare_left = build_event_identity(market="cn", code="600000", kind="forecast")
    bare_right = build_event_identity(market="cn", code="600000", kind="forecast")
    assert compare_events(bare_left, bare_right).verdict == VERDICT_UNDECIDED
    assert compare_events(bare_left, bare_right).reason == "insufficient_fields"


def test_text_similarity_returns_none_for_empty() -> None:
    assert text_similarity("", "任何内容") is None
    assert text_similarity(None, None) is None
    assert text_similarity("完全一样", "完全一样") == 1.0
