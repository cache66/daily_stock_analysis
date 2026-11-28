# -*- coding: utf-8 -*-
"""市场转折确认信号：用「宽度 + 涨跌停结构」判底部，不靠单一指数站上 MA20。

背景（2026-11-19）：当天科创50 +1.83% 收盘站上 MA20，但同日跌停 68 家、
封板率 48.9%、全市场站上 MA20 只有 11.6%。指数站上均线既可能是趋势修复，
也可能是权重护盘掩盖的个股杀跌——单一条件会给出相反结论。这里改成多条件
投票 + 三态判定，并把「跌停收窄」这类方向性证据单独记一条。

口径（阈值全部集中在 DEFAULT_THRESHOLDS，判断分支不写死数字）：
1. 跌停家数      越低越好（出清完成的直接证据）
2. 封板率        越高越好 = 涨停 / (涨停 + 炸板)
3. 市场宽度      全市场收盘 >= MA20 的占比
4. 最高连板      有资金敢接力才会出现高位板
5. 涨跌停比      涨停 / max(跌停, 1)

判定：
- 确认（右侧）：无红灯且绿灯 >= 4
- 初现（待确认）：无红灯且绿灯 >= 2
- 出清中（左侧）：其余（含任一红灯）

本模块只做口径聚合，不产生买卖指令；调用方负责展示与解释。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

GREEN = "green"
YELLOW = "yellow"
RED = "red"

STATE_LABELS = {GREEN: "达标", YELLOW: "接近", RED: "不达标"}

DEFAULT_THRESHOLDS: Dict[str, float] = {
    "limit_down_green": 20.0,
    "limit_down_yellow": 40.0,
    "seal_rate_green": 0.60,
    "seal_rate_yellow": 0.50,
    "above_ma20_green": 0.30,
    "above_ma20_yellow": 0.18,
    "highest_boards_green": 4.0,
    "highest_boards_yellow": 3.0,
    "updown_ratio_green": 2.0,
    "updown_ratio_yellow": 1.0,
}

# 判定门槛（绿灯数 / 红灯数），与阈值分开，便于单独调整
# 红灯必须为 0 才算闭环：核心指标只要有一项不达标，就不叫「初现」
CONFIRM_MIN_GREEN = 4
EMERGING_MIN_GREEN = 2
EMERGING_MAX_RED = 0

VERDICT_CONFIRMED = "confirmed"
VERDICT_EMERGING = "emerging"
VERDICT_FLUSHING = "flushing"

VERDICT_LABELS = {
    VERDICT_CONFIRMED: "确认（右侧）",
    VERDICT_EMERGING: "初现（待确认）",
    VERDICT_FLUSHING: "出清中（左侧）",
}

VERDICT_ADVICE = {
    VERDICT_CONFIRMED: "宽度与情绪同时修复，可按计划分批；单票仍守仓位上限。",
    VERDICT_EMERGING: "有改善但未闭环：只建观察名单，等红灯清零再谈动手。",
    VERDICT_FLUSHING: "指数涨不代表个股止跌：维持底仓，不抄底、不追高。",
}


def build_baseline_text(th: Optional[Dict[str, float]] = None) -> str:
    """按实际阈值生成页面基线说明。

    文案必须和 evaluate() 的判定一致：确认只看「红灯数 = 0 且绿灯数」，
    黄灯不单独阻塞；五项指标各有一绿一黄两条线。历史上这里写死过
    「站上 MA20 >= 30%」当硬门槛，与 18% 的黄灯线冲突，故改为从
    DEFAULT_THRESHOLDS（或调用方传入的覆盖值）现算，避免再次漂移。
    """
    t = {**DEFAULT_THRESHOLDS, **(th or {})}
    return (
        "确认 = 无红灯且至少 %d 项绿灯；初现 = 无红灯且至少 %d 项；"
        "黄灯不阻塞确认。三档线（绿灯 / 黄灯）："
        "跌停 <= %.0f / <= %.0f 家，封板率 >= %.0f%% / >= %.0f%%，"
        "站上 MA20 >= %.0f%% / >= %.0f%%，最高连板 >= %.0f / >= %.0f，"
        "涨跌停比 >= %.1f / >= %.1f；低于黄灯线即红灯。"
        % (
            CONFIRM_MIN_GREEN,
            EMERGING_MIN_GREEN,
            t["limit_down_green"],
            t["limit_down_yellow"],
            t["seal_rate_green"] * 100,
            t["seal_rate_yellow"] * 100,
            t["above_ma20_green"] * 100,
            t["above_ma20_yellow"] * 100,
            t["highest_boards_green"],
            t["highest_boards_yellow"],
            t["updown_ratio_green"],
            t["updown_ratio_yellow"],
        )
    )


BASELINE_TEXT = build_baseline_text()


def _state_lower_better(value: float, green: float, yellow: float) -> str:
    if value <= green:
        return GREEN
    if value <= yellow:
        return YELLOW
    return RED


def _state_higher_better(value: float, green: float, yellow: float) -> str:
    if value >= green:
        return GREEN
    if value >= yellow:
        return YELLOW
    return RED


def _to_float(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _condition(
    key: str,
    label: str,
    value: Optional[float],
    state: Optional[str],
    target: str,
    note: str = "",
    display: str = "",
) -> Dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "value": value,
        "display": display or ("" if value is None else str(value)),
        "state": state,
        "state_label": STATE_LABELS.get(state or "", "无数据"),
        "target": target,
        "note": note,
    }


def evaluate(
    summary: Optional[Dict[str, Any]],
    market: Optional[Dict[str, Any]] = None,
    prev_summary: Optional[Dict[str, Any]] = None,
    thresholds: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """把复盘 summary + 市场宽度聚合成转折信号。

    summary 来自 market_review_service（含 limit_up/broken/limit_down/
    seal_rate/highest_boards），market 来自工作台 _market_snapshot
    （含 above_ma20_ratio），prev_summary 为上一交易日同结构 summary，
    用于给出「跌停环比收窄/扩大」。缺字段的条件标「无数据」，不猜测填充。
    """
    th = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    summary = summary or {}
    market = market or {}

    limit_up = _to_float(summary.get("limit_up"))
    broken = _to_float(summary.get("broken"))
    limit_down = _to_float(summary.get("limit_down"))
    seal_rate = _to_float(summary.get("seal_rate"))
    highest = _to_float(summary.get("highest_boards"))
    above_ma20 = _to_float(market.get("above_ma20_ratio"))

    conditions: List[Dict[str, Any]] = []

    prev_down = _to_float((prev_summary or {}).get("limit_down"))
    down_note = ""
    if limit_down is not None and prev_down is not None:
        delta = limit_down - prev_down
        down_note = "较前日 %+.0f 家" % delta
        if delta < 0:
            down_note += "（收窄）"
        elif delta > 0:
            down_note += "（扩大）"
    conditions.append(
        _condition(
            "limit_down",
            "跌停家数",
            limit_down,
            None
            if limit_down is None
            else _state_lower_better(
                limit_down, th["limit_down_green"], th["limit_down_yellow"]
            ),
            "<= %.0f 家" % th["limit_down_green"],
            down_note,
            "" if limit_down is None else "%.0f 家" % limit_down,
        )
    )

    conditions.append(
        _condition(
            "seal_rate",
            "封板率",
            seal_rate,
            None
            if seal_rate is None
            else _state_higher_better(
                seal_rate, th["seal_rate_green"], th["seal_rate_yellow"]
            ),
            ">= %.0f%%" % (th["seal_rate_green"] * 100),
            ""
            if broken is None or limit_up is None
            else "涨停 %.0f / 炸板 %.0f" % (limit_up, broken),
            "" if seal_rate is None else "%.1f%%" % (seal_rate * 100),
        )
    )

    conditions.append(
        _condition(
            "above_ma20",
            "站上 MA20 占比",
            above_ma20,
            None
            if above_ma20 is None
            else _state_higher_better(
                above_ma20, th["above_ma20_green"], th["above_ma20_yellow"]
            ),
            ">= %.0f%%" % (th["above_ma20_green"] * 100),
            "" if market.get("universe") is None else "样本 %s 只" % market["universe"],
            "" if above_ma20 is None else "%.1f%%" % (above_ma20 * 100),
        )
    )

    conditions.append(
        _condition(
            "highest_boards",
            "最高连板",
            highest,
            None
            if highest is None
            else _state_higher_better(
                highest, th["highest_boards_green"], th["highest_boards_yellow"]
            ),
            ">= %.0f 板" % th["highest_boards_green"],
            "有高位板才说明资金愿意接力",
            "" if highest is None else "%.0f 板" % highest,
        )
    )

    updown = None
    if limit_up is not None and limit_down is not None:
        updown = round(limit_up / max(limit_down, 1.0), 2)
    conditions.append(
        _condition(
            "updown_ratio",
            "涨跌停比",
            updown,
            None
            if updown is None
            else _state_higher_better(
                updown, th["updown_ratio_green"], th["updown_ratio_yellow"]
            ),
            ">= %.1f" % th["updown_ratio_green"],
            "跌停多于涨停即视为情绪未修复",
            "" if updown is None else "%.2f" % updown,
        )
    )

    scored = [c for c in conditions if c["state"]]
    greens = sum(1 for c in scored if c["state"] == GREEN)
    yellows = sum(1 for c in scored if c["state"] == YELLOW)
    reds = sum(1 for c in scored if c["state"] == RED)
    missing = len(conditions) - len(scored)

    if not scored:
        verdict = None
        label = "无数据"
        advice = "缺少复盘或宽度数据，先补数据再判断。"
    elif reds == 0 and greens >= CONFIRM_MIN_GREEN:
        verdict = VERDICT_CONFIRMED
        label = VERDICT_LABELS[verdict]
        advice = VERDICT_ADVICE[verdict]
    elif reds <= EMERGING_MAX_RED and greens >= EMERGING_MIN_GREEN:
        verdict = VERDICT_EMERGING
        label = VERDICT_LABELS[verdict]
        advice = VERDICT_ADVICE[verdict]
    else:
        verdict = VERDICT_FLUSHING
        label = VERDICT_LABELS[verdict]
        advice = VERDICT_ADVICE[verdict]

    red_labels = [c["label"] for c in scored if c["state"] == RED]
    score = round((greens + yellows * 0.5) / len(scored), 3) if scored else None
    evidence = "绿灯 %d / 黄灯 %d / 红灯 %d" % (greens, yellows, reds)
    if red_labels:
        evidence += "；未达标：" + "、".join(red_labels)
    if missing:
        evidence += "；缺数据 %d 项" % missing

    return {
        "status": "ok" if verdict else "pending",
        "verdict": verdict,
        "verdict_label": label,
        "advice": advice,
        "score": score,
        "green": greens,
        "yellow": yellows,
        "red": reds,
        "missing": missing,
        "evidence": evidence,
        "baseline": build_baseline_text(th),
        "conditions": conditions,
        "thresholds": th,
        "previous": {
            "limit_down": prev_down,
            "delta_limit_down": (
                None
                if limit_down is None or prev_down is None
                else limit_down - prev_down
            ),
        },
        "note": "宽度与情绪口径，不替代指数判断；指数站上均线只作旁证，不作触发条件。",
    }
