#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""政策密度 + 政策关心股票（本机快讯缓存版）。

用户口径（2026-12-09）：
- 一般政策越多，市场再次下跌的幅度可能越小（托底概率上升）；
- 但要知道政策到底在关心哪些板块、哪些股票；
- 不预测点位，只把「政策密度、方向、个股线索」整理成一份可复核的报告。

数据来源：
- ``data/cache/news_flash/flash_<YYYYMMDD>.json``：本机实时快讯缓存，每条已带
  LLM 评估（category / strength / sectors / stocks / thesis）；
- 政策口径 = LLM 分类为「政策」的快讯 + 央行/货币政策类「资金面」补充；
- 同一政策常被拆成多条快讯（如五部门乳业意见被拆成 8 条），用
  ``market_event_service._identity`` 按政策事件去重，避免密度虚高。

输出：
- ``data/policy/policy_density_<end_date>.md``
- ``data/policy/policy_density_<end_date>.json``
- ``data/policy/policy_events_<end_date>.csv``

用法：
    ./.venv-linux/bin/python scripts/policy_density_scan.py
    ./.venv-linux/bin/python scripts/policy_density_scan.py --days 13 --top 20
    ./.venv-linux/bin/python scripts/policy_density_scan.py --date 20261208 --days 7
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services.market_event_service import _identity  # noqa: E402
from src.services.news_flash_service import normalize_title  # noqa: E402
from src.services.news_quality import classify  # noqa: E402

FLASH_DIR = PROJECT_ROOT / "data" / "cache" / "news_flash"
OUT_DIR = PROJECT_ROOT / "data" / "policy"
WATCH_GROUPS_PATH = PROJECT_ROOT / "config" / "stock_watch_groups.json"

# 中央/部委名称：长的放前面，避免「发改委」抢先匹配「国家发改委」。
INSTITUTIONS: Tuple[Tuple[str, int], ...] = (
    ("中共中央", 3),
    ("国务院办公厅", 3),
    ("国务院", 3),
    ("国常会", 3),
    ("中央办公厅", 3),
    ("中办", 3),
    ("国办", 3),
    ("国家发展改革委", 2),
    ("国家发改委", 2),
    ("发改委", 2),
    ("工业和信息化部", 2),
    ("工信部", 2),
    ("财政部", 2),
    ("中国人民银行", 2),
    ("人民银行", 2),
    ("央行", 2),
    ("中国证监会", 2),
    ("证监会", 2),
    ("商务部", 2),
    ("海关总署", 2),
    ("国家能源局", 2),
    ("能源局", 2),
    ("教育部", 2),
    ("科技部", 2),
    ("国家数据局", 2),
    ("市场监管总局", 2),
    ("国家卫健委", 2),
    ("卫健委", 2),
    ("住建部", 2),
    ("交通运输部", 2),
    ("交通部", 2),
    ("农业农村部", 2),
    ("网信办", 2),
    ("国资委", 2),
)

POLICY_TOOLS = (
    "降准", "降息", "LPR", "专项债", "补贴", "试点", "规划", "意见", "办法",
    "条例", "新规", "集采", "出口管制", "关税", "免签", "数据要素", "人工智能",
    "机器人", "半导体", "新能源", "生育", "消费", "地产", "化债", "并购重组",
    "中长期资金", "回购", "增持", "分红", "市值管理",
)

# 资金面补充：只有带明确货币政策动作的才并入政策口径，逆回购等日常操作不算。
MONETARY_WORDS = ("降准", "降息", "LPR", "货币政策", "流动性", "中长期资金", "两项工具")
LOW_VALUE_WORDS = ("逆回购", "正回购", "公开市场操作", "MLF", "中期借贷便利")
GENERIC_SECTORS = {"A股大盘", "A股", "大盘", "市场", "全市场"}

