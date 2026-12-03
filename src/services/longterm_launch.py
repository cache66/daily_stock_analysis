# -*- coding: utf-8 -*-
"""长线「启动痕迹」判定：没有启动的业绩改善票，不放进 ⑦ 长线区。

用户口径（2026-12-02）：广汇能源这类 2025/2026 几乎没涨、长期横盘的票，
哪怕业绩连续改善、最近有几根小阳线，也不算「有新变化」；生益科技这种刚从
深度回撤里走出连续放量长阳/涨停的，才可以观察。所以长线区不能只看财报，
必须先过一道价格启动闸门：

- **启动（launch）**：站上 MA20，且满足下面任一条
  - 近 10 日 ≥8% 且近 5 日 ≥5%（近期在加速）；
  - 近 10 日 ≥10% 且近 5 日 ≥0（十天里涨过一波，最近横住也算）；
  - 近 10 日 ≥7 天上涨、累计 ≥5%、单日最大 ≤6%、单日最大回撤 ≥-3%
    （独立小阳线，不靠一根大阳线）；
  - 近 10 日出现过 ≥9.5% 的涨停/长阳，且近 5 日 ≥5%（脉冲启动）。
- **已加速（extended）**：满足启动，但近 5 日 ≥30% 或近 10 日 ≥50%，
  只观察、不追高。
- **无启动（none）**：不满足上述条件，长线区隐藏；等它真正走出独立小阳线
  再重新出现。保留跟踪记录，不删库。
- **数据不足（unknown）**：本地行情不够或太旧，不据此隐藏，避免把缺数当没启动。

这里只用本地 ``stock_daily``（优先复权收盘价），不联网；阈值可以在
``config/workbench_longterm.json`` 的 ``launch`` 段覆盖。
"""

from __future__ import annotations

import os
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "stock_analysis.db"
CONFIG_PATH = PROJECT_ROOT / "config" / "workbench_longterm.json"

DEFAULT_LAUNCH_CFG: Dict[str, float] = {
    "ret10_min": 8.0,
    "ret5_confirm_min": 5.0,
    "ret10_steady_min": 10.0,
    "up_days10_min": 7,
    "small_ret10_min": 5.0,
    "small_gain_max": 6.0,
    "small_loss_max": -3.0,
    "limit_up_gain_min": 9.5,
    "limit_up_ret5_min": 5.0,
    "extended_ret5": 30.0,
    "extended_ret10": 50.0,
    "stale_days_max": 10,
    "min_bars": 25,
}


def load_launch_cfg(path: Optional[Path] = None) -> Dict[str, float]:
    """读 ``config/workbench_longterm.json`` 的 ``launch`` 段；坏配置回退默认值。"""
    cfg = dict(DEFAULT_LAUNCH_CFG)
    try:
        import json

        payload = json.loads(Path(path or CONFIG_PATH).read_text(encoding="utf-8"))
        override = payload.get("launch") or {}
        for key in cfg:
            if key in override and override[key] is not None:
                cfg[key] = float(override[key])
    except (OSError, ValueError, TypeError):
        pass
    return cfg


def _db_path(db_path: Optional[Path] = None) -> Path:
    if db_path is not None:
        return Path(db_path)
    return Path(os.getenv("DATABASE_PATH", str(DEFAULT_DB_PATH)))


def _load_bars(code: str, as_of: str, db_path: Optional[Path] = None) -> list[tuple[str, float, float]]:
    """取 ``as_of`` 及之前的日线（date, 复权收盘, 成交额），按日期升序。"""
    path = _db_path(db_path)
    if not path.is_file():
        return []
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
            rows = conn.execute(
                "select date, close_adj, close, amount from stock_daily "
                "where code = ? and date <= ? order by date",
                (code, as_of),
            ).fetchall()
    except sqlite3.Error:
        return []
    bars: list[tuple[str, float, float]] = []
    for raw_date, close_adj, close, amount in rows:
        price = close_adj if close_adj not in (None, 0) else close
        try:
            value = float(price or 0)
            turnover = float(amount or 0)
        except (TypeError, ValueError):
            continue
        if value > 0:
            bars.append((str(raw_date), value, turnover))
    return bars


def _pct(values: Sequence[float], index: int) -> Optional[float]:
    if index <= 0 or index >= len(values):
        return None
    prev = values[index - 1]
    if prev <= 0:
        return None
    return (values[index] / prev - 1.0) * 100.0


