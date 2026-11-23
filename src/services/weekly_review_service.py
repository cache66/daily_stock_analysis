# -*- coding: utf-8 -*-
"""周总结：把「日频可得」的东西按周聚合——情绪走势、各档账本、名单盈亏、板块、待验证。

与月/季总结的分工（披露频率决定内容，不要混）：
- **周总结**（本模块）：龙虎榜名单、转折信号、板块涨停结构、账本 T+1/T+3 —— 全部日频；
- **月/季总结**：股东户数、机构持仓（十大流通股东）、财务数据 —— 季度披露（3/31、6/30、9/30、12/31），
  月度只能看到「最新一期 vs 上一期」的变化，不能当周度指标用。
"""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.services import turn_signal_context
from src.services import sector_flow_service
from src.services import weekly_market_structure as structure_service
from src.services.replay_stats_service import DEFAULT_DB, collect_samples
from src.services.review_ledger_service import _label_of, _stat

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REVIEW_DIR = PROJECT_ROOT / "data" / "strategy_review" / "lhb"
LHB_CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "lhb"
WATCH_BUCKETS = ("flush_rebound", "big_money_low", "big_money_high")
TOP_MOVERS = 5
TOP_REGULARS = 8

# 分档中文名 + 怎么读（与 scripts/lhb_daily_review.py 的 BUCKET_TITLES/HINTS 同义，
# 周总结只展示短名，避免每日复盘的长标题把表格挤裂）
BUCKET_ORDER = (
    "flush_rebound",
    "big_money_low",
    "big_money_high",
    "distribution",
    "retail",
    "avoid",
    "small",
)
BUCKET_META = {
    "flush_rebound": ("连续跌停后有人接", "跌停砸完后有人接盘，只看次日能不能止跌"),
    "big_money_low": ("有资金玩·位置不高", "千万级净买入且不在高位，相对能看的一类"),
    "big_money_high": ("有资金玩·高位", "钱还在但价格已在高位，只能顺势、不能抄"),
    "distribution": ("大资金在撤", "卖方是千万级席位、净卖明显，多半反弹出货"),
    "retail": ("散户盘", "买盘以散户为主，没有主力承接"),
    "avoid": ("高位放量散户买", "高位 + 高换手 + 散户接盘，典型风险位"),
    "small": ("没痕迹", "只有小钱参与，不构成信号"),
}
# 观察档（值得看）/ 对照组（当反面参照）
BUCKET_WATCH = ("flush_rebound", "big_money_low", "big_money_high")
BUCKET_GUARD = ("distribution", "avoid")


def _bucket_label(bucket: str) -> str:
    return BUCKET_META.get(bucket, (bucket, ""))[0]


def _bucket_hint(bucket: str) -> str:
    return BUCKET_META.get(bucket, (bucket, ""))[1]


def _bucket_watch(buckets: List[Dict[str, Any]], buckets_prev: List[Dict[str, Any]]) -> Dict[str, Any]:
    """把观察档 / 对照组各自加总，给一句能直接读的结论。"""
    prev_counts = {row["bucket"]: row["count"] for row in buckets_prev}
    total = sum(row["count"] for row in buckets)
    watch = sum(row["count"] for row in buckets if row["bucket"] in BUCKET_WATCH)
    guard = sum(row["count"] for row in buckets if row["bucket"] in BUCKET_GUARD)
    return {
        "total": total,
        "total_prev": sum(prev_counts.values()),
        "watch": watch,
        "prev": sum(prev_counts.get(bucket, 0) for bucket in BUCKET_WATCH),
        "guard": guard,
        "guard_prev": sum(prev_counts.get(bucket, 0) for bucket in BUCKET_GUARD),
        "watch_share": round(watch / total * 100, 1) if total else 0.0,
    }


def _trade_dates(db_path: Path, as_of: str, days: int) -> List[str]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT DISTINCT date FROM stock_daily WHERE date <= ? ORDER BY date DESC LIMIT ?",
            (as_of, days),
        ).fetchall()
    finally:
        con.close()
    return [str(row[0])[:10] for row in reversed(rows)]


