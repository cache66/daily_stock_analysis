# -*- coding: utf-8 -*-
"""B3 外部能力试接：千股千评关注度 adapter + 首页只读 section。

边界（必须保持）：
- 只读展示，不写研究状态；
- 开关默认关闭，关闭时 section 返回 disabled；
- 无缓存时返回 pending 并给运行命令；
- 外部失败降级为 unavailable，不外抛。
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from api.v1.endpoints import workbench as wb
from data_provider import external_comment_adapter as adapter


def _frame() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "序号": 1,
                "代码": "600519",
                "名称": "贵州茅台",
                "关注指数": 88.8,
                "机构参与度": 0.4,
                "综合得分": 70.0,
                "主力成本": 11.23456,
                "目前排名": 100,
                "涨跌幅": 1.2,
                "交易日": "2026-11-20",
            },
            {
                "序号": 2,
                "代码": "000001",
                "名称": "平安银行",
                "关注指数": None,
                "机构参与度": float("nan"),
                "综合得分": 51.1,
                "主力成本": 12.0,
                "目前排名": 227,
                "涨跌幅": -1.4,
                "交易日": "2026-11-20",
            },
        ]
    )


def _write_snapshot(root: Path, trade_date: str = "2026-11-20") -> None:
    payload = {
        "status": "ok",
        "source": adapter.SOURCE,
        "trade_date": trade_date,
        "generated_at": "2026-11-20T19:30:00",
        "quality": "complete",
        "limitation": "只作参照",
        "rows": {
            "600519": {"attention": 88.8, "inst_participation": 0.4},
            "000001": {"attention": None, "inst_participation": None},
        },
    }
    root.mkdir(parents=True, exist_ok=True)
    (root / f"comment_{trade_date.replace('-', '')}.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def test_normalize_maps_fields_and_keeps_none() -> None:
    out = adapter.normalize(_frame())
    assert out["trade_date"] == "2026-11-20"
    row = out["rows"]["600519"]
    assert row["attention"] == 88.8
    assert row["inst_participation"] == 0.4
    assert row["main_cost"] == 11.2346  # 四舍五入到 4 位
    # NaN / None 不写成 0，保留为 None 让上层区分「没数据」和「数据是 0」
    assert out["rows"]["000001"]["attention"] is None
    assert out["rows"]["000001"]["inst_participation"] is None


def test_normalize_rejects_missing_columns() -> None:
    with pytest.raises(ValueError):
        adapter.normalize(pd.DataFrame([{"代码": "600519"}]))


def test_fetch_and_cache_degrades_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom():
        raise RuntimeError("network down")

    monkeypatch.setattr("akshare.stock_comment_em", boom, raising=False)
    result = adapter.fetch_and_cache()
    assert result["status"] == "unavailable"
    assert "network down" in result["reason"]


def test_attention_for_reads_cache_and_filters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adapter, "CACHE_DIR", tmp_path)
    _write_snapshot(tmp_path)

    result = adapter.attention_for(["600519", "000002"], "2026-11-20")
    assert result["status"] == "ok"
    assert result["trade_date"] == "2026-11-20"
    assert set(result["by_code"]) == {"600519"}
    assert result["by_code"]["600519"]["attention"] == 88.8


def test_attention_for_ignores_future_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adapter, "CACHE_DIR", tmp_path)
    _write_snapshot(tmp_path, trade_date="2026-11-25")

    result = adapter.attention_for(["600519"], "2026-11-20")
    assert result["status"] == "pending"
    assert "external_signal_snapshot" in result["reason"]


def test_section_is_disabled_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EXTERNAL_COMMENT_ENABLED", raising=False)
    monkeypatch.setattr(adapter, "CACHE_DIR", tmp_path)
    _write_snapshot(tmp_path)

    section = wb._external_comment("2026-11-20", ["600519"])
    assert section["status"] == "disabled"
    assert section["by_code"] == {}


def test_section_returns_attention_when_enabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXTERNAL_COMMENT_ENABLED", "true")
    monkeypatch.setattr(adapter, "CACHE_DIR", tmp_path)
    _write_snapshot(tmp_path)

    section = wb._external_comment("2026-11-20", ["600519"])
    assert section["status"] == "ok"
    assert section["by_code"]["600519"]["inst_participation"] == 0.4


def test_observe_rows_carry_attention_without_touching_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EXTERNAL_COMMENT_ENABLED", "true")
    monkeypatch.setattr(adapter, "CACHE_DIR", tmp_path)
    _write_snapshot(tmp_path)

    observe_dir = tmp_path / "observe"
    out_dir = observe_dir / "2026-11-20"
    out_dir.mkdir(parents=True)
    (out_dir / "observe.json").write_text(
        json.dumps(
            {
                "as_of": "2026-11-20",
                "observations": [
                    {
                        "track_pk": 1,
                        "code": "600519",
                        "status": "tracking",
                        "event_ref": "ev2:cn:600519:2026-09-30:report:unknown_announce",
                        "event_date": "2026-10-31",
                        "ret5_pct": 3.0,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(wb, "OBSERVE_DIR", observe_dir)
    monkeypatch.setattr(wb, "_waiting_tracks", lambda as_of, limit=10, cases=None: [])
    monkeypatch.setattr(wb, "_quiescent_total", lambda cases=None: 0)

    section = wb._research_observe("2026-11-20")
    row = section["rows"][0]
    assert row["attention"] == 88.8
    assert row["inst_participation"] == 0.4
    assert row["ret5_pct"] == 3.0  # 观察数据本身不被外部能力影响
    assert section["external_comment"]["status"] == "ok"
