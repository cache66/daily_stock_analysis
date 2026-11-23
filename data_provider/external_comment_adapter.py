# -*- coding: utf-8 -*-
"""B3 外部能力试接：东财「千股千评」市场关注度快照（受限 adapter）。

定位（见 `docs/个人策略文档/个人投研工作台重构方案.md` §8.5 B3）：

- **只读、只展示**：给研究案补一个「市场关注度」参照维度，不写 `research_tracks`、
  不参与判定、不影响建案/复核；
- **可关闭回退**：`EXTERNAL_COMMENT_ENABLED=false` 时读层直接返回 disabled；
- **受限**：一次全市场调用（akshare `stock_comment_em`），按交易日缓存到
  `data/cache/external_comment/comment_<YYYYMMDD>.json`，读层只读缓存、不联网；
- **失败降级**：任何异常都降级为 `status=unavailable` 并带原因，不抛给调用方。

字段口径（东财原始列 → 本地键）：

| 原始列 | 本地键 | 说明 |
| --- | --- | --- |
| 关注指数 | `attention` | 0-100，越高越受关注 |
| 机构参与度 | `inst_participation` | 0-1 |
| 综合得分 | `score` | 0-100 |
| 主力成本 | `main_cost` | 元 |
| 目前排名 | `rank` | 全市场排名 |
| 涨跌幅 | `chg_pct` | % |

注意：这些是**当日截面**指标，不能反推历史；跨日比较要按各自快照文件对齐。
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "external_comment"
SOURCE = "eastmoney_stock_comment"
MIN_ROWS_COMPLETE = 1000


def _num(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return round(number, 4)


def cache_path(trade_date: str) -> Path:
    return CACHE_DIR / f"comment_{trade_date.replace('-', '')}.json"


def normalize(dataframe: Any) -> Dict[str, Any]:
    """把 akshare DataFrame 标准化成 ``{code: {...}}``；缺列不报错，缺值记 None。"""
    rows: Dict[str, Dict[str, Any]] = {}
    if dataframe is None or getattr(dataframe, "empty", True):
        return {"rows": rows, "trade_date": None}
    columns = {str(col): col for col in dataframe.columns}
    required = ("代码", "关注指数")
    if any(name not in columns for name in required):
        raise ValueError(f"千股千评缺少必需列：{sorted(set(required) - set(columns))}")

    def cell(record: Any, name: str) -> Any:
        column = columns.get(name)
        return None if column is None else record.get(column)

    trade_dates = set()
    for record in dataframe.to_dict("records"):
        code = str(cell(record, "代码") or "").strip()
        if not code:
            continue
        trade_date = str(cell(record, "交易日") or "").strip()[:10]
        if trade_date:
            trade_dates.add(trade_date)
        rows[code] = {
            "name": str(cell(record, "名称") or "").strip() or None,
            "attention": _num(cell(record, "关注指数")),
            "inst_participation": _num(cell(record, "机构参与度")),
            "score": _num(cell(record, "综合得分")),
            "main_cost": _num(cell(record, "主力成本")),
            "rank": _num(cell(record, "目前排名")),
            "chg_pct": _num(cell(record, "涨跌幅")),
        }
    trade_date = max(trade_dates) if trade_dates else None
    return {"rows": rows, "trade_date": trade_date}


def fetch_and_cache(*, sleep_seconds: float = 0.0) -> Dict[str, Any]:
    """抓一次全市场快照并写缓存；失败返回 ``unavailable`` 而不抛异常。"""
    started = time.time()
    try:
        import akshare as ak

        if sleep_seconds:
            time.sleep(sleep_seconds)
        frame = ak.stock_comment_em()
        normalized = normalize(frame)
    except Exception as exc:  # noqa: BLE001 - 外部能力失败必须降级
        logger.warning("千股千评抓取失败: %s", exc)
        return {
            "status": "unavailable",
            "source": SOURCE,
            "reason": f"{type(exc).__name__}: {exc}"[:200],
            "elapsed_ms": int((time.time() - started) * 1000),
        }

    rows = normalized["rows"]
    trade_date = normalized.get("trade_date") or datetime.now().date().isoformat()
    quality = "complete" if len(rows) >= MIN_ROWS_COMPLETE else "partial"
    payload = {
        "status": "ok",
        "source": SOURCE,
        "trade_date": trade_date,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "rows_total": len(rows),
        "quality": quality,
        "elapsed_ms": int((time.time() - started) * 1000),
        "rows": rows,
        "limitation": (
            "千股千评是当日截面关注度，不能反推历史；跨日比较需按各自快照对齐；"
            "只作参照，不进入判定"
        ),
    }
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_path(trade_date).write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
    except OSError as exc:  # noqa: BLE001 - 写缓存失败不影响返回值
        logger.warning("千股千评缓存写入失败: %s", exc)
    return {key: value for key, value in payload.items() if key != "rows"} | {"rows_kept": len(rows)}


def load_cached(trade_date: str) -> Optional[Dict[str, Any]]:
    path = cache_path(trade_date)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def latest_cached(on_or_before: str) -> Optional[Dict[str, Any]]:
    """取不晚于指定日期的最近一份快照（含其 trade_date）。"""
    if not CACHE_DIR.is_dir():
        return None
    limit = on_or_before.replace("-", "")
    candidates = sorted(
        path for path in CACHE_DIR.glob("comment_*.json") if path.stem.split("_")[-1] <= limit
    )
    for path in reversed(candidates):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        payload.setdefault("trade_date", path.stem.split("_")[-1])
        return payload
    return None


def attention_for(codes: Any, on_or_before: str) -> Dict[str, Any]:
    """给一批代码取关注度（只读缓存）；没有缓存时返回 ``disabled/unavailable`` 说明。"""
    snapshot = latest_cached(on_or_before)
    if not snapshot:
        return {
            "status": "pending",
            "reason": "无千股千评快照（运行 scripts/external_signal_snapshot.py）",
            "by_code": {},
        }
    rows = snapshot.get("rows") or {}
    by_code = {}
    for code in codes:
        row = rows.get(str(code))
        if row:
            by_code[str(code)] = row
    return {
        "status": snapshot.get("status") or "ok",
        "trade_date": snapshot.get("trade_date"),
        "quality": snapshot.get("quality"),
        "source": snapshot.get("source"),
        "generated_at": snapshot.get("generated_at"),
        "by_code": by_code,
        "limitation": snapshot.get("limitation"),
    }
