# -*- coding: utf-8 -*-
"""代码→名称索引：工作台各处显示「代码 + 名称」用，缺失时不能报错。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.services import stock_name_index as index


@pytest.fixture()
def name_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    name_path = tmp_path / "akshare_name_map.json"
    name_path.write_text(
        json.dumps({"ts": 0, "map": {"平安银行": "000001", "光华科技": "002741"}}),
        encoding="utf-8",
    )
    lhb_dir = tmp_path / "lhb"
    lhb_dir.mkdir()
    (lhb_dir / "events_20261120.json").write_text(
        json.dumps({"events": [{"code": "301686", "name": "中塑股份"}]}), encoding="utf-8"
    )
    monkeypatch.setattr(index, "NAME_MAP_PATH", name_path)
    monkeypatch.setattr(index, "LHB_DIR", lhb_dir)
    monkeypatch.setattr(index, "_cache", None)
    monkeypatch.setattr(index, "_loaded_at", 0.0)
    return tmp_path


def test_code_to_name_from_akshare_and_lhb(name_files: Path) -> None:
    assert index.name_of("000001") == "平安银行"
    assert index.name_of("301686") == "中塑股份", "akshare 没覆盖的用龙虎榜补"
    assert index.name_of("999999") == ""


def test_attach_names_does_not_override_existing(name_files: Path) -> None:
    rows = [{"code": "000001"}, {"code": "002741", "name": "已有名称"}]
    index.attach_names(rows)
    assert rows[0]["name"] == "平安银行"
    assert rows[1]["name"] == "已有名称"