def _load_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _sentiment(dates: List[str]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for day in dates:
        try:
            turn = turn_signal_context.evaluate_for(day)
        except Exception:  # noqa: BLE001 - 单日缺失不影响整周
            turn = {}
        summary = turn_signal_context.load_review_summary(day) or {}
        rows.append(
            {
                "date": day,
                "verdict": turn.get("verdict"),
                "label": turn.get("verdict_label"),
                "score": turn.get("score"),
                "limit_down": summary.get("limit_down"),
                "limit_up": summary.get("limit_up"),
                "seal_rate": summary.get("seal_rate"),
            }
        )
    return rows


def _is_tradable_board(code: str, name: str = "") -> bool:
    """与日复盘口径一致：剔除科创板/北交所。"""
    if code.startswith(("688", "689", "8", "4", "920")):
        return False
    return "ST" not in (name or "").upper()


def _regular_week(dates: List[str]) -> List[Dict[str, Any]]:
    counts: Dict[str, Dict[str, Any]] = {}
    for day in dates:
        payload = _load_json(LHB_CACHE_DIR / f"events_{day.replace('-', '')}.json") or {}
        seen = {}
        for event in payload.get("events") or []:
            code = str(event.get("code") or "")
            name = str(event.get("name") or "")
            if not code or not _is_tradable_board(code, name):
                continue
            seen[code] = name
        for code, name in seen.items():
            item = counts.setdefault(code, {"code": code, "name": name, "days": 0})
            item["days"] += 1
    return sorted(counts.values(), key=lambda item: (-item["days"], item["code"]))[:TOP_REGULARS]


def _bucket_week(dates: List[str]) -> List[Dict[str, Any]]:
    totals: Dict[str, int] = {}
    for day in dates:
        payload = _load_json(REVIEW_DIR / f"daily_{day.replace('-', '')}.json") or {}
        for row in payload.get("rows") or []:
            bucket = str(row.get("bucket") or "")
            if bucket:
                totals[bucket] = totals.get(bucket, 0) + 1
    ordered = [bucket for bucket in BUCKET_ORDER if bucket in totals]
    ordered += sorted(bucket for bucket in totals if bucket not in BUCKET_ORDER)
    return [
        {
            "bucket": bucket,
            "label": _bucket_label(bucket),
            "hint": _bucket_hint(bucket),
            "count": totals[bucket],
            "per_day": round(totals[bucket] / max(len(dates), 1), 1),
        }
        for bucket in ordered
    ]


def _watch_carry(day: str) -> List[Dict[str, Any]]:
    payload = _load_json(REVIEW_DIR / f"daily_{day.replace('-', '')}.json") or {}
    rows = [
        {"code": row.get("code"), "name": row.get("name"), "bucket": row.get("bucket"),
         "label": _bucket_label(str(row.get("bucket") or "")),
         "change_pct": row.get("change_pct"), "timing": row.get("timing")}
        for row in payload.get("rows") or []
        if row.get("bucket") in WATCH_BUCKETS
    ]
    return rows[:12]


def _ledger_between(samples: List[Dict[str, Any]], days: set) -> List[Dict[str, Any]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for sample in samples:
        if str(sample.get("signal_date")) not in days:
            continue
        grouped.setdefault(str(sample.get("source")), []).append(sample)
    rows: List[Dict[str, Any]] = []
    for source, items in grouped.items():
        ret3 = [float(s["ret3"]) for s in items if s.get("ret3") is not None]
        ret1 = [float(s["ret1"]) for s in items if s.get("ret1") is not None]
        forward = sum(1 for s in items if s.get("sample_kind") == "forward")
        if forward == len(items):
            kind = "前向"
        elif forward == 0:
            kind = "补录"
        else:
            kind = "混合"
        rows.append(
            {
                "source": source,
                "label": _label_of(source),
                "kind": kind,
                "n": len(items),
                "matured": len(ret3),
                "ret1": _stat(ret1),
                "ret3": _stat(ret3),
            }
        )
    rows.sort(key=lambda r: (-r["n"], r["source"]))
    return rows


def _name_map(codes: List[str]) -> Dict[str, str]:
    """code -> 名称；取不到就留空（不阻断）。"""
    if not codes:
        return {}
    try:
        from src.services.profile_card_service import _basic_map

        mapping = _basic_map()
    except Exception:  # noqa: BLE001 - 名称缺失不影响数字
        return {}
    return {
        code: (mapping.get(code) or {}).get("name") or ""
        for code in codes
    }


def _movers(samples: List[Dict[str, Any]], days: set) -> Dict[str, List[Dict[str, Any]]]:
    seen: Dict[tuple, Dict[str, Any]] = {}
    for s in samples:
        if str(s.get("signal_date")) not in days or s.get("ret3") is None:
            continue
        code = str(s["code"])
        if not _is_tradable_board(code):
            continue
        key = (code, str(s["signal_date"]))
        if key in seen:
            continue
        seen[key] = {
            "code": code,
            "date": str(s["signal_date"]),
            "label": _label_of(str(s["source"])),
            "ret3": float(s["ret3"]),
        }
    items = list(seen.values())
    names = _name_map([item["code"] for item in items])
    for item in items:
        item["name"] = names.get(item["code"], "")
    winners = sorted([item for item in items if item["ret3"] > 0], key=lambda i: -i["ret3"])[:TOP_MOVERS]
    losers = sorted([item for item in items if item["ret3"] <= 0], key=lambda i: i["ret3"])[:TOP_MOVERS]
    return {"winners": winners, "losers": losers, "count": len(items)}


def build_weekly(
    as_of: str,
    *,
    days: int = 5,
    db_path: Path = DEFAULT_DB,
    allow_fetch: bool = True,
) -> Dict[str, Any]:
    week = _trade_dates(db_path, as_of, days)
    if not week:
        return {"as_of": as_of, "days": days, "week": [], "empty": True}
    prev_as_of = _trade_dates(db_path, week[0], 1)
    prev_days = set()
    if prev_as_of:
        prev_week = _trade_dates(db_path, _previous_day(db_path, week[0]), days)
        prev_days = set(prev_week)

    samples = collect_samples(db_path, as_of=as_of)
    week_set = set(week)
    sentiment = _sentiment(week)
    verdict_counts: Dict[str, int] = {}
    for item in sentiment:
        key = item.get("label") or item.get("verdict") or "无数据"
        verdict_counts[key] = verdict_counts.get(key, 0) + 1

    try:
        structure = structure_service.build(as_of, days=days, db_path=db_path, allow_fetch=allow_fetch)
    except Exception as exc:  # noqa: BLE001 - 结构模块失败不阻断周总结主体
        logging.getLogger(__name__).warning("[周总结] 结构数据失败：%s", str(exc)[:160])
        structure = {}

    try:
        flow = sector_flow_service.build(as_of, allow_fetch=allow_fetch)
    except Exception as exc:  # noqa: BLE001 - 资金流失败不阻断周总结主体
        logging.getLogger(__name__).warning("[周总结] 板块资金失败：%s", str(exc)[:160])
        flow = {}

    buckets = _bucket_week(week)
    buckets_prev = _bucket_week(sorted(prev_days))

    return {
        "as_of": as_of,
        "days": days,
        "week": week,
        "prev_week": sorted(prev_days),
        "sentiment": sentiment,
        "verdict_counts": verdict_counts,
        "structure": structure,
        "flow": flow,
        "ledger": _ledger_between(samples, week_set),
        "ledger_prev": _ledger_between(samples, prev_days),
        "movers": _movers(samples, week_set),
        "buckets": buckets,
        "buckets_prev": buckets_prev,
        "bucket_watch": _bucket_watch(buckets, buckets_prev),
        "regulars": _regular_week(week),
        "carry": _watch_carry(week[-1]),
        "pending": [
            {"code": str(s["code"]), "date": str(s["signal_date"]), "label": _label_of(str(s["source"]))}
            for s in samples
            if str(s.get("signal_date")) in week_set and s.get("ret3") is None
        ][:20],
    }


def _previous_day(db_path: Path, day: str) -> str:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT DISTINCT date FROM stock_daily WHERE date < ? ORDER BY date DESC LIMIT 1", (day,)
        ).fetchall()
    finally:
        con.close()
    return str(rows[0][0])[:10] if rows else day


def _pct(value: Optional[float], digits: int = 2) -> str:
    return "—" if value is None else f"{value * 100:+.{digits}f}%"


FLOW_TOP_N = 12
WHY_TOP_N = 6


def _yi(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return f"{value:+,.1f}亿"


def _flow_markdown(flow: Dict[str, Any]) -> List[str]:
    """板块大单资金表：周(5日)/两周(10日)/一月(20日) 净额 + 对应涨跌。"""
    ranking = sector_flow_service.rank(flow, top_n=FLOW_TOP_N)
    if not ranking:
        return ["本周板块资金数据不足。"]
    coverage = flow.get("coverage") or {}
    lines = [
        "口径：同花顺 90 个行业（与第五节 tushare 110 细分行业**不是一套**，不合并）；"
        "净额为**主力/大单净额**（亿元，正=净流入），窗口为 3/5/10/20 个交易日；"
        "「3周」没有对应资金窗口，用 15 日涨跌（板块指数）代替。"
        f"本次可用窗口：{'、'.join(coverage.get('windows') or [])}。",
        "",
        "| 板块 | 5日涨跌 | 15日涨跌 | 3日净额 | 5日净额 | 10日净额 | 20日净额 | 成交额(亿) | 领涨股 | 结论 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |",
    ]
    seen: set = set()
    for title, rows in (("净流入前 12", ranking["inflow"]), ("净流出前 12", ranking["outflow"])):
        lines.append(f"**{title}**")
        for row in rows:
            if row["industry"] in seen:
                continue
            seen.add(row["industry"])
            lines.append(
                "| {name} | {chg5} | {chg15} | {n3} | {n5} | {n10} | {n20} | {amt} | {leader} | {verdict} |".format(
                    name=row["industry"],
                    chg5=_pct(row.get("chg_5d")),
                    chg15=_pct(row.get("chg_15d")),
                    n3=_yi(row.get("net_3d")),
                    n5=_yi(row.get("net_5d")),
                    n10=_yi(row.get("net_10d")),
                    n20=_yi(row.get("net_20d")),
                    amt=f"{row['amount_yi']:.0f}" if row.get("amount_yi") is not None else "—",
                    leader=row.get("leader") or "—",
                    verdict=row.get("verdict") or "—",
                )
            )
        lines.append("")
    return lines


def _why_markdown(flow: Dict[str, Any], *, direction: str) -> List[str]:
    """涨得好 / 跌得厉害的板块逐条归因：资金事实 + 领涨股 + 消息面。"""
    ranking = sector_flow_service.rank(flow, top_n=WHY_TOP_N)
    rows = ranking.get("gainers" if direction == "up" else "losers") or []
    if not rows:
        return ["没有可归因的板块。"]
    lines: List[str] = []
    if direction == "up" and all((row.get("chg_5d") or 0) <= 0 for row in rows):
        up_count = sum(1 for row in flow.get("sectors") or [] if (row.get("chg_5d") or 0) > 0)
        lines.append(
            f"> 本周 90 个行业里只有 {up_count} 个上涨，所以这里列的「涨得好」其实是**跌得少**，"
            "不要当成主线。"
        )
        lines.append("")
    for index, row in enumerate(rows, start=1):
        net5 = row.get("net_5d")
        net10 = row.get("net_10d")
        net20 = row.get("net_20d")
        facts = []
        if row.get("chg_5d") is not None:
            facts.append(f"5日 {_pct(row['chg_5d'])}")
        if row.get("chg_15d") is not None:
            facts.append(f"15日 {_pct(row['chg_15d'])}")
        if row.get("amount_trend") is not None:
            facts.append(f"成交额环比 {row['amount_trend'] * 100:+.0f}%")
        lines.append(f"**{index}. {row['industry']}**：{' ｜ '.join(facts)}")
        lines.append("")
        lines.append(
            "   - 资金：5日 {n5}，10日 {n10}，20日 {n20}".format(
                n5=_yi(net5), n10=_yi(net10), n20=_yi(net20)
            )
        )
        if row.get("leader"):
            leader_chg = row.get("leader_chg")
            leader_text = f"{row['leader']}" + (
                f" {leader_chg * 100:+.2f}%" if leader_chg is not None else ""
            )
            label = "领涨股" if direction == "up" else "板块内最抗跌"
            lines.append(f"   - {label}：{leader_text}")
        up, down = row.get("up"), row.get("down")
        if up is not None and down is not None:
            lines.append(f"   - 涨跌家数：{int(up)} 涨 / {int(down)} 跌")
        news = row.get("news") or []
        if news:
            joined = "；".join(f"{item['title']}（{item['time'][5:16]}）" for item in news[:2])
            lines.append(f"   - 消息面：{joined}")
        else:
            lines.append(
                "   - 消息面：近 10 日没有与该板块相关的可用新闻，只能看资金与涨跌家数（不编原因）"
            )
        lines.append("")
    return lines


def render_markdown(payload: Dict[str, Any]) -> str:
    lines: List[str] = []
    week = payload.get("week") or []
    if not week:
        return f"# 周总结（截至 {payload['as_of']}）\n\n本周没有交易日数据。\n"
    lines.append(f"# 周总结 {week[0]} ~ {week[-1]}（{len(week)} 个交易日）")
    lines.append("")

    counts = payload.get("verdict_counts") or {}
    lines.append("## 一、这一周处在什么阶段")
    lines.append("")
    lines.append("| 日期 | 阶段 | 得分 | 跌停 | 涨停 | 封板率 |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: |")
    for item in payload["sentiment"]:
        seal = item.get("seal_rate")
        lines.append(
            "| {d} | {v} | {s} | {ld} | {lu} | {seal} |".format(
                d=item["date"][5:],
                v=item.get("label") or "无数据",
                s="—" if item.get("score") is None else f"{item['score']:.2f}",
                ld=item.get("limit_down") if item.get("limit_down") is not None else "—",
                lu=item.get("limit_up") if item.get("limit_up") is not None else "—",
                seal="—" if seal is None else f"{float(seal) * 100:.0f}%",
            )
        )
    lines.append("")
    lines.append("本周阶段分布：" + "、".join(f"{k} {v} 天" for k, v in sorted(counts.items(), key=lambda x: -x[1])))
    lines.append("")

    def _ledger_table(rows: List[Dict[str, Any]], title: str) -> None:
        lines.append(f"### {title}")
        lines.append("")
        if not rows:
            lines.append("本周没有到期的前向样本。")
            lines.append("")
            return
        lines.append("| 来源 | 口径 | 样本 | 已到期 | T+1 | T+3 | T+3 胜率 |")
        lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: |")
        for row in rows:
            lines.append(
                "| {label} | {kind} | {n} | {m} | {r1} | {r3} | {win} |".format(
                    label=row["label"],
                    kind=row.get("kind") or "—",
                    n=row["n"],
                    m=row["matured"],
                    r1=_pct((row.get("ret1") or {}).get("mean")),
                    r3=_pct((row.get("ret3") or {}).get("mean")),
                    win=_pct((row.get("ret3") or {}).get("win"), 0),
                )
            )
        lines.append("")

    buckets = payload.get("buckets") or []
    if buckets:
        lines.append("本周名单量（这是每日复盘「保留下来」的票按分档累加，同一只票多天上榜会重复计数；"
                     "已剔除科创板/北交所/ST，席位 <1000 万的不进名单）：")
        lines.append("")
        prev_counts = {row["bucket"]: row["count"] for row in payload.get("buckets_prev") or []}
        lines.append("| 分档 | 本周 | 日均 | 上周 | 环比 | 怎么读 |")
        lines.append("| --- | ---: | ---: | ---: | ---: | --- |")
        for item in buckets:
            prev = prev_counts.get(item["bucket"])
            if prev is None:
                delta = "—"
            else:
                diff = item["count"] - prev
                delta = f"{diff:+d}"
            lines.append(
                "| {label} | {count} | {per_day} | {prev} | {delta} | {hint} |".format(
                    label=item.get("label") or item["bucket"],
                    count=item["count"],
                    per_day=item["per_day"],
                    prev="—" if prev is None else prev,
                    delta=delta,
                    hint=item.get("hint") or "",
                )
            )
        lines.append("")
        watch = payload.get("bucket_watch") or {}
        if watch:
            lines.append(
                "一句话：观察档（割肉后接 + 有钱低位 + 有钱高位）{w} 只·次，占 {wp}（上周 {wv}）；"
                "对照档（在撤 + 高位散户买）{g} 只·次（上周 {gv}）。".format(
                    w=watch.get("watch"),
                    wp=f"{watch.get('watch_share'):.0f}%",
                    wv=watch.get("prev"),
                    g=watch.get("guard"),
                    gv=watch.get("guard_prev"),
                )
            )
            lines.append("")
        if any(item["bucket"] == "distribution" and not prev_counts.get("distribution")
               for item in buckets):
            lines.append(
                "> 「大资金在撤」需要卖出侧席位数据，历史日期可能没有；环比为空是数据口径变化，"
                "不等于上周没人在撤。"
            )
            lines.append("")

    lines.append("## 二、板块大单资金（周 / 两周 / 一月）")
    lines.append("")
    flow = payload.get("flow") or {}
    if flow.get("sectors"):
        lines.extend(_flow_markdown(flow))
    else:
        lines.append("本周板块资金数据缺失（同花顺接口不可用或用 --no-fetch 跳过）。")
    lines.append("")

    lines.append("## 三、这周涨得好的板块，为什么")
    lines.append("")
    if flow.get("sectors"):
        lines.extend(_why_markdown(flow, direction="up"))
    else:
        lines.append("缺资金数据，无法归因。")
    lines.append("")

    lines.append("## 四、这周跌得厉害的板块，为什么")
    lines.append("")
    if flow.get("sectors"):
        lines.extend(_why_markdown(flow, direction="down"))
    else:
        lines.append("缺资金数据，无法归因。")
    lines.append("")

    lines.append("## 五、风格与抱团（个股口径）")
    lines.append("")
    structure = payload.get("structure") or {}
    if structure:
        lines.append(
            structure_service.render_markdown(
                structure, title="本周结构", level=3, with_tags=False
            )
        )
    else:
        lines.append("本周结构数据缺失（日线不足或行业映射缺失）。")
    lines.append("")

    lines.append("## 六、账本（本周 vs 上周）")
    lines.append("")
    _ledger_table(payload.get("ledger") or [], "本周")
    _ledger_table(payload.get("ledger_prev") or [], "上周（对照）")

    movers = payload.get("movers") or {}
    lines.append("## 七、本周名单谁赚谁亏（T+3）")
    lines.append("")
    if not movers.get("count"):
        lines.append("本周没有到期样本。")
        lines.append("")
    else:
        lines.append(f"到期样本 {movers['count']} 条。")
        lines.append("")
        lines.append("| 方向 | 代码 | 名称 | 上榜日 | 分档 | T+3 |")
        lines.append("| --- | --- | --- | --- | --- | ---: |")
        for item in movers.get("winners") or []:
            lines.append(
                f"| 赚 | {item['code']} | {item.get('name') or '—'} | {item['date'][5:]} | "
                f"{item['label']} | {_pct(item['ret3'])} |"
            )
        for item in movers.get("losers") or []:
            lines.append(
                f"| 亏 | {item['code']} | {item.get('name') or '—'} | {item['date'][5:]} | "
                f"{item['label']} | {_pct(item['ret3'])} |"
            )
        lines.append("")

    if payload.get("regulars"):
        lines.append("## 八、下周观察（常客 / 未到期 / 过周末）")
        lines.append("")
        lines.append("### 本周常客（上榜天数）")
        lines.append("")
        lines.append("| 代码 | 名称 | 上榜天数 |")
        lines.append("| --- | --- | ---: |")
        for item in payload["regulars"]:
            lines.append(f"| {item['code']} | {item['name']} | {item['days']} |")
        lines.append("")

    pending = payload.get("pending") or []
    lines.append("### 还没到期（下周初核对）")
    lines.append("")
    if pending:
        lines.append("| 代码 | 上榜日 | 分档 |")
        lines.append("| --- | --- | --- |")
        for item in pending[:10]:
            lines.append(f"| {item['code']} | {item['date'][5:]} | {item['label']} |")
        lines.append(f"\n共 {len(pending)} 条（最多展示 10 条）。")
    else:
        lines.append("本周样本已全部到期。")
    lines.append("")

    carry = payload.get("carry") or []
    if carry:
        lines.append("### 带着过周末的观察名单（最后一日）")
        lines.append("")
        lines.append("| 代码 | 名称 | 分档 | 当日涨跌 | 时机 |")
        lines.append("| --- | --- | --- | ---: | --- |")
        for item in carry:
            pct = item.get("change_pct")
            lines.append(
                "| {code} | {name} | {bucket} | {pct} | {timing} |".format(
                    code=item.get("code"),
                    name=item.get("name") or "",
                    bucket=item.get("label") or item.get("bucket"),
                    pct="—" if pct is None else f"{float(pct):+.2f}%",
                    timing=item.get("timing") or "—",
                )
            )
        lines.append("")
    return "\n".join(lines)
