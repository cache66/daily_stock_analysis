#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把每日复盘各分区导出成按分类拆分的 txt 自选股文件。

每个分类一个纯代码 txt（一行一个 6 位股票代码），方便按需导入东方财富等
自选股；另生成仅供查看的清单和预览，不参与导入。

用法：
    ./.venv-linux/bin/python scripts/export_eastmoney_watchlist.py
    ./.venv-linux/bin/python scripts/export_eastmoney_watchlist.py --date 2026-12-15
    ./.venv-linux/bin/python scripts/export_eastmoney_watchlist.py --home-file /path/home.json --out-dir /tmp/watchlist

输出：
    data/exports/eastmoney_watchlist/<YYYYMMDD>/
      00_清单.txt
      00_预览.txt
      import/<编号>_<分类>.txt
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
HOME_CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "workbench"
EXPORT_ROOT = PROJECT_ROOT / "data" / "exports" / "eastmoney_watchlist"

TRIGGER_GROUPS: Tuple[Tuple[str, str], ...] = (
    ("slow_climb", "小涨连绵"),
    ("breakout", "走强"),
    ("breakout_pending", "走强待确认"),
    ("flow_dip", "资金逆势接"),
    ("sharp_drop", "短期急跌"),
    ("quick_pullback", "急涨短回踩再涨"),
    ("crash_stall", "急涨急跌后止跌"),
    ("slide_stall", "深跌后跌不动"),
    ("wave_pullback", "同型回踩观察"),
    ("wave_up", "涨停波段"),
    ("stall", "横盘跌不动"),
)


@dataclass
class Category:
    number: int
    label: str
    items: List[Tuple[str, str]]

    @property
    def filename(self) -> str:
        safe = re.sub(r"[\\/:*?\"<>|]+", "_", self.label).strip("_ ")
        return f"{self.number:02d}_{safe}.txt"


def _clean_code(raw: Any) -> str:
    text = str(raw or "").strip().upper()
    if "." in text:
        text = text.split(".", 1)[0]
    if text.startswith(("SH", "SZ", "BJ")) and len(text) > 6:
        text = text[2:]
    text = text.strip()
    return text if re.fullmatch(r"\d{6}", text) else ""


