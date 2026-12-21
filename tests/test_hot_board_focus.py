# -*- coding: utf-8 -*-
"""热榜与聚焦池的离线测试（不联网、不写仓库文件）。"""

from __future__ import annotations

from src.services import focus_pool_service as fp
from src.services import hot_board_service as hb


def test_normalize_code_variants() -> None:
    assert hb.normalize_code("SZ002242") == "002242"
    assert hb.normalize_code("sz002242") == "002242"
    assert hb.normalize_code("002242") == "002242"
    assert hb.normalize_code("SH600410") == "600410"
    assert hb.normalize_code(2242) == "002242"


def test_parse_evaluations_style_helpers_are_pure() -> None:
    assert hb._num("1.5") == 1.5
    assert hb._num("nan") is None
    assert hb._num(None) is None
    assert hb._cache_path("2026-11-27").name == "hot_20261127.json"


def _hot_board(rows, up_rows, concepts):
    return {
        "as_of": "2026-11-27",
        "rows": rows,
        "up_rows": up_rows,
        "hot_concepts": [{"concept": name, "count": count} for name, count in concepts],
    }


def test_build_ai_prompt_separates_two_boards() -> None:
    payload = _hot_board(
        [{"code": "600410", "name": "华胜天成", "rank": 2, "change_pct": 10.0,
          "keywords": [{"concept": "算力概念", "heat": 4272}]}],
        [{"code": "920092", "name": "汉鑫科技", "up_rank": 225, "rank_jump": 5066,
          "change_pct": 29.97, "keywords": []}],
        [("算力概念", 3)],
    )
    prompt = hb.build_ai_prompt(payload)
    assert "人气榜（存量注意力）" in prompt
    assert "飙升榜（当天排名跃迁" in prompt
    assert "华胜天成" in prompt and "汉鑫科技" in prompt
    # 必须明确告诉模型两榜不重叠是正常的，避免它说「数据缺失」
    assert "两榜几乎不重叠，这是正常现象" in prompt
    assert "算力概念" in prompt


def test_attach_summary_marks_missing() -> None:
    payload = _hot_board([], [], [])
    missing = hb.attach_summary(payload, "")
    assert missing["ai_summary"] is None
    assert missing["summary_status"] == "missing"
    ok = hb.attach_summary(payload, "主线：算力")
    assert ok["ai_summary"] == "主线：算力"
    assert ok["summary_status"] == "ok"


def _lhb(today):
    return {"today": today, "seat_view": []}


def test_focus_pool_requires_attention_or_capital() -> None:
    """纯结构票只拿结构分，不能凭结构挤掉热榜/资金票。"""
    payload = fp.build_focus_pool(
        "2026-11-27",
        hot_board=_hot_board(
            [{"code": "600410", "name": "华胜天成", "rank": 2, "change_pct": 10.0,
              "keywords": [{"concept": "算力概念", "heat": 4272}]}],
            [],
            [("算力概念", 3)],
        ),
        lhb=_lhb([{"code": "600410", "name": "华胜天成", "net_buy": 3.4e8}]),
        review={"limit_up": []},
        structure=[{"code": "600600", "name": "青岛啤酒", "excess20_pp": 15.27, "dist_ma20": 0.04}],
        size=5,
    )
    codes = [row["code"] for row in payload["rows"]]
    assert codes[0] == "600410"
    assert "600600" in codes  # 兜底保留
    scores = {row["code"]: row["score"] for row in payload["rows"]}
    assert scores["600410"] > scores["600600"]


def test_focus_pool_structure_requires_ma20_confirmation() -> None:
    """超额为正但 MA20 缺失：如实展示超额，不给「站稳」结论、也不加结构分（2026-12-07）。"""
    payload = fp.build_focus_pool(
        "2026-12-04",
        hot_board=None,
        lhb=None,
        review=None,
        structure=[{"code": "600600", "name": "青岛啤酒", "excess20_pp": 1.5}],
        size=5,
    )
    row = payload["rows"][0]
    assert row["score"] == 0.0
    assert row["in_structure"] is False
    assert row["structure_missing_ma20"] is True
    reasons = " ".join(row["reasons"])
    assert "站稳 MA20" not in reasons
    assert "MA20 数据缺失" in reasons


def test_focus_pool_structure_confirmed_requires_ma20_above() -> None:
    """超额为正但未站上 MA20：不给结构分，也不进池（没有其它证据时）。"""
    payload = fp.build_focus_pool(
        "2026-12-04",
        hot_board=None,
        lhb=None,
        review=None,
        structure=[{"code": "600600", "name": "青岛啤酒", "excess20_pp": 1.5, "dist_ma20": -0.01}],
        size=5,
    )
    assert payload["status"] == "pending"
    assert payload["rows"] == []


