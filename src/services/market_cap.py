# -*- coding: utf-8 -*-
"""流通市值快照（小盘过滤用，只做「盘子不能大」这一件事）。

行情库 ``stock_daily`` 只有价量，没有市值；超跌反弹必须排掉大票/机构股，
否则「跌得多也不弹」。这里用新浪行情中心的 A 股快照（含 ``nmc`` 流通市值、
``turnoverratio`` 换手率）落一份本地快照，扫描时按日期取最近一份。

- ``refresh()``：抓全市场（约 5,600 只，80 条/页，~15 秒），写 ``snapshot_YYYYMMDD.json``
- ``load()``：取不晚于 ``as_of`` 的最近快照；超过 ``max_age_days`` 天视为不可用
- 没有快照时扫描侧只跳过「按市值过滤」的两类触发，并写明原因（不猜、不放宽）

数据是**未复权收盘**的市场快照，只用来做规模/换手过滤，不参与价格判定。
"""

from __future__ import annotations

import json
import time
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_DIR = ROOT / "data" / "cache" / "market_cap"

_SINA_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeData?page={page}&num=80&sort=changepercent&asc=0"
    "&node=hs_a&symbol=&_s_r_a=page"
)
_HEADERS = {
    "Referer": "https://finance.sina.com.cn",
    "User-Agent": "Mozilla/5.0 (compatible; daily-stock-analysis/1.0)",
}
_PAGE_LIMIT = 80
_MAX_PAGES = 90


def _snapshot_path(as_of: str, directory: Optional[Path] = None) -> Path:
    return Path(directory or SNAPSHOT_DIR) / f"snapshot_{str(as_of).replace('-', '')}.json"


def refresh(
    as_of: Optional[str] = None,
    *,
    directory: Optional[Path] = None,
    timeout: float = 20.0,
    sleep_seconds: float = 0.15,
) -> Path:
    """抓一份全市场快照并落盘（失败抛异常，由调用方决定是否降级）。"""
    as_of = as_of or date.today().isoformat()
    rows: Dict[str, Dict[str, Any]] = {}
    for page in range(1, _MAX_PAGES + 1):
        request = urllib.request.Request(_SINA_URL.format(page=page), headers=_HEADERS)
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 固定 https 域名
            payload = json.loads(response.read().decode("utf-8"))
        if not payload:
            break
        for item in payload:
            code = str(item.get("code") or "")
            if not code:
                continue
            nmc_wan = item.get("nmc")
            rows[code] = {
                "name": item.get("name"),
                # 流通市值：万元 → 亿元，保留两位
                "nmc_yi": round(float(nmc_wan) / 10000.0, 2) if nmc_wan else None,
                "turnover_pct": item.get("turnoverratio"),
                "amount": item.get("amount"),
                "pct_chg": item.get("changepercent"),
            }
        if len(payload) < _PAGE_LIMIT:
            break
        time.sleep(sleep_seconds)
    if not rows:
        raise RuntimeError("新浪行情快照为空，未写入")
    target = _snapshot_path(as_of, directory)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "as_of": as_of,
                "generated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                "count": len(rows),
                "rows": rows,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return target


def load(
    as_of: str, *, directory: Optional[Path] = None, max_age_days: int = 10
) -> Tuple[Dict[str, Dict[str, Any]], Optional[str]]:
    """取不晚于 ``as_of`` 的最近快照；返回 ``(rows, 快照日期)``。

    没有可用快照时返回 ``({}, None)``——调用方必须显式说明「未按市值过滤」，
    不能悄悄放行或悄悄全过滤。
    """
    folder = Path(directory or SNAPSHOT_DIR)
    if not folder.is_dir():
        return {}, None
    compact = str(as_of).replace("-", "")
    candidates = sorted(item for item in folder.glob("snapshot_*.json") if item.stem[9:] <= compact)
    if not candidates:
        return {}, None
    path = candidates[-1]
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}, None
    snapshot_date = payload.get("as_of") or path.stem[9:]
    try:
        gap = (
            datetime.strptime(str(as_of), "%Y-%m-%d")
            - datetime.strptime(str(snapshot_date), "%Y-%m-%d")
        ).days
    except ValueError:
        gap = 999
    if gap > max_age_days:
        return {}, None
    rows = payload.get("rows") or {}
    return rows, str(snapshot_date)


def nmc_yi(rows: Dict[str, Dict[str, Any]], code: str) -> Optional[float]:
    """流通市值（亿元）；缺失返回 None（不当作 0，避免把未知当小盘）。"""
    item = rows.get(str(code))
    if not item:
        return None
    value = item.get("nmc_yi")
    return float(value) if value else None