INSTITUTION_ALIASES = {
    "中国证监会": "证监会",
    "工业和信息化部": "工信部",
    "国家发展改革委": "发改委",
    "国家发改委": "发改委",
    "中国人民银行": "央行",
    "人民银行": "央行",
    "中央办公厅": "中办",
    "国务院办公厅": "国办",
    "国家卫健委": "卫健委",
    "交通运输部": "交通部",
}

NEGATIVE_WORDS = (
    "立案", "处罚", "调查", "收紧", "限制", "禁止", "出口管制", "加征", "反倾销",
    "退市", "暂停", "取消", "下调", "约谈", "整治", "打击", "风险提示",
)
POSITIVE_WORDS = (
    "支持", "鼓励", "补贴", "试点", "规划", "意见", "办法", "条例", "降准", "降息",
    "专项债", "扩容", "放开", "减免", "退税", "免税", "并购重组", "稳定", "稳市",
    "中长期资金", "入市", "增持", "回购", "分红", "市值管理",
)


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="政策密度 + 政策关心股票（本机快讯缓存版）")
    parser.add_argument("--days", type=int, default=10, help="统计最近 N 天（默认 10）")
    parser.add_argument("--date", help="截止日 YYYYMMDD；缺省取缓存里最新一天")
    parser.add_argument("--min-strength", type=int, default=3, help="重点政策的力度门槛（默认 3）")
    parser.add_argument("--top", type=int, default=15, help="板块/个股榜单条数（默认 15）")
    parser.add_argument(
        "--trend-window",
        type=int,
        default=3,
        help="近 N 天 vs 前 N 天做密度环比（默认 3）",
    )
    return parser.parse_args(argv)


def _file_day(path: str) -> Optional[str]:
    match = re.search(r"flash_(\d{8})\.json$", path)
    if not match:
        return None
    return f"{match.group(1)[:4]}-{match.group(1)[4:6]}-{match.group(1)[6:]}"


def _load_flash_items(end_day: str, days: int) -> Tuple[List[Dict[str, Any]], List[str]]:
    start_day = (
        datetime.strptime(end_day, "%Y-%m-%d").date() - timedelta(days=max(1, days) - 1)
    ).isoformat()
    loaded: List[Dict[str, Any]] = []
    coverage: List[str] = []
    for path in sorted(glob.glob(str(FLASH_DIR / "flash_*.json"))):
        day = _file_day(path)
        if day is None or day < start_day or day > end_day:
            continue
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        items = payload.get("items")
        if not isinstance(items, list):
            continue
        coverage.append(day)
        for item in items:
            if not isinstance(item, dict) or not item.get("title"):
                continue
            row = dict(item)
            row["_day"] = day
            loaded.append(row)
    return loaded, coverage


def _item_text(item: Dict[str, Any]) -> str:
    return f"{item.get('title') or ''} {item.get('summary') or ''}".strip()


def _evaluation(item: Dict[str, Any]) -> Dict[str, Any]:
    value = item.get("evaluation")
    return value if isinstance(value, dict) else {}


def _strength(item: Dict[str, Any]) -> int:
    try:
        value = int(float(_evaluation(item).get("strength") or 0))
    except (TypeError, ValueError):
        return 0
    return min(5, max(0, value))


def _is_policy(item: Dict[str, Any]) -> bool:
    text = _item_text(item)
    evaluation = _evaluation(item)
    category = str(evaluation.get("category") or "").strip()
    if category == "政策":
        return True
    if category == "资金面" and _strength(item) >= 3:
        return any(word in text for word in MONETARY_WORDS) and not any(
            word in text for word in LOW_VALUE_WORDS
        )
    # 没有 LLM 评估的兜底：规则判定为政策且带部委/政策工具
    if not evaluation and classify(item.get("title"), item.get("summary"))["category"] == "policy":
        return True
    return False