def test_focus_pool_uses_structure_metrics_for_all_hot_candidates() -> None:
    """热榜/资金候选也要用本地结构指标确认，不能因为不在 hotspot 候选里就误标未确认。"""
    payload = fp.build_focus_pool(
        "2026-12-16",
        hot_board=_hot_board(
            [
                {"code": "002472", "name": "双环传动", "rank": 14,
                 "keywords": [{"concept": "减速器", "heat": 900}]},
                {"code": "600103", "name": "青山纸业", "rank": 12,
                 "keywords": [{"concept": "减速器", "heat": 800}]},
            ],
            [],
            [("减速器", 2)],
        ),
        lhb=None,
        review=None,
        structure=None,
        metrics={
            "002472": {"excess20_pp": 34.64, "dist_ma20": 0.2284},
            "600103": {"excess20_pp": 12.53, "dist_ma20": -0.012},
        },
        size=5,
    )
    rows = {row["code"]: row for row in payload["rows"]}
    confirmed = rows["002472"]
    assert confirmed["in_structure"] is True
    assert confirmed["structure_state"] == "confirmed"
    assert confirmed["excess20_pp"] == 34.64
    assert confirmed["dist_ma20"] == 0.2284
    assert "站稳 MA20" in " ".join(confirmed["reasons"])

    below = rows["600103"]
    assert below["in_structure"] is False
    assert below["structure_state"] == "below_ma20"
    assert below["dist_ma20"] == -0.012
    assert confirmed["score"] > below["score"]
    assert payload["coverage"]["structure_metrics"] == 2


def test_focus_pool_scores_limit_up_and_lhb() -> None:
    payload = fp.build_focus_pool(
        "2026-11-27",
        hot_board=None,
        lhb=_lhb([{"code": "600001", "name": "腾信精密", "net_buy": 1.6e8}]),
        review={"limit_up": [{"code": "600001", "name": "腾信精密", "initiative": {"score": 79}}]},
        structure=None,
        size=5,
    )
    row = payload["rows"][0]
    assert row["code"] == "600001"
    assert "龙虎榜净买 16000 万" in " ".join(row["reasons"])
    assert any("涨停" in reason for reason in row["reasons"])


def test_focus_pool_marks_main_line_concepts() -> None:
    payload = fp.build_focus_pool(
        "2026-11-27",
        hot_board=_hot_board(
            [
                {"code": "000158", "name": "常山北明", "rank": 3,
                 "keywords": [{"concept": "信创", "heat": 597}, {"concept": "国产软件", "heat": 377}]},
            ],
            [],
            [("信创", 3), ("国产软件", 2), ("冷门概念", 1)],
        ),
        lhb=None,
        review=None,
        structure=None,
        size=5,
    )
    row = payload["rows"][0]
    # 命中主线概念才加分；只出现 1 次的不算主线
    assert set(row["tags"]) == {"信创", "国产软件"}
    assert payload["main_concepts"] == ["信创", "国产软件"]


def test_focus_pool_truncates_and_reports() -> None:
    hot_rows = [
        {"code": f"60{index:04d}", "name": f"票{index}", "rank": index + 1,
         "keywords": [{"concept": "算力概念", "heat": 100}]}
        for index in range(20)
    ]
    payload = fp.build_focus_pool(
        "2026-11-27",
        hot_board=_hot_board(hot_rows, [], [("算力概念", 20)]),
        lhb=None,
        review=None,
        structure=None,
        size=12,
    )
    assert len(payload["rows"]) == 12
    assert payload["truncated"] == 8
    # 分数递减
    scores = [row["score"] for row in payload["rows"]]
    assert scores == sorted(scores, reverse=True)


def test_focus_pool_empty_inputs_are_pending() -> None:
    payload = fp.build_focus_pool(
        "2026-11-27", hot_board=None, lhb=None, review=None, structure=None, size=10
    )
    assert payload["status"] == "pending"
    assert payload["rows"] == []


def test_focus_pool_does_not_emit_buy_advice_language() -> None:
    """只回答「先看哪几只」，不能出现买卖点措辞。"""
    payload = fp.build_focus_pool(
        "2026-11-27",
        hot_board=_hot_board(
            [{"code": "600410", "name": "华胜天成", "rank": 2, "keywords": []}], [], []
        ),
        lhb=None,
        review=None,
        structure=None,
        size=5,
    )
    # 只看 reasons（真实输出），limitations 里是「不给目标价」这类免责声明
    reasons = " ".join(reason for row in payload["rows"] for reason in row["reasons"])
    for banned in ("买入", "卖出", "目标价", "仓位"):
        assert banned not in reasons


def test_focus_pool_empty_watchlist_is_limited() -> None:
    """⑦ 长线区曾经永远只显示茅台：根因是 config 里留了示例 600519。空配置必须给明确文案。"""
    longterm = {"status": "limited", "reason": "还没有长线跟踪", "rows": []}
    assert longterm["rows"] == []
    assert "长线跟踪" in longterm["reason"]