def _items(rows: Any) -> List[Tuple[str, str]]:
    seen = set()
    out: List[Tuple[str, str]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        code = _clean_code(row.get("code"))
        if not code or code in seen:
            continue
        seen.add(code)
        out.append((code, str(row.get("name") or "").strip()))
    return out


def _section(payload: Dict[str, Any], name: str) -> Dict[str, Any]:
    sections = payload.get("sections") or {}
    value = sections.get(name)
    return value if isinstance(value, dict) else {}


def _rows(payload: Dict[str, Any], name: str, key: str = "rows") -> Any:
    value = _section(payload, name).get(key)
    return value if isinstance(value, list) else []


def build_categories(payload: Dict[str, Any]) -> List[Category]:
    categories: List[Category] = []

    def add(label: str, rows: Any = None) -> None:
        categories.append(Category(len(categories) + 1, label, _items(rows)))

    add("重点核查", _rows(payload, "review_shortlist"))
    add("聚焦池", _rows(payload, "focus_pool"))
    add("强势观察_主榜", _rows(payload, "strong_watch"))
    add("强势观察_领涨参照", _rows(payload, "strong_watch", "leader_rows"))

    merged = _section(payload, "slow_climb")
    merged_rows = merged.get("rows") if isinstance(merged.get("rows"), list) else None
    if merged_rows is not None:
        add("小涨连绵_合并", merged_rows)
        add("小涨连绵_有业绩", [row for row in merged_rows if isinstance(row, dict) and (row.get("business") or {}).get("qualified")])
        add("小涨连绵_双重重合", [row for row in merged_rows if isinstance(row, dict) and row.get("is_slow_climb") and row.get("is_moat")])
    else:
        moat = _section(payload, "defensive_moat")
        moat_rows = [row for row in (moat.get("rows") or []) if isinstance(row, dict)]
        add("弱市防守_主榜", [row for row in moat_rows if row.get("is_main", True)])
        add("弱市防守_转弱失效", [row for row in moat_rows if row.get("is_main") is False])
        add("弱市防守_固定观察", moat.get("watch_rows") or [])
        add("弱市防守_业绩待验证", moat.get("pending_rows") or [])


    trigger_items = _section(payload, "trigger_scan").get("items") or {}
    known_groups = dict(TRIGGER_GROUPS)
    for group, _label in TRIGGER_GROUPS:
        if merged_rows is not None and group == "slow_climb":
            continue
        add(f"触发扫描_{_label}", trigger_items.get(group) or [])
    for group, rows in trigger_items.items():
        if group not in known_groups:
            add(f"触发扫描_{group}", rows or [])

    review = _section(payload, "market_review")
    add("涨停", review.get("limit_up") or [])
    add("炸板", review.get("broken") or [])

    hot = _section(payload, "hot_board")
    add("热榜_人气榜", hot.get("rows") or [])
    add("热榜_飙升榜", hot.get("up_rows") or [])

    add("龙虎榜", _section(payload, "lhb").get("today") or [])

    # 长线观察：优先读 2026-12-18 起的月度长线池，旧首页载荷回退 longterm_changes
    longterm = _section(payload, "longterm_pool")
    if not longterm.get("rows"):
        longterm = _section(payload, "longterm_changes")
    add("长线观察", longterm.get("rows") or [])
    add("长线变化_无启动隐藏", longterm.get("hidden_rows") or [])

    add("近期炸板再涨停", _rows(payload, "recent_breaks"))
    add("上涨线索", _rows(payload, "stock_catalysts"))
    return categories


def resolve_home_file(
    *, date_str: str | None = None, home_file: str | Path | None = None
) -> Path:
    if home_file:
        path = Path(home_file)
        if not path.is_file():
            raise FileNotFoundError(f"找不到首页载荷：{path}")
        return path
    if date_str:
        path = HOME_CACHE_DIR / f"home_{str(date_str).replace('-', '')}.json"
        if not path.is_file():
            raise FileNotFoundError(f"找不到 {date_str} 的首页载荷：{path}")
        return path
    candidates = sorted(HOME_CACHE_DIR.glob("home_*.json"))
    if not candidates:
        raise FileNotFoundError(
            f"找不到首页载荷（{HOME_CACHE_DIR}/home_*.json），先运行 scripts/build_workbench_home.py"
        )
    return candidates[-1]


def _write_text(path: Path, text: str, *, bom: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8-sig" if bom else "utf-8")


def export(
    payload: Dict[str, Any],
    out_dir: Path,
    *,
    source: Path | None = None,
) -> Dict[str, Any]:
    categories = build_categories(payload)
    date_label = str(payload.get("review_as_of") or payload.get("as_of") or "")
    import_dir = out_dir / "import"
    import_dir.mkdir(parents=True, exist_ok=True)

    written: List[Category] = []
    manifest_lines = [
        "每日复盘分类导出（东方财富自选）",
        f"复盘日：{date_label or '未知'}",
        f"来源：{source if source else 'home cache'}",
        f"输出：{out_dir}",
        "",
        "导入方式：",
        "- 只选择 import/ 下的 .txt 文件导入自选股；每个文件一行一个 6 位代码。",
        "- 按需选择分类，不需要的分类不导入即可（例如 22_炸板.txt）。",
        "- 00_清单.txt 和 00_预览.txt 只供查看，不要导入。",
        "",
        "分类：",
    ]
    for category in categories:
        if not category.items:
            manifest_lines.append(f"  [空]   {category.filename:<30} 0 只")
            continue
        written.append(category)
        codes = "\n".join(code for code, _name in category.items) + "\n"
        _write_text(import_dir / category.filename, codes)
        samples = "、".join(f"{code} {name}".strip() for code, name in category.items[:5])
        more = " 等" if len(category.items) > 5 else ""
        manifest_lines.append(
            f"  [生成] import/{category.filename:<30} {len(category.items)} 只：{samples}{more}"
        )

    preview_lines = [f"{date_label} 每日复盘分类预览", ""]
    for category in written:
        preview_lines.append(f"== {category.filename}（{len(category.items)} 只）==")
        preview_lines.extend(f"{code} {name}".rstrip() for code, name in category.items)
        preview_lines.append("")

    _write_text(out_dir / "00_清单.txt", "\n".join(manifest_lines) + "\n", bom=True)
    _write_text(out_dir / "00_预览.txt", "\n".join(preview_lines) + "\n", bom=True)
    return {
        "out_dir": str(out_dir),
        "date": date_label,
        "files": [
            {"file": category.filename, "label": category.label, "count": len(category.items)}
            for category in written
        ],
        "skipped_empty": [category.filename for category in categories if not category.items],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按每日复盘分类导出自选股 txt（一行一个代码）")
    parser.add_argument("--date", help="复盘日 YYYY-MM-DD，默认取最新 home_*.json")
    parser.add_argument("--home-file", help="直接指定 home JSON 路径")
    parser.add_argument("--out-dir", help="输出目录，默认 data/exports/eastmoney_watchlist/<YYYYMMDD>")
    args = parser.parse_args(argv)

    try:
        source = resolve_home_file(date_str=args.date, home_file=args.home_file)
    except FileNotFoundError as exc:
        print(f"[export-watchlist] {exc}", file=sys.stderr)
        return 1
    payload = json.loads(source.read_text(encoding="utf-8"))
    date_label = str(payload.get("review_as_of") or payload.get("as_of") or "")
    if args.out_dir:
        out_dir = Path(args.out_dir)
    else:
        if not date_label:
            date_label = source.stem.replace("home_", "")
        out_dir = EXPORT_ROOT / date_label.replace("-", "")
    result = export(payload, out_dir, source=source)
    print(f"[export-watchlist] 输出目录：{result['out_dir']}")
    for item in result["files"]:
        print(f"  {item['file']}: {item['count']} 只")
    if result["skipped_empty"]:
        print(f"  空分类跳过：{', '.join(result['skipped_empty'])}")
    print("  导入时只选 import/ 下的 .txt；00_清单.txt / 00_预览.txt 仅供查看。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
