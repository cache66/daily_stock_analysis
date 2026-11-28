# -*- coding: utf-8 -*-
"""复盘验证账本的离线测试（不联网、不写库）。"""

from __future__ import annotations

import pytest

from src.services import lhb_review_tracking as tracking
from src.services import review_ledger_service as ledger


def test_tracked_buckets_have_consistent_keys() -> None:
    for bucket, (signal, label) in tracking.TRACKED_BUCKETS.items():
        assert signal.startswith("lhb_")
        assert label
        assert tracking.hypothesis_key_for(bucket, "2026-11-20") == f"signal:{signal}:2026-11-20"
    # 账本反查表与跟踪定义一致
    assert tracking.bucket_signal_map()["lhb_flush_rebound"] == "flush_rebound"
    assert tracking.bucket_labels()["lhb_flush_rebound"] == "龙虎榜·跌停后有人接"


def test_record_review_skips_untracked_buckets() -> None:
    rows = [{"bucket": "retail", "code": "600156"}, {"bucket": "small", "code": "000001"}]
    assert tracking.record_review(rows, as_of="2026-11-20") == {}
    assert tracking.tracked_code_count(rows) == 0


def test_stat_summary() -> None:
    stats = ledger._stat([0.01, -0.02, 0.05])
    assert stats is not None
    assert stats["n"] == 3
    assert stats["mean"] == pytest.approx(0.04 / 3)
    assert stats["median"] == pytest.approx(0.01)
    assert stats["win"] == pytest.approx(2 / 3)
    assert ledger._stat([]) is None


def test_label_prefers_bucket_label() -> None:
    assert ledger._label_of("lhb_big_money_low") == "龙虎榜·有资金玩(位置不高)"
    assert ledger._label_of("hundred_day_high") == "百日新高"


def _samples(n: int):
    return [
        {
            "source": "hundred_day_high",
            "code": f"60{index:04d}",
            "signal_date": "2026-11-20",
            "ret1": 0.01,
            "ret3": 0.02,
            "ret5": 0.03,
        }
        for index in range(n)
    ]


def test_aggregate_details_keep_all_by_default() -> None:
    """账本明细默认不截断：界面要能看到全部样本（用户 2026-11-26 反馈）。"""
    rows = ledger._aggregate(_samples(35), {})
    assert rows[0]["n"] == 35
    assert len(rows[0]["details"]) == 35


def test_aggregate_details_limit_is_optional() -> None:
    rows = ledger._aggregate(_samples(35), {}, detail_limit=10)
    assert len(rows[0]["details"]) == 10


def _payload(**overrides):
    base = {
        "as_of": "2026-11-20",
        "window": 60,
        "dates": 60,
        "coverage": {"samples": 10, "replay_samples": 100, "sources": 2, "matured": 8,
                     "replay_matured": 60, "cold_days": 7,
                     "verdicts": {"2026-11-19": "flushing", "2026-11-11": "confirmed"}},
        "rows": [
            {"label": "龙虎榜·跌停后有人接", "family": "lhb", "n": 5, "matured": 4,
             "ret1": {"mean": 0.01, "median": 0.01, "win": 0.75, "n": 5},
             "ret3": {"mean": 0.02, "median": 0.01, "win": 0.75, "n": 4},
             "cold_ret3": {"mean": -0.01, "median": -0.01, "win": 0.0, "n": 1},
             "warm_ret3": {"mean": 0.03, "median": 0.02, "win": 1.0, "n": 3},
             "flushing_ret3": {"mean": -0.02, "median": -0.02, "win": 0.0, "n": 2},
             "other_ret3": {"mean": 0.04, "median": 0.03, "win": 0.9, "n": 2}},
        ],
        "replay_rows": [
            {"label": "龙虎榜·有资金玩(位置不高)", "family": "lhb", "n": 100, "matured": 80,
             "ret1": {"mean": -0.03, "median": -0.03, "win": 0.3, "n": 100},
             "ret3": {"mean": -0.05, "median": -0.06, "win": 0.35, "n": 80},
             "cold_ret3": None, "warm_ret3": {"mean": -0.04, "median": -0.05, "win": 0.4, "n": 60},
             "flushing_ret3": {"mean": -0.07, "median": -0.08, "win": 0.3, "n": 40},
             "other_ret3": {"mean": -0.03, "median": -0.03, "win": 0.45, "n": 40}},
        ],
    }
    base.update(overrides)
    return base


def test_render_markdown_sections() -> None:
    markdown = ledger.render_markdown(_payload())
    assert "复盘验证账本" in markdown
    assert "真实前向样本" in markdown
    assert "补录样本" in markdown
    assert "龙虎榜·跌停后有人接" in markdown
    assert "+2.00%" in markdown  # T+3 均值
    assert "出清中 T+3" in markdown
    assert "其它阶段 T+3" in markdown
    assert "出清中 1 天" in markdown


def test_render_markdown_without_samples() -> None:
    payload = _payload(rows=[], replay_rows=[], coverage={
        "samples": 0, "replay_samples": 0, "sources": 0, "matured": 0, "replay_matured": 0, "cold_days": 0,
    })
    markdown = ledger.render_markdown(payload)
    assert "还没有真实前向样本" in markdown


def test_verdict_brief_counts_states() -> None:
    brief = ledger._verdict_brief({"a": "flushing", "b": "flushing", "c": "confirmed"})
    assert "出清中 2 天" in brief
    assert "确认 1 天" in brief
    assert ledger._verdict_brief({}) == "—"
