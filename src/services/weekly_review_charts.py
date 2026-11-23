# -*- coding: utf-8 -*-
"""周总结的可视化：把市场结构数据渲染成自包含 HTML（内联 SVG，无外部依赖）。

为什么不用前端图表库：周总结是给你「周日/周末一次性看方向」的产物，写成单个 HTML
文件、双击就能看最省事；不引入 JS 依赖也便于邮件/离线分享。颜色沿用 A 股习惯：
红涨绿跌。
"""

from __future__ import annotations

from html import escape
from typing import Any, Dict, List, Optional, Sequence

UP_COLOR = "#c0392b"
DOWN_COLOR = "#1e8449"
NEUTRAL_COLOR = "#7f8c8d"
GRID_COLOR = "#e3e6e8"
TEXT_COLOR = "#2c3e50"
LABEL_WIDTH = 96
VALUE_WIDTH = 62


def _color(value: Optional[float]) -> str:
    if value is None:
        return NEUTRAL_COLOR
    return UP_COLOR if value > 0 else (DOWN_COLOR if value < 0 else NEUTRAL_COLOR)


def _pct(value: Optional[float], digits: int = 2) -> str:
    if value is None:
        return "—"
    return f"{value * 100:+.{digits}f}%"


def _ratio(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.0f}%"


def _fmt_value(value: Optional[float], mode: str) -> str:
    if value is None:
        return "—"
    if mode == "pct":
        return f"{value * 100:+.2f}%"
    if mode == "pp":
        return f"{value:+.2f}pp"
    if mode == "yi":
        return f"{value:+,.1f}亿"
    return f"{value:g}"


def _svg_bars(
    rows: Sequence[Dict[str, Any]],
    *,
    label_key: str,
    value_key: str,
    compare_key: Optional[str] = None,
    width: int = 760,
    row_h: int = 22,
    zero_ratio: float = 0.5,
    value_fmt: str = "pct",
) -> str:
    """横向条形图。带 compare_key 时每行画两根：实心=本期，空心=对比期。"""
    if not rows:
        return ""
    values = [row.get(value_key) for row in rows if row.get(value_key) is not None]
    if compare_key:
        values += [row.get(compare_key) for row in rows if row.get(compare_key) is not None]
    if not values:
        return ""
    span = max(abs(min(values)), abs(max(values))) or 0.01
    plot_w = width - LABEL_WIDTH - VALUE_WIDTH
    zero_x = LABEL_WIDTH + plot_w * zero_ratio
    paired = bool(compare_key)
    slot = row_h * 2 if paired else row_h
    bar_h = max(row_h - 12, 7) if paired else max(row_h - 6, 8)
    height = slot * len(rows) + 16
    parts = [f'<svg viewBox="0 0 {width} {height}" width="100%" role="img">']
    parts.append(
        f'<line x1="{zero_x:.1f}" y1="0" x2="{zero_x:.1f}" y2="{height - 8}" stroke="{GRID_COLOR}"/>'
    )
    scale = (plot_w * zero_ratio) / span

    def bar(value: float, y: float, height_px: float, *, hollow: bool) -> str:
        length = abs(value) * scale
        x = zero_x if value >= 0 else zero_x - length
        color = _color(value)
        if hollow:
            return (
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(length, 1):.1f}" '
                f'height="{height_px:.1f}" fill="none" stroke="{color}" stroke-width="1.2" '
                f'opacity="0.65"/>'
            )
        return (
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(length, 1):.1f}" '
            f'height="{height_px:.1f}" fill="{color}" opacity="0.85"/>'
        )

    for index, row in enumerate(rows):
        value = row.get(value_key)
        top = index * slot + 6
        parts.append(
            f'<text x="0" y="{top + slot * 0.55:.1f}" font-size="12" fill="{TEXT_COLOR}">'
            f"{escape(str(row.get(label_key) or ''))}</text>"
        )
        if value is not None:
            parts.append(bar(value, top, bar_h, hollow=False))
            text_x = zero_x + 4 if value >= 0 else zero_x - 4
            anchor = "start" if value >= 0 else "end"
            parts.append(
                f'<text x="{text_x:.1f}" y="{top + bar_h - 1:.1f}" font-size="11" '
                f'fill="{TEXT_COLOR}" text-anchor="{anchor}">{_fmt_value(value, value_fmt)}</text>'
            )
        if paired:
            compare = row.get(compare_key or "")
            compare_y = top + bar_h + 2
            if compare is not None:
                parts.append(bar(compare, compare_y, bar_h, hollow=True))
                text_x = zero_x + 4 if compare >= 0 else zero_x - 4
                anchor = "start" if compare >= 0 else "end"
                parts.append(
                    f'<text x="{text_x:.1f}" y="{compare_y + bar_h - 1:.1f}" font-size="10" '
                    f'fill="{NEUTRAL_COLOR}" text-anchor="{anchor}">'
                    f"上期 {_fmt_value(compare, value_fmt)}</text>"
                )
    parts.append("</svg>")
    return "".join(parts)


