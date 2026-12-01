# -*- coding: utf-8 -*-
"""个股「做什么 + 内外销结构」：回答热榜里「这公司到底干啥、订单在国内还是国外」。

用户口径（2026-12-01）：「这里面有股票，我希望知道这些订单是国内还是国外多一点，
比如有些公司就是国外的，比如新易盛」「比如今天的超声电子，这个公司干啥的，
服务什么地方」。

数据来源（都是低频的半年度/年度披露，缓存 30 天）：

1. 同花顺主营介绍 `stock_zyjs_ths`：主营业务一句话 + 产品类型/产品名称；
2. 东财主营构成 `stock_zygc_em`：按产品/按地区的收入占比，取最新报告期。

只做「客观转述」：不带评价、不推断订单归属，境外占比直接取披露的「境外收入占比」。
拿不到就返回 ``status=limited`` 并写明原因，不编内容。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "business"
CACHE_TTL_DAYS = 30
# 抓不到时也用一份短缓存挡 1 天，避免热榜每小时刷新都去重试一遍
FAILED_TTL_DAYS = 1
MAIN_BUSINESS_MAX = 60

DOMESTIC_KEYS = ("境内", "国内", "中国大陆", "内销", "华东", "华北")
OVERSEAS_KEYS = ("境外", "国外", "海外", "外销", "出口", "其他国家和地区")


def _cache_path(code: str) -> Path:
    return CACHE_DIR / f"{str(code).zfill(6)}.json"


def _market_symbol(code: str) -> str:
    text = str(code or "").zfill(6)
    if text.startswith(("6", "9")):
        return f"SH{text}"
    if text.startswith(("4", "8")) or text.startswith("920"):
        return f"BJ{text}"
    return f"SZ{text}"


def _num(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _match_region(name: Any) -> Optional[str]:
    text = str(name or "")
    for key in OVERSEAS_KEYS:
        if key in text:
            return "overseas"
    for key in DOMESTIC_KEYS:
        if key in text:
            return "domestic"
    return None


def region_mix(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """把「按地区分类」的收入占比合成境内/境外两组。

    只认最新报告期；比例口径直接用披露的收入占比（``收入比例``，已是 0~1）。
    """
    latest = ""
    for row in rows:
        if str(row.get("kind") or "") not in ("", "按地区分类"):
            continue
        date = str(row.get("report_date") or "")
        if date > latest:
            latest = date
    result: List[Dict[str, Any]] = []
    domestic = 0.0
    overseas = 0.0
    for row in rows:
        if str(row.get("kind") or "") not in ("", "按地区分类"):
            continue
        if str(row.get("report_date") or "") != latest:
            continue
        ratio = _num(row.get("ratio"))
        if ratio is None:
            continue
        name = str(row.get("name") or "").strip()
        kind = _match_region(name)
        result.append({"name": name, "ratio": round(ratio, 4), "kind": kind})
        if kind == "domestic":
            domestic += ratio
        elif kind == "overseas":
            overseas += ratio
    return {
        "report_date": latest or None,
        "region": result,
        "domestic_ratio": round(domestic, 4) if result else None,
        "overseas_ratio": round(overseas, 4) if result else None,
    }


def _fetch_main_business(code: str) -> Dict[str, Any]:
    import akshare as ak

    frame = ak.stock_zyjs_ths(symbol=str(code).zfill(6))
    if frame is None or len(frame) == 0:
        return {}
    row = frame.iloc[0]
    text = str(row.get("主营业务") or "").strip()
    products = str(row.get("产品类型") or row.get("产品名称") or "").strip()
    return {
        "main_business": text[:MAIN_BUSINESS_MAX] + ("…" if len(text) > MAIN_BUSINESS_MAX else ""),
        "products": [item.strip() for item in products.replace("、", ",").split(",") if item.strip()][:6],
    }


def _fetch_segments(code: str) -> Dict[str, Any]:
    import akshare as ak

    frame = ak.stock_zygc_em(symbol=_market_symbol(code))
    if frame is None or len(frame) == 0:
        return {}
    rows: List[Dict[str, Any]] = []
    for _, item in frame.iterrows():
        rows.append(
            {
                "report_date": str(item.get("报告日期") or ""),
                "kind": str(item.get("分类类型") or ""),
                "name": str(item.get("主营构成") or ""),
                "ratio": _num(item.get("收入比例")),
            }
        )
    mix = region_mix([row for row in rows if row["kind"] == "按地区分类"])
    latest = mix.get("report_date") or ""
    top_products = [
        {"name": row["name"], "ratio": round(row["ratio"], 4)}
        for row in rows
        if row["kind"] == "按产品分类" and row["report_date"] == latest and row["ratio"]
    ]
    top_products.sort(key=lambda item: -item["ratio"])
    return {
        **mix,
        "top_products": top_products[:4],
    }


def load_business(code: str, *, refresh: bool = False) -> Dict[str, Any]:
    """个股业务画像；读缓存优先，缓存过期才联网（失败降级，不抛异常）。"""
    key = str(code or "").zfill(6)
    path = _cache_path(key)
    payload: Optional[Dict[str, Any]] = None
    if path.is_file() and not refresh:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = None
        if payload:
            ttl = CACHE_TTL_DAYS if payload.get("status") == "ok" else FAILED_TTL_DAYS
            try:
                age_days = (datetime.now() - datetime.fromisoformat(str(payload.get("updated_at")))).days
            except (TypeError, ValueError):
                age_days = None
            if age_days is not None and age_days < ttl:
                return payload

    main: Dict[str, Any] = {}
    segments: Dict[str, Any] = {}
    reasons: List[str] = []
    try:
        main = _fetch_main_business(key)
    except Exception as exc:  # noqa: BLE001 - 主营介绍失败不影响地区占比
        reasons.append(f"主营介绍: {type(exc).__name__}: {str(exc)[:60]}")
    try:
        segments = _fetch_segments(key)
    except Exception as exc:  # noqa: BLE001
        reasons.append(f"主营构成: {type(exc).__name__}: {str(exc)[:60]}")

    has_data = bool(main.get("main_business") or segments.get("region"))
    payload = {
        "code": key,
        "status": "ok" if has_data else "limited",
        "reason": "；".join(reasons) if not has_data else "",
        "main_business": main.get("main_business") or "",
        "products": main.get("products") or [],
        "top_products": segments.get("top_products") or [],
        "region": segments.get("region") or [],
        "domestic_ratio": segments.get("domestic_ratio"),
        "overseas_ratio": segments.get("overseas_ratio"),
        "report_date": segments.get("report_date"),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "source": "ths_zyjs + eastmoney_zygc",
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:  # noqa: BLE001 - 写缓存失败不影响返回
        logger.warning("业务画像缓存写入失败 %s: %s", key, exc)
    return payload


def cached_business(code: str) -> Dict[str, Any]:
    """只读缓存、绝不联网：拿不到就返回空 dict。

    热榜构建用它，避免每小时刷新时再打一遍东财/同花顺。
    """
    path = _cache_path(str(code or "").zfill(6))
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}