def _institutions(text: str) -> List[str]:
    found: List[str] = []
    spans: List[Tuple[int, int]] = []
    for name, _level in INSTITUTIONS:
        start = text.find(name)
        if start < 0:
            continue
        end = start + len(name)
        # 长名称已经覆盖的区间不再重复计入（如「国务院办公厅」不再加「国务院」）
        if any(left <= start and end <= right for left, right in spans):
            continue
        spans.append((start, end))
        canonical = INSTITUTION_ALIASES.get(name, name)
        if canonical not in found:
            found.append(canonical)
    return found


def _institution_level(text: str) -> int:
    levels = [level for name, level in INSTITUTIONS if name in text]
    return max(levels) if levels else 0


def _tone(text: str) -> str:
    if any(word in text for word in NEGATIVE_WORDS):
        return "偏利空/监管"
    if any(word in text for word in POSITIVE_WORDS):
        return "偏利好"
    return "中性"


def _event_key(item: Dict[str, Any]) -> str:
    try:
        return _identity(item, "policy")[0]
    except Exception:
        return f"headline:{normalize_title(item.get('title'))}"


def _dedupe_events(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """同一政策的多条快讯合并成一个事件，力度取最大，板块/个股取并集。"""
    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for item in items:
        groups[_event_key(item)].append(item)

    events: List[Dict[str, Any]] = []
    for key, rows in groups.items():
        # 代表条目：力度最高、标题最长的那条
        rows.sort(key=lambda row: (_strength(row), len(str(row.get("title") or ""))), reverse=True)
        head = rows[0]
        text = " ".join(_item_text(row) for row in rows)
        sectors: List[str] = []
        stocks: Dict[str, Dict[str, Any]] = {}
        institutions: List[str] = []
        keywords: List[str] = []
        for row in rows:
            evaluation = _evaluation(row)
            for name in evaluation.get("sectors") or []:
                value = str(name or "").strip()
                if value and value not in GENERIC_SECTORS and value not in sectors:
                    sectors.append(value)
            for stock in evaluation.get("stocks") or []:
                if not isinstance(stock, dict):
                    continue
                code = str(stock.get("code") or "")
                if not re.fullmatch(r"[036]\d{5}", code):
                    continue
                entry = stocks.setdefault(
                    code,
                    {"code": code, "name": str(stock.get("name") or code), "reasons": []},
                )
                reason = str(stock.get("reason") or "").strip()
                if reason and reason not in entry["reasons"]:
                    entry["reasons"].append(reason)
            for name in _institutions(_item_text(row)):
                if name not in institutions:
                    institutions.append(name)
            for word in POLICY_TOOLS:
                if word in _item_text(row) and word not in keywords:
                    keywords.append(word)

        # 事件日取最早出现日，避免同一政策跨日重复计入密度
        first_day = min(str(row["_day"]) for row in rows)
        events.append(
            {
                "event_key": key,
                "day": first_day,
                "title": str(head.get("title") or ""),
                "strength": max(_strength(row) for row in rows),
                "important": any(bool(_evaluation(row).get("important")) for row in rows)
                or max(_strength(row) for row in rows) >= 3,
                "tone": _tone(text),
                "level": max(_institution_level(_item_text(row)) for row in rows),
                "institutions": institutions,
                "keywords": keywords,
                "sectors": sectors[:8],
                "stocks": list(stocks.values()),
                "url": str(head.get("url") or ""),
                "raw_count": len(rows),
            }
        )
    events.sort(key=lambda event: (event["day"], -event["strength"], event["title"]))
    return events


def _load_watch_groups() -> Dict[str, List[str]]:
    if not WATCH_GROUPS_PATH.is_file():
        return {}
    try:
        payload = json.loads(WATCH_GROUPS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    mapping: Dict[str, List[str]] = defaultdict(list)
    for name, group in (payload.get("groups") or {}).items():
        label = str((group or {}).get("label") or name)
        for stock in (group or {}).get("stocks") or []:
            code = str((stock or {}).get("code") or "")
            if code:
                mapping[code].append(label)
    return dict(mapping)


def _daily_table(events: List[Dict[str, Any]], coverage: List[str]) -> List[Dict[str, Any]]:
    by_day: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for event in events:
        by_day[event["day"]].append(event)
    rows: List[Dict[str, Any]] = []
    for day in coverage:
        day_events = by_day.get(day, [])
        rows.append(
            {
                "day": day,
                "events": len(day_events),
                "important": sum(1 for event in day_events if event["strength"] >= 3),
                "central": sum(1 for event in day_events if event["level"] >= 3),
                "sectors": len({name for event in day_events for name in event["sectors"]}),
            }
        )
    return rows


def _aggregate_sectors(events: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    stats: Dict[str, Dict[str, Any]] = {}
    for event in events:
        for name in event["sectors"]:
            row = stats.setdefault(
                name,
                {"name": name, "count": 0, "strength_sum": 0, "max_strength": 0, "titles": [], "stocks": set()},
            )
            row["count"] += 1
            row["strength_sum"] += event["strength"]
            row["max_strength"] = max(row["max_strength"], event["strength"])
            if event["title"] and event["title"] not in row["titles"]:
                row["titles"].append(event["title"])
            for stock in event["stocks"]:
                row["stocks"].add(f"{stock['code']} {stock['name']}")
    rows = list(stats.values())
    for row in rows:
        row["titles"] = row["titles"][:3]
        row["stocks"] = sorted(row["stocks"])[:8]
    rows.sort(key=lambda row: (-row["strength_sum"], -row["count"], row["name"]))
    return rows


def _stock_tone(event: Dict[str, Any], stock: Dict[str, Any]) -> str:
    """个股方向只认「标题点名该股」的监管/利空；不把同板块监管新闻算到它头上。"""
    title = str(event.get("title") or "")
    name = str(stock.get("name") or "")
    if name and name in title and any(word in title for word in NEGATIVE_WORDS):
        return "监管/利空"
    if event.get("tone") == "偏利好":
        return "偏利好"
    return "中性"


def _aggregate_stocks(
    events: Iterable[Dict[str, Any]],
    watch_groups: Dict[str, List[str]],
) -> List[Dict[str, Any]]:
    stats: Dict[str, Dict[str, Any]] = {}
    for event in events:
        for stock in event["stocks"]:
            code = stock["code"]
            row = stats.setdefault(
                code,
                {
                    "code": code,
                    "name": stock["name"],
                    "count": 0,
                    "strength_sum": 0,
                    "max_strength": 0,
                    "sectors": set(),
                    "reasons": [],
                    "tones": set(),
                    "titles": [],
                    "groups": watch_groups.get(code, []),
                },
            )
            row["count"] += 1
            row["strength_sum"] += event["strength"]
            row["max_strength"] = max(row["max_strength"], event["strength"])
            row["sectors"].update(event["sectors"])
            row["tones"].add(_stock_tone(event, stock))
            for reason in stock["reasons"]:
                if reason and reason not in row["reasons"]:
                    row["reasons"].append(reason)
            if event["title"] and event["title"] not in row["titles"]:
                row["titles"].append(event["title"])
    rows = list(stats.values())
    for row in rows:
        row["sectors"] = sorted(row["sectors"])[:5]
        row["reasons"] = row["reasons"][:3]
        row["titles"] = row["titles"][:2]
        tones = row.pop("tones", set())
        if "监管/利空" in tones:
            row["tone"] = "含监管/利空"
        elif "偏利好" in tones:
            row["tone"] = "偏利好"
        else:
            row["tone"] = "中性"
    rows.sort(key=lambda row: (-row["strength_sum"], -row["count"], row["code"]))
    return rows


def _aggregate_institutions(events: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    counts = Counter()
    levels: Dict[str, int] = {}
    for event in events:
        for name in event["institutions"]:
            counts[name] += 1
            levels[name] = max(levels.get(name, 0), event["level"])
    return [
        {"name": name, "count": count, "level": levels.get(name, 0)}
        for name, count in counts.most_common()
    ]


def _aggregate_keywords(events: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    counts = Counter()
    for event in events:
        for word in event["keywords"]:
            counts[word] += 1
    return [{"word": word, "count": count} for word, count in counts.most_common()]


def _support_label(important_per_day: float, central_count: int, sector_count: int) -> str:
    if important_per_day >= 8 and central_count >= 2 and sector_count >= 8:
        return "强"
    if important_per_day >= 6 and central_count >= 1:
        return "中偏强"
    if important_per_day >= 3 or central_count >= 1:
        return "中"
    return "弱"


def _fmt(value: Any, nd: int = 2) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{nd}f}"
    return str(value)


def _render_markdown(payload: Dict[str, Any], args: argparse.Namespace) -> str:
    summary = payload["summary"]
    lines: List[str] = []
    lines.append(f"# 政策密度与政策关心股票（{payload['start_day']} ~ {payload['end_day']}）")
    lines.append("")
    lines.append(
        "> 数据：本机 `news_flash` 缓存 "
        f"{len(payload['coverage'])} 天、{payload['raw_count']} 条快讯；"
        "按 LLM 评估的「政策」类 + 央行资金面补充，并按政策事件去重。"
    )
    lines.append(
        "> 口径：政策密度高只代表「托底概率上升、尾部风险下降」，"
        "不代表指数不会跌；政策底≠市场底。个股为 LLM 关联线索，待核。"
    )
    lines.append("")

    lines.append("## 1. 政策密度")
    lines.append("")
    lines.append(
        f"- 去重后政策事件 **{summary['events']}** 个；"
        f"其中重点政策（力度 ≥{args.min_strength}）**{summary['important']}** 个，"
        f"中央/国常会级 **{summary['central']}** 个"
    )
    lines.append(
        f"- 日均重点政策 **{_fmt(summary['important_per_day'], 1)}** 条/日；"
        f"覆盖方向 **{summary['sector_count']}** 个（其中 ≥2 次提及的 "
        f"**{summary['major_sector_count']}** 个）、个股 **{summary['stock_count']}** 只"
    )
    lines.append(
        f"- 前 {args.trend_window} 天 → 近 {args.trend_window} 天：重点政策日均 "
        f"{_fmt(summary['prior_per_day'], 1)} → {_fmt(summary['recent_per_day'], 1)}，"
        f"环比 **{summary['trend_pct']:+.1f}%**（按缓存日，含周末，仅作方向参考）"
    )
    lines.append(
        "- 托底强度（粗口径：重点 ≥8 条/日 + 中央级 ≥2 + 主要方向 ≥8 = 强；"
        "≥6 条/日且中央级 ≥1 = 中偏强；≥3 条/日或中央级 ≥1 = 中）"
        f" → **{summary['support_label']}**"
    )
    lines.append("")
    lines.append("| 日期 | 政策事件 | 重点政策 | 中央级 | 覆盖方向 |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for row in payload["daily"]:
        lines.append(
            f"| {row['day']} | {row['events']} | {row['important']} | "
            f"{row['central']} | {row['sectors']} |"
        )
    lines.append("")

    lines.append("## 2. 部委与高频关键词")
    lines.append("")
    institutions = "、".join(
        f"{row['name']} {row['count']}" for row in payload["institutions"][:10]
    )
    keywords = "、".join(
        f"{row['word']} {row['count']}" for row in payload["keywords"][:12]
    )
    lines.append(f"- 部委/机构：{institutions or '无'}")
    lines.append(f"- 高频关键词：{keywords or '无'}")
    lines.append("")

    lines.append(f"## 3. 政策关心的方向（前 {args.top}，LLM 细分）")
    lines.append("")
    lines.append("| 板块 | 事件数 | 强度合计 | 最高力度 | 代表政策 |")
    lines.append("| --- | ---: | ---: | ---: | --- |")
    for row in payload["sectors"][: args.top]:
        title = (row["titles"] or [""])[0]
        lines.append(
            f"| {row['name']} | {row['count']} | {row['strength_sum']} | "
            f"{row['max_strength']} | {title[:60]} |"
        )
    lines.append("")

    lines.append(f"## 4. 政策关心的股票（前 {args.top}，线索待核）")
    lines.append("")
    lines.append(
        "| 代码 | 名称 | 事件数 | 强度合计 | 方向 | 关联板块 | 理由 | 自选分组 |"
    )
    lines.append("| --- | --- | ---: | ---: | --- | --- | --- | --- |")
    for row in payload["stocks"][: args.top]:
        groups = "、".join(row["groups"]) if row["groups"] else "-"
        lines.append(
            f"| {row['code']} | {row['name']} | {row['count']} | {row['strength_sum']} | "
            f"{row['tone']} | {'、'.join(row['sectors'])} | "
            f"{'；'.join(row['reasons']) or '-'} | {groups} |"
        )
    lines.append("")

    lines.append("## 5. 怎么用")
    lines.append("")
    lines.append(
        "- **政策多 → 下跌幅度通常被压缩**，但前提是政策带来增量资金或盈利改善；"
        "如果只是表态、没有真金白银，市场仍可能按自身趋势走。"
    )
    lines.append(
        "- 看三个确认：① 是否有中央级/跨部委的正式文件；② 是否有资金工具"
        "（降准降息、专项债、中长期资金、回购增持再贷款）；③ 板块是否有成交额和"
        "涨停家数配合。"
    )
    lines.append(
        "- 政策密度是「托底温度」，不是「买入信号」；高位时它更多意味着"
        "**跌幅有限、结构分化**，而不是所有股票都安全。"
    )
    lines.append(
        "- 历史经验：2015-2016 救市、2018Q4 纾困、2022 稳增长都出现过政策密集，"
        "但政策底通常早于市场底 1-3 个月；2024-09 是政策与资金共振、反转最快的一次。"
        "所以「政策多 → 跌幅小」成立的概率较高，但不能排除最后一跌。"
    )
    lines.append("")
    return "\n".join(lines)


def _write_outputs(
    payload: Dict[str, Any],
    events: List[Dict[str, Any]],
    markdown: str,
) -> Tuple[Path, Path, Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    end_day = payload["end_day"].replace("-", "")
    json_path = OUT_DIR / f"policy_density_{end_day}.json"
    md_path = OUT_DIR / f"policy_density_{end_day}.md"
    csv_path = OUT_DIR / f"policy_events_{end_day}.csv"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(markdown, encoding="utf-8")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "day", "title", "strength", "tone", "institutions", "sectors",
                "stocks", "url", "raw_count",
            ],
        )
        writer.writeheader()
        for event in events:
            writer.writerow(
                {
                    "day": event["day"],
                    "title": event["title"],
                    "strength": event["strength"],
                    "tone": event["tone"],
                    "institutions": "、".join(event["institutions"]),
                    "sectors": "、".join(event["sectors"]),
                    "stocks": "、".join(
                        f"{stock['code']} {stock['name']}" for stock in event["stocks"]
                    ),
                    "url": event["url"],
                    "raw_count": event["raw_count"],
                }
            )
    return md_path, json_path, csv_path


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    if not FLASH_DIR.is_dir():
        print(f"快讯缓存目录不存在：{FLASH_DIR}")
        return 2
    days = sorted(
        day for day in (_file_day(path) for path in glob.glob(str(FLASH_DIR / "flash_*.json"))) if day
    )
    if not days:
        print(f"没有找到 flash_*.json：{FLASH_DIR}")
        return 2
    end_day = args.date or days[-1]
    try:
        end_day = datetime.strptime(end_day.replace("-", ""), "%Y%m%d").date().isoformat()
    except ValueError:
        print(f"日期格式无效：{args.date}")
        return 2
    if end_day not in days:
        print(f"截止日 {end_day} 没有快讯缓存；可用范围 {days[0]} ~ {days[-1]}")
        return 2

    raw_items, coverage = _load_flash_items(end_day, args.days)
    policy_items = [item for item in raw_items if _is_policy(item)]
    events = _dedupe_events(policy_items)
    important_events = [event for event in events if event["strength"] >= args.min_strength]

    daily = _daily_table(events, coverage)
    institutions = _aggregate_institutions(events)
    keywords = _aggregate_keywords(events)
    sectors = _aggregate_sectors(events)
    stocks = _aggregate_stocks(events, _load_watch_groups())

    important_per_day = len(important_events) / max(1, len(coverage))
    central_count = sum(1 for event in important_events if event["level"] >= 3)
    major_sectors = [row for row in sectors if row["count"] >= 2]
    sector_count = len({name for event in important_events for name in event["sectors"]})
    major_sector_count = len(major_sectors)

    window = max(1, args.trend_window)
    recent_days = set(coverage[-window:])
    prior_days = set(coverage[-2 * window : -window]) if len(coverage) >= 2 * window else set()
    recent_events = [event for event in important_events if event["day"] in recent_days]
    prior_events = [event for event in important_events if event["day"] in prior_days]
    recent_per_day = len(recent_events) / max(1, len(recent_days))
    prior_per_day = len(prior_events) / max(1, len(prior_days)) if prior_days else 0.0
    trend_pct = ((recent_per_day - prior_per_day) / prior_per_day * 100.0) if prior_per_day else 0.0

    start_day = coverage[0] if coverage else end_day
    payload: Dict[str, Any] = {
        "start_day": start_day,
        "end_day": end_day,
        "coverage": coverage,
        "raw_count": len(raw_items),
        "params": {
            "days": args.days,
            "min_strength": args.min_strength,
            "top": args.top,
            "trend_window": args.trend_window,
        },
        "summary": {
            "events": len(events),
            "important": len(important_events),
            "central": central_count,
            "important_per_day": round(important_per_day, 2),
            "sector_count": sector_count,
            "major_sector_count": major_sector_count,
            "stock_count": len(stocks),
            "recent_per_day": round(recent_per_day, 2),
            "prior_per_day": round(prior_per_day, 2),
            "trend_pct": round(trend_pct, 1),
            "support_label": _support_label(important_per_day, central_count, major_sector_count),
        },
        "daily": daily,
        "institutions": institutions,
        "keywords": keywords,
        "sectors": [
            {**row, "stocks": row["stocks"]} for row in sectors
        ],
        "stocks": stocks,
        "events": events,
    }

    markdown = _render_markdown(payload, args)
    md_path, json_path, csv_path = _write_outputs(payload, events, markdown)

    print("")
    print(f"区间: {start_day} ~ {end_day}（{len(coverage)} 天，{len(raw_items)} 条快讯）")
    print(
        f"政策事件: {len(events)} 个；重点政策(力度≥{args.min_strength}): "
        f"{len(important_events)} 个；中央级: {central_count} 个"
    )
    print(
        f"日均重点政策: {important_per_day:.1f} 条/日；"
        f"覆盖方向 {sector_count} 个（≥2 次 {major_sector_count} 个）、"
        f"个股 {len(stocks)} 只；托底强度: {payload['summary']['support_label']}"
    )
    print("Top 板块: " + "、".join(row["name"] for row in sectors[:8]))
    print(
        "Top 个股: "
        + "、".join(f"{row['code']} {row['name']}" for row in stocks[:8])
    )
    print(f"报告: {md_path}")
    print(f"JSON: {json_path}")
    print(f"CSV: {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
