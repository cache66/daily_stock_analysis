#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长线候选自动建案：按「三个报告期累计净利同比改善」自己挑，不用人工指定。

为什么要有这个脚本：长线区（首页 ⑦）需要「有对象」才有意义，但让人逐只手工建案
不现实。这里直接复用做好的业绩筛选口径（`scripts/watch_earnings_divergence.py`），
把它的结果落成 `horizon=long` 的研究跟踪，⑦ 就会自己长出内容。

复用而不是另建一套口径（同一份规则只有一个真源）：

- 净利润 ≥ `--min-np-yi` 亿、最新净利同比在 `[yoy_min, yoy_max]`（排除低基数妖股）
- ROE ≥ `--min-roe`、每股经营现金流 > 0（利润含金量）
- **连续三个报告期累计净利同比改善**：`y1 < y2 < y3`

本脚本只额外做三件事：剔除 ST / 退市整理、按**业绩增速**排序（最新净利同比降序，
同增幅再比 ROE；价格位置只展示不参与排序）、按 `market + code + hypothesis_key` 幂等建案。

建出来的跟踪是 ``pending``（系统挑的，等人工确认），不是 ``tracking``；确认后走
工作台的复核动作。默认只取前 `--limit`（5）只，避免每天往库里灌一堆观察对象。

用法：
    ./.venv-linux/bin/python scripts/select_longterm_candidates.py --dry-run
    ./.venv-linux/bin/python scripts/select_longterm_candidates.py --limit 5 --write
    ./.venv-linux/bin/python scripts/select_longterm_candidates.py --min-np-yi 3 --min-roe 8 --write

限制：价格位置（距 250 日高点 / MA20）取本地行情库**最新**一天，不是 `--as-of`
当天；补历史日不要用本脚本建案，否则会有前视。
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd  # noqa: E402

from src.services.longterm_evidence import SOURCE_MAX_AGE_DAYS  # noqa: E402
from src.services.longterm_launch import launch_metrics  # noqa: E402
from scripts.watch_earnings_divergence import (  # noqa: E402
    DB_PATH,
    DEFAULTS,
    build_turning,
    classify,
    load_earnings,
    price_metrics,
    recent_quarters,
)

HYPOTHESIS_KEY = "earnings_improve"
REVIEW_DAYS = 90
ST_MARKERS = ("ST", "退")
# 北交所（8xxxxx / 920xxx）、老三板（4xxxxx）与 B 股（沪 900xxx / 深 200xxx）：
# 流动性差或行情/户数接口不支持，不进长线候选（与 ⑧ 强势票同口径）
EXCLUDED_BOARD_PREFIXES = ("4", "8", "920", "900", "200")


def _is_st(name: str) -> bool:
    text = str(name or "").upper()
    return any(marker in text for marker in ST_MARKERS)


def _is_excluded_board(code: str) -> bool:
    return str(code or "").startswith(EXCLUDED_BOARD_PREFIXES)