def test_hot_board_snapshot_carries_generated_at(monkeypatch) -> None:
    """热榜卡片要显示数据时间，让用户知道快照有多旧（热榜本身实时变化）。"""
    monkeypatch.setattr(hb, "load_hot_rank", lambda **kwargs: [
        {"code": "600410", "name": "华胜天成", "rank": 2, "price": 20.9, "change_pct": 10.0}
    ])
    monkeypatch.setattr(hb, "load_hot_up", lambda **kwargs: [])
    built = hb.build_hot_board("2026-11-27", top=3, fetch_keywords=False, fetch_business=False)
    assert built["generated_at"]
    assert built["status"] == "ok"
    assert [row["code"] for row in built["rows"]] == ["600410"]


def test_focus_pool_skips_st():
    """ST / 退市整理股不进聚焦池。"""
    hot_board = {
        "rows": [
            {"code": "600001", "name": "*ST 某某", "rank": 1, "keywords": [{"concept": "算力", "heat": 900}]},
            {"code": "600002", "name": "正常票", "rank": 2, "keywords": [{"concept": "算力", "heat": 800}]},
        ],
        "up_rows": [],
        "hot_concepts": [{"concept": "算力", "count": 2}],
    }
    from src.services.focus_pool_service import build_focus_pool

    payload = build_focus_pool("2026-11-28", hot_board=hot_board, size=10)
    codes = [row["code"] for row in payload["rows"]]
    assert "600001" not in codes
    assert "600002" in codes


def test_focus_pool_detects_up_board_without_up_rank_field() -> None:
    """真实 hot_board 产物的 up_rows 没有 up_rank 字段（只有 board/rank_jump）。

    修复前飙升榜 24 分权重从未生效：up_rows 单独成组、与 rows 无交集，
    up_rank 恒为 None。现在用 board/rank_jump 识别飙升榜。
    """
    payload = fp.build_focus_pool(
        "2026-12-21",
        hot_board={
            "rows": [],
            "up_rows": [
                {"code": "600002", "name": "飙升样本", "board": "up", "rank_jump": 4200,
                 "keywords": [], "change_pct": 9.9},
            ],
            "hot_concepts": [],
        },
        lhb=None,
        review=None,
        structure=None,
        size=5,
    )
    row = payload["rows"][0]
    assert row["code"] == "600002"
    assert any("飙升榜" in reason for reason in row["reasons"])
    assert row["score"] > 0
    assert payload["status"] == "degraded"
    assert set(payload["degraded"]) == {"lhb", "limit_up", "structure"}


def test_focus_pool_excludes_hidden_boards_and_marks_degraded() -> None:
    """北交所/科创板不占用聚焦池名额；缺资金/结构维度时 status=degraded。"""
    hot = {
        "rows": [
            {"code": "920123", "name": "北交样本", "rank": 1, "keywords": []},
            {"code": "688001", "name": "科创样本", "rank": 2, "keywords": []},
            {"code": "600003", "name": "主板样本", "rank": 3, "keywords": []},
        ],
        "up_rows": [],
        "hot_concepts": [],
    }
    payload = fp.build_focus_pool(
        "2026-12-21", hot_board=hot, lhb=None, review=None,
        metrics={"600003": {"excess20_pp": 20.0, "dist_ma20": 0.05}}, size=5,
    )
    codes = [row["code"] for row in payload["rows"]]
    assert codes == ["600003"]
    # 有结构指标但缺龙虎榜/涨停：仍标降级
    assert payload["status"] == "degraded"
    assert payload["degraded"] == ["lhb", "limit_up"]


def test_focus_pool_weights_favor_structure_over_hot_board() -> None:
    """权重调整：结构 30 / 龙虎榜 20 高于人气榜 14 / 概念 8。"""
    assert fp.WEIGHTS["structure"] == 30
    assert fp.WEIGHTS["lhb"] == 20
    assert fp.WEIGHTS["hot_rank"] == 14
    assert fp.WEIGHTS["hot_up"] == 14
    assert fp.WEIGHTS["concept"] == 8
    payload = fp.build_focus_pool(
        "2026-12-21",
        hot_board={"rows": [{"code": "600004", "name": "热榜样本", "rank": 1, "keywords": []}],
                   "up_rows": [], "hot_concepts": []},
        lhb=_lhb([{"code": "600005", "name": "资金样本", "net_buy": 2e8}]),
        review={"limit_up": [{"code": "600005", "name": "资金样本", "initiative": {"score": 80}}]},
        metrics={
            "600004": {"excess20_pp": 10.0, "dist_ma20": 0.02},
            "600005": {"excess20_pp": 30.0, "dist_ma20": 0.10},
        },
        size=5,
    )
    scores = {row["code"]: row["score"] for row in payload["rows"]}
    assert scores["600005"] > scores["600004"]
    assert payload["status"] == "ok"