def _ret(closes: Sequence[float], days: int) -> Optional[float]:
    if len(closes) <= days:
        return None
    base = closes[-1 - days]
    if base <= 0:
        return None
    return (closes[-1] / base - 1.0) * 100.0


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def assess_launch(
    closes: Sequence[float],
    amounts: Sequence[float],
    last_date: str,
    as_of: str,
    cfg: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """纯函数：按收盘/成交额序列判启动状态（便于单测）。"""
    conf = {**DEFAULT_LAUNCH_CFG, **(cfg or {})}
    if len(closes) < int(conf["min_bars"]):
        return {
            "state": "unknown",
            "has_launch": False,
            "data_status": "insufficient",
            "reason": f"本地日线只有 {len(closes)} 根，不足以判断启动痕迹",
        }
    try:
        if (date.fromisoformat(as_of) - date.fromisoformat(last_date)).days > int(conf["stale_days_max"]):
            return {
                "state": "unknown",
                "has_launch": False,
                "data_status": "stale",
                "reason": f"最新日线停在 {last_date}，距 {as_of} 超过 {int(conf['stale_days_max'])} 天",
            }
    except ValueError:
        pass

    ret5 = _ret(closes, 5)
    ret10 = _ret(closes, 10)
    ret20 = _ret(closes, 20)
    ret60 = _ret(closes, 60)
    ret120 = _ret(closes, 120)

    ma20 = _mean(closes[-20:])
    ma60 = _mean(closes[-60:]) if len(closes) >= 60 else None
    ma20_prev = _mean(closes[-25:-5]) if len(closes) >= 25 else None
    ma20_slope = (ma20 / ma20_prev - 1.0) * 100.0 if ma20_prev and ma20_prev > 0 else None
    close = closes[-1]
    above_ma20 = close > ma20
    ma20_above_ma60 = bool(ma60 and ma20 > ma60)

    pcts = [p for p in (_pct(closes, i) for i in range(len(closes) - 10, len(closes))) if p is not None]
    up_days10 = sum(1 for p in pcts if p > 0)
    max_gain10 = max(pcts) if pcts else 0.0
    max_loss10 = min(pcts) if pcts else 0.0

    amt5 = _mean([v for v in amounts[-5:] if v])
    amt20 = _mean([v for v in amounts[-20:] if v])
    amt5_20 = (amt5 / amt20) if amt20 > 0 else None

    strength = bool(
        ret10 is not None
        and ret5 is not None
        and (
            (ret10 >= float(conf["ret10_min"]) and ret5 >= float(conf["ret5_confirm_min"]))
            or (ret10 >= float(conf["ret10_steady_min"]) and ret5 >= 0)
            or (
                up_days10 >= int(conf["up_days10_min"])
                and ret10 >= float(conf["small_ret10_min"])
                and max_gain10 <= float(conf["small_gain_max"])
                and max_loss10 >= float(conf["small_loss_max"])
            )
            or (
                max_gain10 >= float(conf["limit_up_gain_min"])
                and ret5 >= float(conf["limit_up_ret5_min"])
            )
        )
    )
    long_flat = bool(
        ret20 is not None
        and ret60 is not None
        and ret120 is not None
        and abs(ret20) <= 8
        and abs(ret60) <= 8
        and abs(ret120) <= 12
    )
    launched = bool(strength and above_ma20)
    extended = bool(
        launched
        and (
            (ret5 is not None and ret5 >= float(conf["extended_ret5"]))
            or (ret10 is not None and ret10 >= float(conf["extended_ret10"]))
        )
    )

    metrics = {
        "ret5_pct": round(ret5, 2) if ret5 is not None else None,
        "ret10_pct": round(ret10, 2) if ret10 is not None else None,
        "ret20_pct": round(ret20, 2) if ret20 is not None else None,
        "ret60_pct": round(ret60, 2) if ret60 is not None else None,
        "ret120_pct": round(ret120, 2) if ret120 is not None else None,
        "up_days10": up_days10,
        "max_gain10_pct": round(max_gain10, 2),
        "max_loss10_pct": round(max_loss10, 2),
        "ma20": round(ma20, 2),
        "ma60": round(ma60, 2) if ma60 else None,
        "above_ma20": above_ma20,
        "ma20_above_ma60": ma20_above_ma60,
        "ma20_slope5_pct": round(ma20_slope, 2) if ma20_slope is not None else None,
        "amt5_20": round(amt5_20, 2) if amt5_20 is not None else None,
        "long_flat": long_flat,
        "last_date": last_date,
    }
    if launched:
        state = "extended" if extended else "launch"
        reason = (
            f"近10日 {ret10:+.1f}%、近5日 {ret5:+.1f}%，10日 {up_days10} 天上涨，"
            f"站上 MA20"
        )
        if extended:
            reason += "；已加速，等回踩不追高"
        return {"state": state, "has_launch": True, "data_status": "ok", "reason": reason, **metrics}

    pieces = [
        f"近10日 {ret10:+.1f}%" if ret10 is not None else "近10日数据不足",
        f"10日仅 {up_days10} 天上涨",
    ]
    if not above_ma20:
        pieces.append("收盘未站上 MA20")
    elif ma20_slope is not None and ma20_slope <= 0:
        pieces.append("MA20 仍在下行")
    if long_flat:
        pieces.append("近 120 日长期横盘，没有趋势")
    if max_gain10 < float(conf["small_gain_max"]):
        pieces.append("没有放量长阳/涨停")
    return {
        "state": "none",
        "has_launch": False,
        "data_status": "ok",
        "reason": "，".join(pieces) + "；业绩好不等于会涨",
        **metrics,
    }


def launch_metrics(
    code: str,
    as_of: str,
    *,
    db_path: Optional[Path] = None,
    cfg: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """单票启动痕迹；读本地行情库，只读。"""
    bars = _load_bars(code, as_of, db_path)
    if not bars:
        return {
            "state": "unknown",
            "has_launch": False,
            "data_status": "missing",
            "reason": "本地没有该票日线，无法判断启动痕迹",
        }
    closes = [item[1] for item in bars]
    amounts = [item[2] for item in bars]
    return assess_launch(closes, amounts, bars[-1][0], as_of, cfg or load_launch_cfg())


def price_stamp(codes: Sequence[str], as_of: str, db_path: Optional[Path] = None) -> str:
    """行情输入指纹：这批票在 ``as_of`` 前的最新日线日期。

    加进长线区缓存指纹：当天收盘后拿到新日线才重算，否则白天复用夜间结果。
    """
    if not codes:
        return ""
    path = _db_path(db_path)
    if not path.is_file():
        return ""
    placeholders = ",".join("?" * len(codes))
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
            row = conn.execute(
                f"select max(date) from stock_daily where code in ({placeholders}) and date <= ?",
                [*codes, as_of],
            ).fetchone()
    except sqlite3.Error:
        return ""
    return str(row[0] or "") if row else ""