def _table(rows: Sequence[Dict[str, Any]], columns: Sequence[tuple]) -> str:
    if not rows:
        return '<p class="muted">本周无数据。</p>'
    head = "".join(f"<th>{escape(title)}</th>" for _, title in columns)
    body: List[str] = []
    for row in rows:
        cells: List[str] = []
        for key, _ in columns:
            value = row.get(key)
            if key in ("week_ret", "prev_week_ret") or key.startswith("chg_") or key in (
                "leader_chg", "amount_trend", "change_pct", "ret1", "ret3", "ret5", "win",
            ):
                text = _pct(value)
                style = f' style="color:{_color(value)}"' if value is not None else ""
            elif key.startswith("net_"):
                text = _fmt_value(value, "yi")
                style = f' style="color:{_color(value)}"' if value is not None else ""
            elif key == "up_ratio":
                text, style = _ratio(value), ""
            elif key == "seal_rate":
                text = "—" if value is None else f"{float(value) * 100:.0f}%"
                style = ""
            elif key == "score":
                text = "—" if value is None else f"{float(value):.2f}"
                style = ""
            elif key == "share_delta":
                text = f"{value:+.2f}pp" if value is not None else "—"
                style = f' style="color:{_color(value)}"' if value is not None else ""
            elif key == "tags":
                text, style = "、".join(value or []) or "—", ""
            elif key == "share":
                text = f"{value:.2f}%" if value is not None else "—"
                style = ""
            elif key in ("amount_yi", "amount"):
                text = "—" if value is None else f"{float(value):,.1f}"
                style = ""
            else:
                text = "—" if value is None else str(value)
                style = ""
            cells.append(f"<td{style}>{escape(text)}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>"


SECTOR_COLUMNS = (
    ("industry", "板块"),
    ("n", "只数"),
    ("week_ret", "本周"),
    ("prev_week_ret", "上周"),
    ("amount_yi", "成交额(亿)"),
    ("share", "占比"),
    ("share_delta", "占比变化"),
    ("limit_up", "涨停"),
    ("limit_down", "跌停"),
    ("up_ratio", "上涨占比"),
    ("tags", "标签"),
)


def render_weekly_html(weekly: Dict[str, Any], *, title: str = "周度复盘") -> str:
    """把整个周总结（含市场结构）渲染成一页 HTML。"""
    structure = weekly.get("structure") or {}
    week = weekly.get("week") or []
    span = f"{week[0]} ~ {week[-1]}" if week else "无数据"
    sections: List[str] = []

    sections.append("<h2>① 一周情绪轨迹</h2>")
    rows = [
        dict(
            date=item["date"][5:],
            label=item.get("label") or "无数据",
            score=item.get("score"),
            limit_down=item.get("limit_down"),
            limit_up=item.get("limit_up"),
            seal_rate=item.get("seal_rate"),
        )
        for item in weekly.get("sentiment") or []
    ]
    sections.append(
        _table(
            rows,
            (("date", "日期"), ("label", "阶段"), ("score", "得分"),
             ("limit_down", "跌停"), ("limit_up", "涨停"), ("seal_rate", "封板率")),
        )
    )
    counts = weekly.get("verdict_counts") or {}
    if counts:
        sections.append(
            '<p class="muted">本周阶段分布：'
            + escape("、".join(f"{key} {value} 天" for key, value in counts.items()))
            + "</p>"
        )
    buckets = weekly.get("buckets") or []
    if buckets:
        prev_counts = {row.get("bucket"): row.get("count") for row in weekly.get("buckets_prev") or []}
        flat = []
        for item in buckets:
            prev = prev_counts.get(item.get("bucket"))
            flat.append(
                dict(
                    label=item.get("label") or item.get("bucket"),
                    count=item.get("count"),
                    per_day=item.get("per_day"),
                    prev=None if prev is None else f"{prev}",
                    delta="—" if prev is None else f"{item.get('count', 0) - prev:+d}",
                    hint=item.get("hint") or "",
                )
            )
        sections.append(
            '<p class="muted">下表是每日复盘「保留下来」的票按分档累加：同一只票多天上榜会重复计数；'
            "已剔除科创板/北交所/ST，席位 <1000 万的不进名单。</p>"
        )
        sections.append(
            _table(
                flat,
                (("label", "分档"), ("count", "本周"), ("per_day", "日均"),
                 ("prev", "上周"), ("delta", "环比"), ("hint", "怎么读")),
            )
        )
        watch = weekly.get("bucket_watch") or {}
        if watch:
            sections.append(
                f'<p>一句话：观察档（割肉后接 + 有钱低位 + 有钱高位）本周 <b>{watch.get("watch")}</b> 只·次'
                f'（占 {watch.get("watch_share")}%），上周 {watch.get("prev")}；'
                f'对照档（在撤 + 高位散户买）本周 <b>{watch.get("guard")}</b>，上周 {watch.get("guard_prev")}。</p>'
            )
        if any(item.get("bucket") == "distribution" and not prev_counts.get("distribution")
               for item in buckets):
            sections.append(
                '<p class="muted">注：「大资金在撤」需要卖出侧席位数据，历史日期可能没有，'
                "环比为空是数据口径变化，不等于上周没人在撤。</p>"
            )

    universe = structure.get("universe") or {}
    flow = weekly.get("flow") or {}
    if flow.get("sectors"):
        sections.append("<h2>② 板块大单资金（周 / 两周 / 一月）</h2>")
        sections.append(
            '<p class="muted">同花顺 90 个行业（与第五节 tushare 110 细分行业不是一套）；'
            "净额=主力/大单净额（亿元，正=流入）；涨跌幅用<b>板块指数</b>算 5/10/15/20 日；"
            "资金只有 3/5/10/20 日窗口，所以「3 周」看指数涨跌。</p>"
        )
        ranking = summarize_flow(flow, top_n=12)
        if ranking:
            sections.append("<h3>5 日主力净额（上=净流入前 12，下=净流出前 12，单位亿元）</h3>")
            sections.append(
                _svg_bars(
                    ranking["inflow"] + ranking["outflow"],
                    label_key="industry",
                    value_key="net_5d",
                    row_h=20,
                    value_fmt="yi",
                )
            )
            sections.append(_table(ranking["inflow"] + ranking["outflow"], FLOW_COLUMNS))
        gainers = summarize_flow(flow, top_n=6).get("gainers") or []
        losers = summarize_flow(flow, top_n=6).get("losers") or []
        if gainers:
            sections.append("<h2>③ 这周涨得好的板块，为什么</h2>")
            sections.append(_why_table(gainers))
        if losers:
            sections.append("<h2>④ 这周跌得厉害的板块，为什么</h2>")
            sections.append(_why_table(losers))
    else:
        sections.append("<h2>② 板块大单资金（周 / 两周 / 一月）</h2>")
        sections.append('<p class="muted">本周板块资金数据缺失（接口不可用或用 --no-fetch 跳过）。</p>')
        sections.append("<h2>③ 这周涨得好的板块，为什么</h2>")
        sections.append('<p class="muted">缺资金数据，无法归因。</p>')
        sections.append("<h2>④ 这周跌得厉害的板块，为什么</h2>")
        sections.append('<p class="muted">缺资金数据，无法归因。</p>')

    if structure:
        sections.append("<h2>⑤ 风格与抱团（个股口径）</h2>")
        sections.append(
            f'<p>全市场 {universe.get("stocks", "—")} 只：周涨跌幅中位 '
            f'<b style="color:{_color((universe.get("median_ret") or 0) / 100)}">'
            f'{universe.get("median_ret", "—")}%</b>，上涨占比 {_ratio(universe.get("up_ratio"))}，'
            f'成交额 {universe.get("amount_yi", "—")} 亿（上周 {universe.get("prev_amount_yi", "—")} 亿），'
            f'涨停 {universe.get("limit_up", "—")} 家 / 跌停 {universe.get("limit_down", "—")} 家。</p>'
        )
        summary = summarize_structure(structure)
        baskets = structure.get("baskets") or []
        if baskets:
            sections.append(
                '<h3>风格与主题（上条=本周，下条空心=上周）</h3>'
                '<p class="muted">每组两根：实心条是本周周涨跌幅中位，空心条是上周同口径；'
                "两根都在 0 线下且本周更长 = 跌得更快，反之就是防御在抬头。</p>"
            )
            sections.append(
                _svg_bars(baskets, label_key="label", value_key="week_ret", compare_key="prev_week_ret")
            )
            sections.append(
                _table(
                    baskets,
                    (("label", "组合"), ("n", "只数"), ("week_ret", "本周"),
                     ("prev_week_ret", "上周"), ("amount_yi", "成交额(亿)"), ("up_ratio", "上涨占比")),
                )
            )
        leaders = (summary.get("leaders") or [])[:12]
        laggards = (summary.get("laggards") or [])[:12]
        if leaders or laggards:
            sections.append("<h3>板块强弱（上=最强 12 个，下=最弱 12 个）</h3>")
            sections.append(
                _svg_bars(leaders + laggards, label_key="industry", value_key="week_ret", row_h=20)
            )
        if summary.get("by_amount"):
            sections.append("<h3>成交额最大的 15 个板块（条形=成交额，颜色=本周涨跌）</h3>")
            sections.append(
                _svg_bars(
                    summary["by_amount"],
                    label_key="industry",
                    value_key="amount_yi",
                    row_h=20,
                    value_fmt="yi",
                )
            )
            sections.append(_table(summary["by_amount"], SECTOR_COLUMNS))
        focus = summary.get("focus") or []
        if focus:
            sections.append("<h3>重点板块盯盘（白酒 / 银行 / 半导体 / 煤电油 …）</h3>")
            sections.append(_table(focus, SECTOR_COLUMNS))
        crowding = structure.get("crowding") or {}
        if crowding.get("leaders"):
            sections.append(
                f'<h3>抱团度：成交额前 20 只占全市场 {crowding.get("cr20")}%'
                f'（行业 HHI {crowding.get("hhi")}）</h3>'
            )
            sections.append(
                _table(
                    crowding["leaders"],
                    (("code", "代码"), ("name", "名称"), ("industry", "行业"),
                     ("amount_yi", "成交额(亿)"), ("week_ret", "周涨跌")),
                )
            )
    else:
        sections.append("<h2>② 钱的走向（结构）</h2>")
        sections.append('<p class="muted">本周结构数据缺失（日线不足或行业映射缺失）。</p>')

    def _ledger(rows: List[Dict[str, Any]], heading: str) -> None:
        sections.append(f"<h3>{heading}</h3>")
        if not rows:
            sections.append('<p class="muted">没有到期的前向样本。</p>')
            return
        flat = [
            dict(
                label=row["label"],
                kind=row.get("kind"),
                n=row["n"],
                matured=row["matured"],
                ret1=(row.get("ret1") or {}).get("mean"),
                ret3=(row.get("ret3") or {}).get("mean"),
                win=(row.get("ret3") or {}).get("win"),
            )
            for row in rows
        ]
        sections.append(
            _table(
                flat,
                (("label", "来源"), ("kind", "口径"), ("n", "样本"), ("matured", "已到期"),
                 ("ret1", "T+1"), ("ret3", "T+3"), ("win", "T+3 胜率")),
            )
        )

    sections.append("<h2>⑥ 账本（本周 vs 上周）</h2>")
    _ledger(weekly.get("ledger") or [], "本周")
    _ledger(weekly.get("ledger_prev") or [], "上周（对照）")

    movers = weekly.get("movers") or {}
    sections.append("<h2>⑦ 本周名单谁赚谁亏（T+3）</h2>")
    if not movers.get("count"):
        sections.append('<p class="muted">本周没有到期样本。</p>')
    else:
        sections.append(f'<p class="muted">到期样本 {movers["count"]} 条。</p>')
        sections.append("<h3>赚（T+3 最高的 5 只）</h3>")
        sections.append(
            _table(
                [dict(item, date=item["date"][5:]) for item in movers.get("winners") or []],
                (("code", "代码"), ("name", "名称"), ("date", "上榜日"),
                 ("label", "分档"), ("ret3", "T+3")),
            )
        )
        sections.append("<h3>亏（T+3 最低的 5 只）</h3>")
        sections.append(
            _table(
                [dict(item, date=item["date"][5:]) for item in movers.get("losers") or []],
                (("code", "代码"), ("name", "名称"), ("date", "上榜日"),
                 ("label", "分档"), ("ret3", "T+3")),
            )
        )

    regulars = weekly.get("regulars") or []
    pending = weekly.get("pending") or []
    carry = weekly.get("carry") or []
    if regulars or pending or carry:
        sections.append("<h2>⑧ 下周观察</h2>")
    if regulars:
        sections.append("<h3>本周常客（上榜天数）</h3>")
        sections.append(_table(regulars, (("code", "代码"), ("name", "名称"), ("days", "上榜天数"))))

    if pending:
        sections.append("<h3>还没到期（下周初核对）</h3>")
        sections.append(
            _table(
                [dict(item, date=item["date"][5:]) for item in pending[:10]],
                (("code", "代码"), ("date", "上榜日"), ("label", "分档")),
            )
        )

    if carry:
        sections.append("<h3>带着过周末的观察名单</h3>")
        sections.append(
            _table(
                [dict(item, bucket=item.get("label") or item.get("bucket")) for item in carry],
                (("code", "代码"), ("name", "名称"), ("bucket", "分档"),
                 ("change_pct", "当日涨跌"), ("timing", "时机")),
            )
        )

    style = """
    body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;margin:0;background:#f5f6f7;color:#2c3e50}
    .wrap{max-width:1080px;margin:0 auto;padding:28px 22px 60px}
    h1{font-size:26px;margin:0 0 4px}
    .sub{color:#7f8c8d;font-size:13px;margin-bottom:22px}
    h2{font-size:19px;margin:34px 0 10px;padding-left:10px;border-left:4px solid #2c3e50}
    h3{font-size:15px;margin:22px 0 8px;color:#34495e}
    table{width:100%;border-collapse:collapse;font-size:13px;background:#fff;margin:8px 0 4px}
    th,td{padding:6px 8px;border-bottom:1px solid #eceff1;text-align:right;white-space:nowrap}
    th:first-child,td:first-child{text-align:left}
    thead th{background:#f0f3f5;font-weight:600}
    .muted{color:#7f8c8d;font-size:12px}
    section.card{background:#fff;border-radius:10px;padding:18px 20px 24px;margin-bottom:22px;
      box-shadow:0 1px 3px rgba(0,0,0,.06)}
    ul{font-size:13px;line-height:1.9}
    """
    return (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        f"<title>{escape(title)} {escape(span)}</title><style>{style}</style></head><body>"
        f'<div class="wrap"><h1>{escape(title)}：{escape(span)}</h1>'
        f'<div class="sub">生成时间 {escape(str(weekly.get("generated_at") or ""))} ｜ '
        "行业口径 tushare 110 细分行业 ｜ 红涨绿跌 ｜ "
        "数据：本地日线 + 龙虎榜/账本缓存</div>"
        f'<section class="card">{"".join(sections)}</section>'
        "</div></body></html>"
    )


def summarize_structure(structure: Dict[str, Any]) -> Dict[str, Any]:
    """延迟导入，避免 charts 模块反向依赖结构模块的顶层符号。"""
    from src.services.weekly_market_structure import summarize

    return summarize(structure)


def summarize_flow(flow: Dict[str, Any], *, top_n: int = 12) -> Dict[str, Any]:
    from src.services.sector_flow_service import rank

    return rank(flow, top_n=top_n)


FLOW_COLUMNS = (
    ("industry", "板块"),
    ("chg_5d", "5日涨跌"),
    ("chg_15d", "15日涨跌"),
    ("net_3d", "3日净额"),
    ("net_5d", "5日净额"),
    ("net_10d", "10日净额"),
    ("net_20d", "20日净额"),
    ("amount_yi", "成交额(亿)"),
    ("leader", "领涨股"),
    ("verdict", "结论"),
)


def _why_table(rows: Sequence[Dict[str, Any]]) -> str:
    """涨/跌归因表：价格事实 + 资金 + 领涨股 + 消息面。"""
    if not rows:
        return '<p class="muted">没有可归因的板块。</p>'
    head = (
        "<tr><th>板块</th><th>5日涨跌</th><th>15日涨跌</th><th>5日净额</th>"
        "<th>10日净额</th><th>20日净额</th><th>成交额环比</th><th>领涨股</th><th>消息面</th><th>结论</th></tr>"
    )
    body: List[str] = []
    for row in rows:
        news = row.get("news") or []
        if news:
            news_text = "；".join(f"{item['title']}（{item['time'][5:16]}）" for item in news[:2])
        else:
            news_text = "近 10 日无相关新闻，只能看资金与涨跌家数"
        leader = row.get("leader") or "—"
        if row.get("leader_chg") is not None:
            leader = f"{leader} {row['leader_chg'] * 100:+.2f}%"
        trend = row.get("amount_trend")
        body.append(
            "<tr>"
            f'<td>{escape(row["industry"])}</td>'
            f'<td style="color:{_color(row.get("chg_5d"))}">{_pct(row.get("chg_5d"))}</td>'
            f'<td style="color:{_color(row.get("chg_15d"))}">{_pct(row.get("chg_15d"))}</td>'
            f'<td>{_fmt_value(row.get("net_5d"), "yi")}</td>'
            f'<td>{_fmt_value(row.get("net_10d"), "yi")}</td>'
            f'<td>{_fmt_value(row.get("net_20d"), "yi")}</td>'
            f'<td>{"—" if trend is None else f"{trend * 100:+.0f}%"}</td>'
            f"<td>{escape(leader)}</td>"
            f"<td style='text-align:left'>{escape(news_text)}</td>"
            f"<td style='text-align:left'>{escape(row.get('verdict') or '')}</td>"
            "</tr>"
        )
    return f"<table><thead>{head}</thead><tbody>{''.join(body)}</tbody></table>"
