# -*- coding: utf-8 -*-
"""每日复盘分类自选股导出测试（离线）。"""
from __future__ import annotations

import json

from scripts import export_eastmoney_watchlist as export


def _payload():
    return {
        "as_of": "2026-12-15",
        "review_as_of": "2026-12-15",
        "sections": {
            "review_shortlist": {"rows": [{"code": "002031", "name": "巨轮智能"}]},
            "focus_pool": {"rows": [{"code": "600000", "name": "浦发银行"}, {"code": "600000", "name": "重复"}]},
            "strong_watch": {
                "rows": [{"code": "300258", "name": "精锻科技"}],
                "leader_rows": [{"code": "000721", "name": "西安饮食"}],
            },
            "defensive_moat": {
                "rows": [
                    {"code": "603939", "name": "益丰药房", "is_main": True},
                    {"code": "600000", "name": "转弱样本", "is_main": False},
                ],
                "watch_rows": [{"code": "600025", "name": "华能水电"}],
                "pending_rows": [{"code": "000559", "name": "万向钱潮"}],
            },
            "strategy_picks": {"rows": [{"code": "002727", "name": "一心堂"}]},
            "trigger_scan": {
                "items": {
                    "sharp_drop": [{"code": "301190", "name": "善水科技"}],
                    "stall": [],
                    "custom_group": [{"code": "600519", "name": "贵州茅台"}],
                }
            },
            "market_review": {
                "limit_up": [{"code": "600410", "name": "华胜天成"}],
                "broken": [{"code": "603119", "name": "浙江荣泰"}],
            },
            "hot_board": {
                "rows": [{"code": "000158", "name": "常山北明"}],
                "up_rows": [{"code": "300509", "name": "新美星"}],
            },
            "lhb": {"today": [{"code": "002467", "name": "二六三"}]},
            "longterm_changes": {
                "rows": [{"code": "000989", "name": "九芝堂"}],
                "hidden_rows": [{"code": "600887", "name": "伊利股份"}],
            },
            "recent_breaks": {"rows": [{"code": "603119", "name": "浙江荣泰"}]},
            "stock_catalysts": {"rows": [{"code": "603370", "name": "华新精科"}]},
        },
    }


def test_export_splits_categories_and_keeps_pure_codes(tmp_path):
    result = export.export(_payload(), tmp_path)
    files = {item["label"]: item for item in result["files"]}
    assert files["重点核查"]["count"] == 1
    assert files["炸板"]["file"].endswith("_炸板.txt")
    assert files["聚焦池"]["count"] == 1
    assert "弱市防守_转弱失效" in files
    assert "触发扫描_短期急跌" in files
    assert "触发扫描_custom_group" in files

    import_dir = tmp_path / "import"
    assert (import_dir / "01_重点核查.txt").read_text(encoding="utf-8") == "002031\n"
    assert (import_dir / "02_聚焦池.txt").read_text(encoding="utf-8") == "600000\n"
    assert (import_dir / files["炸板"]["file"]).read_text(encoding="utf-8") == "603119\n"
    assert (import_dir / files["涨停"]["file"]).read_text(encoding="utf-8") == "600410\n"

    manifest = (tmp_path / "00_清单.txt").read_text(encoding="utf-8-sig")
    preview = (tmp_path / "00_预览.txt").read_text(encoding="utf-8-sig")
    assert "不要导入" in manifest
    assert files["炸板"]["file"] in manifest
    assert "603119 浙江荣泰" in preview
    assert any(name.endswith("横盘跌不动.txt") for name in result["skipped_empty"])


def test_export_ignores_invalid_and_duplicate_codes(tmp_path):
    payload = _payload()
    payload["sections"]["focus_pool"]["rows"] = [
        {"code": "sh600000", "name": "浦发银行"},
        {"code": "600000.SH", "name": "重复"},
        {"code": "bad", "name": "无效"},
    ]
    export.export(payload, tmp_path)
    assert (tmp_path / "import" / "02_聚焦池.txt").read_text(encoding="utf-8") == "600000\n"


def test_main_uses_latest_home_when_date_not_given(tmp_path, monkeypatch):
    import scripts.export_eastmoney_watchlist as mod

    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "home_20261214.json").write_text(json.dumps({"review_as_of": "2026-12-14", "sections": {}}), encoding="utf-8")
    (cache / "home_20261215.json").write_text(json.dumps(_payload()), encoding="utf-8")
    monkeypatch.setattr(mod, "HOME_CACHE_DIR", cache)
    out = tmp_path / "out"
    assert mod.main(["--out-dir", str(out)]) == 0
    assert any(path.name.endswith("_炸板.txt") for path in (out / "import").glob("*.txt"))


def test_export_uses_merged_slow_climb_section_when_present(tmp_path):
    payload = _payload()
    payload["sections"]["slow_climb"] = {
        "status": "ok",
        "rows": [
            {"code": "600201", "name": "无业绩", "business": {"qualified": False}},
            {"code": "600202", "name": "有业绩", "is_slow_climb": True, "business": {"qualified": True}},
            {"code": "600203", "name": "双重重合", "is_slow_climb": True, "is_moat": True, "business": {"qualified": True}},
        ],
    }
    payload["sections"]["trigger_scan"]["items"]["slow_climb"] = [{"code": "600299", "name": "旧触发样本"}]
    result = export.export(payload, tmp_path)
    files = {item["label"]: item for item in result["files"]}
    assert files["小涨连绵_合并"]["count"] == 3
    assert files["小涨连绵_有业绩"]["count"] == 2
    assert files["小涨连绵_双重重合"]["count"] == 1
    assert "弱市防守_主榜" not in files
    assert "触发扫描_小涨连绵" not in files
    assert (tmp_path / "import" / files["小涨连绵_有业绩"]["file"]).read_text(encoding="utf-8") == "600202\n600203\n"
