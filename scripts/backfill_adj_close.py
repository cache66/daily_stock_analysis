#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""给 ``stock_daily`` 回填前复权价格（``close_adj`` / ``high_adj`` / ``low_adj``）。

为什么需要：库里 ``tushare_raw_full`` 是**不复权**原始价，``akshare_qfq_rebuild`` /
``baostock_qfq_rebuild`` 是前复权，同一只票序列内部一致，但除权日（分红/送转）会出现
价格跳空，被超跌/回撤/T+N 收益当成真实下跌。

做法（纯离线，不联网）：以最新一根为锚（因子=1），用**交易所口径的 ``pct_chg``**
向前回推复权序列——``pct_chg`` 本来就是按除权后前收盘计算的，天然含分红送转调整：

    adj[i] = adj[i+1] / (1 + pct_chg[i+1] / 100)

``pct_chg`` 缺失或离谱（|pct|>50）时退回收盘价比值。因子 ``f[i] = adj[i] / close[i]``
同时用于缩放 high/low，保证同一天三个价格同一口径。

用法::

    python scripts/backfill_adj_close.py --dry-run --limit-codes 5
    python scripts/backfill_adj_close.py --days 400
    python scripts/backfill_adj_close.py --codes 601398,600519
"""

from __future__ import annotations

import argparse
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = PROJECT_ROOT / "data" / "stock_analysis.db"

# 单日涨跌幅超过这个值基本不是正常交易（除权、数据错误），退回收盘价比值
_MAX_ABS_PCT = 50.0


def _factor_series(rows: List[Tuple[str, float, float, Optional[float], Optional[str]]]) -> List[Dict[str, Any]]:
    """按日期升序的行 → 前复权价（以最新一根为锚，因子=1）。

    递推：``adj[i] = adj[last] * Π_{s>i} 1/(1+pct_chg[s]/100)``——
    ``pct_chg`` 是按除权后前收盘算的，所以除权日不会出现假跌。
    ``factor[i] = adj[i] / close[i]`` 同时用于缩放 high/low。
    """
    if not rows:
        return []
    count = len(rows)
    ratio_from_last: List[float] = [1.0] * count
    for index in range(count - 2, -1, -1):
        close = rows[index][1]
        nxt_close = rows[index + 1][1]
        pct = rows[index + 1][3]
        same_source = (rows[index][4] or "") == (rows[index + 1][4] or "")
        if pct is not None and abs(float(pct)) <= _MAX_ABS_PCT:
            # pct_chg 是按除权后前收盘算的：除权日不会假跌，优先信它
            ratio = 1.0 / (1.0 + float(pct) / 100.0)
        elif same_source and close and nxt_close and nxt_close > 0:
            ratio = close / nxt_close
        else:
            # 缺 pct 又跨了数据源：两个来源的复权基准不同，不能拿收盘价比值当收益
            ratio = 1.0
        ratio_from_last[index] = ratio_from_last[index + 1] * ratio

    anchor = float(rows[-1][1] or 0.0)
    out: List[Dict[str, Any]] = []
    for index, (day, close, high, _pct, _source) in enumerate(rows):
        adj_close = anchor * ratio_from_last[index]
        scale = (adj_close / close) if close else 1.0
        out.append(
            {
                "date": day,
                "close_adj": round(adj_close, 4),
                "high_adj": round(float(high) * scale, 4) if high else None,
                "factor": scale,
            }
        )
    return out


def _load_codes(conn: sqlite3.Connection, as_of: str, days: int, codes: Optional[Sequence[str]]) -> List[str]:
    if codes:
        return list(codes)
    cutoff = conn.execute(
        "select distinct date from stock_daily where date <= ? order by date desc limit ?",
        (as_of, max(1, days)),
    ).fetchall()
    if not cutoff:
        return []
    start = str(cutoff[-1][0])
    rows = conn.execute(
        "select distinct code from stock_daily where date >= ? and date <= ? order by code",
        (start, as_of),
    ).fetchall()
    return [str(row[0]) for row in rows]


def _rows_for_code(conn: sqlite3.Connection, code: str, as_of: str, days: int) -> List[Tuple[Any, ...]]:
    rows = conn.execute(
        "select date, close, high, low, pct_chg, data_source from stock_daily "
        "where code = ? and date <= ? order by date desc limit ?",
        (code, as_of, max(1, days)),
    ).fetchall()
    return list(reversed(rows))


def backfill(
    *,
    db_path: Optional[Path] = None,
    as_of: Optional[str] = None,
    days: int = 400,
    codes: Optional[Sequence[str]] = None,
    dry_run: bool = False,
    limit_codes: int = 0,
) -> Dict[str, Any]:
    path = Path(db_path or DEFAULT_DB)
    conn = sqlite3.connect(str(path))
    started = time.time()
    try:
        as_of = as_of or conn.execute("select max(date) from stock_daily").fetchone()[0]
        targets = _load_codes(conn, as_of, days, codes)
        if limit_codes:
            targets = targets[:limit_codes]

        updated = 0
        skipped = 0
        warned: List[str] = []
        samples: List[Dict[str, Any]] = []
        batch: List[Tuple[float, float, float, str, str]] = []
        for code in targets:
            rows = _rows_for_code(conn, code, as_of, days)
            if len(rows) < 2:
                skipped += 1
                continue
            scaled = _factor_series(
                [(str(row[0]), float(row[1] or 0), float(row[2] or 0), row[4], row[5]) for row in rows]
            )
            # low 用同一因子缩放
            for row, item in zip(rows, scaled):
                low = row[3]
                low_adj = round(float(low) * item["factor"], 4) if low else None
                batch.append((item["close_adj"], item["high_adj"], low_adj, code, item["date"]))
                if item["factor"] and abs(item["factor"] - 1.0) > 0.30:
                    if len(warned) < 10:
                        warned.append(f"{code} {item['date']} 复权因子 {item['factor']:.3f}（除权/送转或数据跳变）")
            if dry_run and len(samples) < 3:
                first, last = scaled[0], scaled[-1]
                samples.append(
                    {
                        "code": code,
                        "first_date": first["date"],
                        "raw_close": round(float(rows[0][1] or 0), 2),
                        "adj_close": first["close_adj"],
                        "last_date": last["date"],
                        "last_adj": last["close_adj"],
                    }
                )
            if not dry_run and len(batch) >= 5000:
                conn.executemany(
                    "update stock_daily set close_adj = ?, high_adj = ?, low_adj = ? where code = ? and date = ?",
                    batch,
                )
                updated += len(batch)
                batch.clear()
        if not dry_run and batch:
            conn.executemany(
                "update stock_daily set close_adj = ?, high_adj = ?, low_adj = ? where code = ? and date = ?",
                batch,
            )
            updated += len(batch)
        if not dry_run:
            conn.commit()
    finally:
        conn.close()

    return {
        "as_of": as_of,
        "days": days,
        "codes": len(targets),
        "updated_rows": updated,
        "skipped_codes": skipped,
        "dry_run": dry_run,
        "warnings": warned,
        "samples": samples,
        "duration_ms": int((time.time() - started) * 1000),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="回填 stock_daily 前复权价格（离线）")
    parser.add_argument("--db", default=None)
    parser.add_argument("--as-of", default=None)
    parser.add_argument("--days", type=int, default=400)
    parser.add_argument("--codes", default=None, help="只处理这些代码（逗号分隔）")
    parser.add_argument("--limit-codes", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    codes = [item.strip() for item in (args.codes or "").split(",") if item.strip()] or None
    result = backfill(
        db_path=Path(args.db) if args.db else None,
        as_of=args.as_of,
        days=args.days,
        codes=codes,
        dry_run=args.dry_run,
        limit_codes=args.limit_codes,
    )
    print(
        f"[adj] as_of={result['as_of']} 代码 {result['codes']} 只 "
        f"更新 {result['updated_rows']} 行 跳过 {result['skipped_codes']} "
        f"({result['duration_ms']}ms){' [dry-run]' if result['dry_run'] else ''}"
    )
    for sample in result["samples"]:
        print("  样本:", sample)
    for line in result["warnings"]:
        print("  [warn]", line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
