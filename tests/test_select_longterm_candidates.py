# -*- coding: utf-8 -*-
"""长线候选自动建案：按业绩连续改善自己挑，不靠人工指定。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pandas as pd
import pytest

import scripts.select_longterm_candidates as sc


def _frame(rows: List[Dict[str, Any]]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def _quarter_frame(code: str, name: str, *, yoy: float, roe: float, np_yi: float, cfps: float) -> List[Dict[str, Any]]:
    """一行业绩快照；只填筛选用得到的列，模拟 yjbb CSV。"""
    return [
        {
            "股票代码": code,
            "股票简称": name,
            "净利润-净利润": np_yi * 1e8,
            "净利润-同比增长": yoy,
            "净利润-季度环比增长": 0.0,
            "净资产收益率": roe,
            "每股经营现金流量": cfps,
            "销售毛利率": 30.0,
            "所处行业": "测试",
            "最新公告日期": "2026-10-30",
        }
    ]


def _three_quarters() -> Dict[str, pd.DataFrame]:
    """三只票：AAA/BBB 连续改善，CCC 增速下滑（不入选）。"""
    codes = [
        ("600001", "AAA", [30.0, 60.0, 120.0], 12.0, 3.0, 1.0),
        ("600002", "BBB", [10.0, 40.0, 90.0], 9.0, 2.0, 0.5),
        ("600003", "CCC", [50.0, 40.0, 30.0], 15.0, 5.0, 1.0),
    ]
    frames: Dict[str, pd.DataFrame] = {}
    for index, quarter in enumerate(["20260331", "20260630", "20260930"]):
        rows: List[Dict[str, Any]] = []
        for code, name, series, roe, np_yi, cfps in codes:
            rows.extend(
                _quarter_frame(code, name, yoy=series[index], roe=roe, np_yi=np_yi, cfps=cfps)
            )
        frames[quarter] = _frame(rows)
    return frames


@pytest.fixture()
def fake_frames(monkeypatch: pytest.MonkeyPatch) -> Dict[str, pd.DataFrame]:
    frames = _three_quarters()
    monkeypatch.setattr(sc, "load_earnings", lambda quarter, **kwargs: frames[quarter])
    monkeypatch.setattr(sc, "price_metrics", lambda db_path, codes: pd.DataFrame())
    monkeypatch.setattr(sc, "recent_quarters", lambda as_of, count=3: ["20260930", "20260630", "20260331"])
    return frames


def test_is_st_and_excluded_board_filters() -> None:
    assert sc._is_st("*ST康得") is True
    assert sc._is_st("生益科技") is False
    assert sc._is_excluded_board("920045") is True
    assert sc._is_excluded_board("830799") is True
    # B 股不进长线候选（2026-12-07 建过 900937，户数接口不支持导致证据步骤失败）
    assert sc._is_excluded_board("900937") is True
    assert sc._is_excluded_board("200002") is True
    assert sc._is_excluded_board("600183") is False


def test_screen_keeps_only_three_quarter_improvement(fake_frames: Dict[str, pd.DataFrame]) -> None:
    result = sc.screen(as_of="2026-11-27")

    assert result["status"] == "ok"
    codes = [row["code"] for row in result["rows"]]
    assert codes == ["600001", "600002"]  # CCC 增速连续下滑，被排除
    # 业绩优先：同比高的排前面
    assert result["rows"][0]["yoy_pct"] == 120.0
    assert result["rows"][0]["yoy_series"] == [30.0, 60.0, 120.0]


def test_screen_filters_earnings_improvers_without_launch_trace(
    fake_frames: Dict[str, pd.DataFrame], monkeypatch: pytest.MonkeyPatch
) -> None:
    """业绩改善但没启动痕迹的票不建案；保留有启动痕迹的票。"""
    def fake_launch(code: str, as_of: str) -> Dict[str, Any]:
        if code == "600002":
            return {"state": "none", "reason": "近10日仅 1.8%，长期横盘"}
        return {"state": "launch", "reason": "近10日 +12%，站上 MA20"}

    monkeypatch.setattr(sc, "launch_metrics", fake_launch)
    result = sc.screen(as_of="2026-11-27")

    assert [row["code"] for row in result["rows"]] == ["600001"]
    assert result["filtered_no_launch"] == 1


def test_screen_excludes_st_and_bse(fake_frames: Dict[str, pd.DataFrame]) -> None:
    st_rows = _quarter_frame("600009", "*ST测试", yoy=500.0, roe=30.0, np_yi=9.0, cfps=2.0)
    bse_rows = _quarter_frame("920001", "北交票", yoy=500.0, roe=30.0, np_yi=9.0, cfps=2.0)
    for quarter in fake_frames:
        fake_frames[quarter] = pd.concat([fake_frames[quarter], _frame(st_rows), _frame(bse_rows)], ignore_index=True)

    codes = [row["code"] for row in sc.screen(as_of="2026-11-27")["rows"]]

    assert "600009" not in codes
    assert "920001" not in codes


def test_screen_reports_missing_quarters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sc, "load_earnings", lambda quarter, **kwargs: None)
    monkeypatch.setattr(sc, "recent_quarters", lambda as_of, count=3: ["20260930", "20260630", "20260331"])

    result = sc.screen(as_of="2026-11-27")

    assert result["status"] == "missing_data"
    assert "watch_earnings_divergence" in result["reason"]


def test_build_tracks_dry_run_writes_nothing(fake_frames: Dict[str, pd.DataFrame]) -> None:
    result = sc.build_tracks(as_of="2026-11-27", limit=5, dry_run=True)

    assert result["dry_run"] is True
    assert [row["action"] for row in result["actions"]] == ["dry_run", "dry_run"]
    assert "连续三个报告期累计净利同比改善" in result["actions"][0]["hypothesis"]


def test_build_tracks_is_idempotent(fake_frames: Dict[str, pd.DataFrame], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sc, "write_profile_cache_earnings", lambda rows, frames, cache_dir=None: [])
    calls: List[Dict[str, Any]] = []

    class _Track:
        track_id = "t-1"
        status = "pending"

    class _Service:
        def create_or_get(self, **kwargs: Any):
            calls.append(kwargs)
            return _Track(), len(calls) <= 2  # 第一次两只都新建，第二次都返回既有

    monkeypatch.setattr(
        "src.services.research_tracking_service.ResearchTrackingService", lambda *a, **kw: _Service()
    )

    first = sc.build_tracks(as_of="2026-11-27", limit=5, dry_run=False)
    second = sc.build_tracks(as_of="2026-11-27", limit=5, dry_run=False)

    assert first["created"] == 2
    assert second["created"] == 0
    assert [row["action"] for row in second["actions"]] == ["existing", "existing"]
    # 建案必须显式声明长线身份，不能落成 short
    assert calls[0]["horizon"] == "long"
    assert calls[0]["business_layer"] == "longterm"
    assert calls[0]["hypothesis_key"] == "earnings_improve"
    assert calls[0]["branch"] == "auto_screen"
    # 建出来是待确认，不是 tracking
    assert calls[0]["source_type"] == "auto_screen"


def test_write_profile_cache_earnings_merges_existing(tmp_path: Path, fake_frames: Dict[str, pd.DataFrame]) -> None:
    target = tmp_path / "fina_indicator_600001.csv"
    target.write_text(
        "ts_code,ann_date,end_date,or_yoy,netprofit_yoy,roe,grossprofit_margin,ocfps,debt_to_assets,data_source\n"
        "600001.SH,2025-10-30,20250930,1.0,2.0,3.0,4.0,5.0,,akshare\n",
        encoding="utf-8",
    )

    written = sc.write_profile_cache_earnings([{"code": "600001"}], fake_frames, cache_dir=tmp_path)

    assert written == [str(target)]
    frame = pd.read_csv(target, dtype={"end_date": str, "ann_date": str})
    # 旧报告期保留，新报告期替换/追加
    assert set(frame["end_date"]) == {"20250930", "20260331", "20260630", "20260930"}
    latest = frame.loc[frame["end_date"] == "20260930"].iloc[0]
    assert latest["netprofit_yoy"] == 120.0
    assert latest["ann_date"] == "20261030"
    assert latest["data_source"] == "yjbb_em"


def test_written_cache_respects_historical_cutoff(tmp_path, monkeypatch, fake_frames):
    from src.services import profile_card_service as pcs

    for quarter, frame in fake_frames.items():
        frame["最新公告日期"] = {"20260331": "2026-04-29", "20260630": "2026-08-29", "20260930": "2026-10-26"}[quarter]
    sc.write_profile_cache_earnings([{"code": "600001"}], fake_frames, cache_dir=tmp_path)
    monkeypatch.setattr(pcs, "PROFILE_CACHE_DIR", tmp_path)
    result = pcs._earnings_section("600001", as_of="2026-09-01")
    assert result["report_period"] == "2026-06-30"
    assert result["ann_date"] == "2026-08-29"


def test_batch_cache_does_not_overwrite_newer_single_stock_disclosure(tmp_path, fake_frames):
    path = tmp_path / "fina_indicator_600001.csv"
    path.write_text(
        "ts_code,ann_date,end_date,netprofit_yoy,debt_to_assets\n"
        "600001.SH,20261101,20260930,130.0,25.0\n", encoding="utf-8",
    )
    sc.write_profile_cache_earnings([{"code": "600001"}], fake_frames, cache_dir=tmp_path)
    latest = pd.read_csv(path, dtype=str).query("end_date == '20260930'").iloc[0]
    assert latest["ann_date"] == "20261101"
    assert latest["netprofit_yoy"] == "130.0"
    assert latest["debt_to_assets"] == "25.0"


@pytest.mark.parametrize("flags,force,offline", [([], False, True), (["--refresh"], True, False), (["--allow-network"], False, False)])
def test_cli_refresh_contract(flags, force, offline, fake_frames, monkeypatch):
    calls = []
    monkeypatch.setattr(sc, "load_earnings", lambda quarter, **kwargs: calls.append(kwargs) or fake_frames[quarter])
    assert sc.main(["--as-of", "2026-11-30", *flags]) == 0
    assert len(calls) == 3
    assert all(c["refresh"] == force and c["no_network"] == offline for c in calls)
    assert all(c["max_age_days"] == 7 for c in calls)


def test_cli_missing_source_is_not_success(monkeypatch):
    monkeypatch.setattr(sc, "load_earnings", lambda quarter, **kwargs: None)
    assert sc.main(["--as-of", "2026-11-30"]) == 1