def screen(
    *,
    as_of: str,
    board: str = "all",
    min_np_yi: float = DEFAULTS["min_np_yi"],
    min_roe: float = DEFAULTS["min_roe"],
    yoy_max: float = DEFAULTS["yoy_max"],
    no_network: bool = True,
    refresh: bool = False,
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    """跑业绩筛选 + 价格位置，返回按优先级排序的候选（不写库）。"""
    moment = pd.Timestamp(as_of)
    quarters = sorted(recent_quarters(moment, count=3))
    frames: Dict[str, pd.DataFrame] = {}
    missing: List[str] = []
    for quarter in quarters:
        frame = load_earnings(
            quarter, refresh=refresh, no_network=no_network, max_age_days=SOURCE_MAX_AGE_DAYS,
        )
        if frame is None:
            missing.append(quarter)
        else:
            frames[quarter] = frame
    if missing:
        return {
            "status": "missing_data",
            "reason": f"缺少业绩快照 {missing}（先跑 scripts/watch_earnings_divergence.py 补缓存）",
            "quarters": quarters,
            "rows": [],
        }

    cfg = {**DEFAULTS, "min_np_yi": min_np_yi, "min_roe": min_roe, "yoy_max": yoy_max}
    sel = build_turning(frames, cfg, board)
    if sel.empty:
        return {
            "status": "ok",
            "quarters": quarters,
            "rows": [],
            "scanned": 0,
            "reason": "当期没有满足「连续三个报告期累计净利同比改善 + ROE + 现金流为正」的票",
        }

    sel = sel[~sel["股票简称"].map(_is_st)]
    sel = sel[~sel["股票代码"].map(_is_excluded_board)]
    codes = sel["股票代码"].tolist()
    prices = price_metrics(db_path, codes)
    if not prices.empty:
        sel = sel.merge(prices, on="股票代码", how="left")
    else:
        for column in ("距250高%", "20日新低", "站上MA20", "MA20>MA60"):
            sel[column] = None

    rows: List[Dict[str, Any]] = []
    for _, row in sel.iterrows():
        state = classify(row, cfg) if pd.notna(row.get("距250高%")) else None
        rows.append(
            {
                "code": str(row["股票代码"]),
                "name": str(row.get("股票简称") or ""),
                "industry": str(row.get("所处行业") or ""),
                "net_profit_yi": round(float(row["np"]) / 1e8, 2),
                "yoy_pct": round(float(row["y3"]), 2),
                "roe": round(float(row["roe"]), 2),
                "cfps": round(float(row["cfps"]), 3),
                "gross_margin": round(float(row["gm"]), 2) if pd.notna(row.get("gm")) else None,
                "yoy_series": [
                    round(float(row["y1"]), 2),
                    round(float(row["y2"]), 2),
                    round(float(row["y3"]), 2),
                ],
                "dist_high_pct": float(row["距250高%"]) if pd.notna(row.get("距250高%")) else None,
                "state": state,
                # 长线是「业绩优先」：先比最新净利同比，再比 ROE；价格位置只展示不参与排序
                "_sort": (-float(row["y3"]), -float(row["roe"])),
            }
        )
    rows.sort(key=lambda item: item["_sort"])
    for item in rows:
        item.pop("_sort", None)

    # 业绩改善只是必要条件：没有启动痕迹的票不建长线跟踪（2026-12-02 用户口径）。
    # 保留 launch 详情供 CLI 输出；未知/数据不足不硬过滤，避免把缺数当没启动。
    for item in rows:
        item["launch"] = launch_metrics(item["code"], as_of)
    visible = [item for item in rows if item["launch"].get("state") != "none"]
    filtered_no_launch = len(rows) - len(visible)
    for item in rows:
        if item["launch"].get("state") == "none":
            item["filtered_reason"] = item["launch"].get("reason")
    return {
        "status": "ok",
        "quarters": quarters,
        "scanned": int(len(frames[quarters[-1]])),
        "matched": len(visible),
        "filtered_no_launch": filtered_no_launch,
        "rows": visible,
        # 内部用：建案时要拿它补 profile 业绩缓存，不对外序列化
        "_frames": frames,
    }


def _ts_code(code: str) -> str:
    """6 位代码补交易所后缀（与 fetch_profile_data 写出的 ts_code 一致）。"""
    if code.startswith("6"):
        return f"{code}.SH"
    if code.startswith(("0", "3")):
        return f"{code}.SZ"
    return f"{code}.BJ"


def write_profile_cache_earnings(
    rows: Sequence[Dict[str, Any]],
    frames: Dict[str, pd.DataFrame],
    *,
    cache_dir: Optional[Path] = None,
) -> List[str]:
    """把选中票的三期业绩写进 ``data/cache/profile/fina_indicator_<code>.csv``。

    为什么写这里：``build_profile_card`` 的业绩节只读这个缓存，没有缓存时 ⑦ 就只剩
    机构/户数证据，披露指纹也抓不到「业绩报告期 + 公告日」。这里用**已有的 yjbb 快照**
    补齐，不联网；与 ``scripts/fetch_profile_data.py --earnings`` 写出同一套列。

    合并而非覆盖：同报告期只采纳不更旧的披露，新空值不覆盖已有字段，保留历史行。
    """
    from src.services.profile_card_service import PROFILE_CACHE_DIR, _fmt_date

    target_dir = cache_dir or PROFILE_CACHE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    columns = [
        "ts_code",
        "ann_date",
        "end_date",
        "or_yoy",
        "netprofit_yoy",
        "roe",
        "grossprofit_margin",
        "ocfps",
        "debt_to_assets",
        "data_source",
    ]
    written: List[str] = []
    quarters = sorted(frames)
    for row in rows:
        code = str(row["code"])
        new_rows = []
        for quarter in quarters:
            frame = frames[quarter]
            hit = frame.loc[frame["股票代码"] == code]
            if hit.empty:
                continue
            record = hit.iloc[0]
            ann = _fmt_date(record.get("最新公告日期"))
            new_rows.append(
                {
                    "ts_code": _ts_code(code),
                    "ann_date": ann.replace("-", "") if ann else "",
                    "end_date": quarter,
                    "or_yoy": record.get("营业总收入-同比增长"),
                    "netprofit_yoy": record.get("净利润-同比增长"),
                    "roe": record.get("净资产收益率"),
                    "grossprofit_margin": record.get("销售毛利率"),
                    "ocfps": record.get("每股经营现金流量"),
                    "debt_to_assets": "",
                    "data_source": "yjbb_em",
                }
            )
        if not new_rows:
            continue
        path = target_dir / f"fina_indicator_{code}.csv"
        merged: Dict[str, Dict[str, Any]] = {}
        if path.is_file():
            # 已有缓存不可读时显式失败，不能当空表覆盖并丢掉历史。
            old = pd.read_csv(path, dtype={"ts_code": str, "end_date": str, "ann_date": str})
            for record in old.to_dict("records"):
                end_date = _fmt_date(record.get("end_date"))
                if end_date:
                    merged[end_date.replace("-", "")] = {column: record.get(column) for column in columns}
        # 批量快照只更新不更旧的披露，缺字段不抹掉单票采集器补齐的数据。
        for record in new_rows:
            existing = merged.get(record["end_date"], {})
            old_ann, new_ann = _fmt_date(existing.get("ann_date")), _fmt_date(record.get("ann_date"))
            if old_ann and (not new_ann or new_ann < old_ann):
                continue
            merged[record["end_date"]] = {
                **existing, **{key: value for key, value in record.items() if pd.notna(value) and value != ""},
            }
        fresh = pd.DataFrame(
            [merged[end_date] for end_date in sorted(merged)], columns=columns
        ).fillna({"ann_date": "", "debt_to_assets": "", "data_source": ""})
        fresh.to_csv(path, index=False)
        written.append(str(path.relative_to(PROJECT_ROOT)) if path.is_relative_to(PROJECT_ROOT) else str(path))
    return written


def _hypothesis_text(row: Dict[str, Any], quarters: Sequence[str]) -> str:
    series = " → ".join(f"{value:+.1f}%" for value in row["yoy_series"])
    parts = [
        f"连续三个报告期累计净利同比改善（{quarters[0][:4]}-{quarters[0][4:6]} 起：{series}）",
        f"最新净利 {row['net_profit_yi']} 亿、ROE {row['roe']}%、每股经营现金流 {row['cfps']}",
    ]
    if row.get("gross_margin") is not None:
        parts.append(f"毛利率 {row['gross_margin']}%")
    if row.get("state"):
        parts.append(f"价格位置 {row['state']}（距 250 日高 {row['dist_high_pct']}%）")
    launch = row.get("launch") or {}
    if launch.get("state") in ("launch", "extended") and launch.get("reason"):
        parts.append(f"启动痕迹：{launch['reason']}")
    return "；".join(parts)


def build_tracks(
    *,
    as_of: str,
    limit: int = 5,
    dry_run: bool = False,
    board: str = "all",
    min_np_yi: float = DEFAULTS["min_np_yi"],
    min_roe: float = DEFAULTS["min_roe"],
    yoy_max: float = DEFAULTS["yoy_max"],
    no_network: bool = True,
    refresh: bool = False,
    db_path: Path = DB_PATH,
    fill_profile_cache: bool = True,
) -> Dict[str, Any]:
    result = screen(
        as_of=as_of,
        board=board,
        min_np_yi=min_np_yi,
        min_roe=min_roe,
        yoy_max=yoy_max,
        no_network=no_network,
        refresh=refresh,
        db_path=db_path,
    )
    if result["status"] != "ok":
        return result

    frames = result.pop("_frames", {})
    picked = result["rows"][: max(1, limit)]
    quarters = result["quarters"]
    next_review = datetime.combine(date.today() + timedelta(days=REVIEW_DAYS), datetime.min.time())
    invalidation = (
        f"下一报告期净利同比转负，或 ROE 跌破 {min_roe}%，或每股经营现金流转负"
    )

    actions: List[Dict[str, Any]] = []
    if dry_run or not picked:
        for row in picked:
            actions.append({**row, "action": "dry_run", "hypothesis": _hypothesis_text(row, quarters)})
        return {**result, "status": "ok", "dry_run": dry_run, "actions": actions}

    from src.services.research_tracking_service import ResearchTrackingService

    # 先把业绩写进 profile 缓存：不补的话 ⑦ 只剩机构/户数证据，指纹也抓不到业绩公告日
    cache_written: List[str] = []
    if fill_profile_cache and frames:
        try:
            cache_written = write_profile_cache_earnings(picked, frames)
        except Exception as exc:  # noqa: BLE001 - 缓存补齐失败不阻断建案
            print(f"[warn] 业绩缓存补齐失败：{type(exc).__name__}: {exc}")

    service = ResearchTrackingService()
    created = 0
    for row in picked:
        hypothesis = _hypothesis_text(row, quarters)
        track, was_created = service.create_or_get(
            market="cn",
            code=row["code"],
            hypothesis_key=HYPOTHESIS_KEY,
            title=f"{row['code']} {row['name']} · 长线 · 业绩改善（系统筛出）",
            business_layer="longterm",
            horizon="long",
            branch="auto_screen",
            capital_role="guard",
            hypothesis=hypothesis,
            invalidation=invalidation,
            next_review_at=next_review,
            source_type="auto_screen",
            source_ref=f"earnings_divergence:{as_of}",
            quality="partial",
            limitation="价格位置取本地行情最新一天；业绩按已公告报告期，未做前视校验",
            payload={"screen": "watch_earnings_divergence", "quarters": quarters, "row": row},
            event_text=hypothesis,
        )
        if was_created:
            created += 1
        actions.append(
            {
                "code": row["code"],
                "name": row["name"],
                "action": "created" if was_created else "existing",
                "track_id": track.track_id,
                "status": track.status,
                "hypothesis": hypothesis,
            }
        )

    return {**result, "status": "ok", "dry_run": False, "created": created, "actions": actions, "cache_written": cache_written}


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="按业绩连续改善自动建长线跟踪")
    parser.add_argument("--as-of", default=None, help="日期 YYYY-MM-DD，默认今天")
    parser.add_argument("--limit", type=int, default=5, help="最多建多少条（默认 5）")
    parser.add_argument("--board", choices=["all", "star", "main"], default="all")
    parser.add_argument("--min-np-yi", type=float, default=DEFAULTS["min_np_yi"])
    parser.add_argument("--min-roe", type=float, default=DEFAULTS["min_roe"])
    parser.add_argument("--yoy-max", type=float, default=DEFAULTS["yoy_max"])
    parser.add_argument("--db", default=str(DB_PATH), help="本地行情库")
    parser.add_argument("--refresh", action="store_true", help="强制联网刷新业绩快照，已有缓存也重抓")
    parser.add_argument("--allow-network", action="store_true", help="缺数或业绩快照超过7天时联网补齐")
    parser.add_argument("--no-profile-cache", action="store_true", help="不补 data/cache/profile 业绩缓存")
    parser.add_argument("--dry-run", action="store_true", help="只打印候选，不建案")
    parser.add_argument("--write", action="store_true", help="真正建案（不加则等同 dry-run）")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    as_of = args.as_of or date.today().isoformat()
    result = build_tracks(
        as_of=as_of,
        limit=args.limit,
        dry_run=not args.write,
        board=args.board,
        min_np_yi=args.min_np_yi,
        min_roe=args.min_roe,
        yoy_max=args.yoy_max,
        no_network=not (args.refresh or args.allow_network),
        refresh=args.refresh,
        db_path=Path(args.db),
        fill_profile_cache=not args.no_profile_cache,
    )

    if result["status"] != "ok":
        print(f"[longterm_candidates] {result['status']}: {result.get('reason')}")
        return 1

    rows = result.get("actions") or []
    mode = "预演（未写库）" if result.get("dry_run") else f"新建={result.get('created', 0)}"
    filtered = int(result.get("filtered_no_launch") or 0)
    print(
        f"[longterm_candidates] as_of={as_of} 季度={result['quarters']} "
        f"扫描={result.get('scanned')} 命中={result.get('matched')} "
        f"剔除无启动={filtered} {mode}"
    )
    for row in rows:
        state = row.get("state") or "—"
        print(f"  {row['code']} {row['name']} {state} | {row['action']} | {row.get('hypothesis', '')}")
    if result.get("cache_written"):
        print(f"  业绩缓存已补：{len(result['cache_written'])} 只")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
