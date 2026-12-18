# -*- coding: utf-8 -*-
"""小涨连绵 × 弱市防守合并列表：统一业绩分级、双重重合与业绩优先排序。"""
from __future__ import annotations

from api.v1.endpoints import workbench
from src.services import defensive_moat_service


def _slow(code: str, name: str, **overrides):
    base = {
        "code": code,
        "name": name,
        "chg20_pct": 12.0,
        "up_day_ratio": 0.65,
        "max_pullback_pct": -5.0,
        "recovery_days": 2,
        "stage": "mid",
        "grade": "A",
        "nmc_yi": 80.0,
        "why": f"{name} 20 日稳步上行",
        "spark": [10.0, 10.5, 11.0, 11.5],
    }
    base.update(overrides)
    return base


def _moat(code: str, name: str, *, qualified=True, profit_yoy=20.0, grade="A"):
    return {
        "code": code,
        "name": name,
        "industry": "医药商业",
        "is_main": True,
        "status": "持续入选",
        "streak": 5,
        "grade": grade,
        "grade_label": "业绩增长" if grade == "A" else "业绩承压",
        "grade_tone": "success" if grade == "A" else "warning",
        "business": {"qualified": qualified, "reasons": [] if qualified else ["最新报告期净利润为负"]},
        "financial": {
            "report_period": "2026Q3",
            "revenue_yoy_pct": 5.0,
            "net_profit_yoy_pct": profit_yoy,
            "roe_pct": 12.0,
        },
        "price": {
            "ret20_pct": 15.0,
            "win_rate_pct": 85.0,
            "down_days": 33,
            "win_days": 28,
            "max_dd60_pct": -6.0,
            "vol60_pct": 25.0,
            "amount20_yi": 2.5,
        },
        "labels": ["低波业绩", "相对抗跌"],
        "reason": "",
    }


def _evaluated(code: str, name: str, *, qualified: bool, grade: str, profit_yoy: float | None):
    return {
        "code": code,
        "name": name,
        "industry": "专用设备",
        "grade": grade,
        "grade_label": "业绩增长" if qualified else "不进入主榜",
        "grade_tone": "success" if qualified else "muted",
        "business": {"qualified": qualified, "reasons": [] if qualified else ["本地财务数据缺失"]},
        "financial": {
            "report_period": "2026Q3",
            "revenue_yoy_pct": 10.0 if qualified else None,
            "net_profit_yoy_pct": profit_yoy,
            "roe_pct": 15.0 if qualified else None,
        },
        "price": {
            "ret20_pct": 10.0,
            "win_rate_pct": 70.0 if qualified else 40.0,
            "down_days": 33,
            "win_days": 23 if qualified else 13,
            "max_dd60_pct": -8.0,
            "vol60_pct": 30.0,
            "amount20_yi": 1.5,
        },
        "structure": {},
        "labels": [],
        "reason": "",
    }


def test_merge_unifies_sources_and_puts_qualified_first(monkeypatch):
    trigger_scan = {
        "status": "ok",
        "as_of": "2026-12-18",
        "items": {
            "slow_climb": [
                _slow("600001", "无业绩样本"),
                _slow("600002", "有业绩样本", chg20_pct=10.0, stage="early"),
                _slow("600003", "双重重合样本", chg20_pct=15.0),
                {"code": "920001", "name": "北交所样本"},
            ]
        },
    }
    moat = {
        "status": "ok",
        "market": {"label": "偏弱", "hs300_ret20_pct": -0.66},
        "rows": [
            _moat("600003", "双重重合样本", profit_yoy=16.85),
            _moat("600004", "只有逆势慢牛", profit_yoy=8.0),
        ],
    }

    def fake_evaluate(as_of, codes):
        assert as_of == "2026-12-18"
        assert set(codes) == {"600001", "600002"}
        return {
            "600001": _evaluated("600001", "无业绩样本", qualified=False, grade="D", profit_yoy=None),
            "600002": _evaluated("600002", "有业绩样本", qualified=True, grade="A", profit_yoy=50.0),
        }

    monkeypatch.setattr(defensive_moat_service, "evaluate_codes", fake_evaluate)

    section = workbench._slow_climb_merged("2026-12-18", trigger_scan, moat)

    assert section["status"] == "ok"
    assert section["counts"] == {
        "total": 4,
        "slow_climb": 3,
        "moat": 2,
        "both": 1,
        "qualified": 3,
        "grade_a": 3,
        "grade_b": 0,
        "grade_c": 0,
        "grade_d": 1,
    }
    ordered = [row["code"] for row in section["rows"]]
    assert ordered == ["600002", "600003", "600004", "600001"]
    both = next(row for row in section["rows"] if row["code"] == "600003")
    assert both["sources"] == ["slow_climb", "moat"]
    assert both["is_moat"] is True
    assert both["moat_status"] == "持续入选"
    assert both["slow"]["chg20_pct"] == 15.0
    moat_only = next(row for row in section["rows"] if row["code"] == "600004")
    assert moat_only["sources"] == ["moat"]
    assert moat_only["is_slow_climb"] is False
    assert moat_only["slow"] is None
    slow_only = next(row for row in section["rows"] if row["code"] == "600001")
    assert slow_only["sources"] == ["slow_climb"]
    assert slow_only["business"]["qualified"] is False
    assert slow_only["slow"]["slow_grade"] == "A"


def test_merge_stays_honest_when_scan_is_missing(monkeypatch):
    moat = {"status": "ok", "rows": [_moat("600004", "只有逆势慢牛")]}
    monkeypatch.setattr(defensive_moat_service, "evaluate_codes", lambda *args, **kwargs: {})
    section = workbench._slow_climb_merged("2026-12-18", {"status": "pending", "reason": "尚无快照"}, moat)
    assert section["status"] == "ok"
    assert section["rows"][0]["code"] == "600004"
    assert any("仅展示弱市防守" in item for item in section["limitations"])
