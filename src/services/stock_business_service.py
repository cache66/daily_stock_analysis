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

DOMESTIC_KEYS = ("境内", "国内", "中国大陆", "内销", "华东", "华北", "区内", "区外", "省内", "省外")
OVERSEAS_KEYS = (
    "境外", "国外", "海外", "外销", "出口", "其他国家和地区",
    "亚洲", "欧洲", "美洲", "非洲", "大洋洲", "东南亚", "中东", "日韩", "欧美",
    "美国", "欧盟", "港澳台", "台湾", "香港", "澳门",
)
AMBIGUOUS_REGION_KEYS = ("合计", "总计", "其他", "未分类", "抵消", "内部抵销", "分部间")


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
    for key in AMBIGUOUS_REGION_KEYS:
        if key in text:
            return None
    # 「按地区分类」里未标海外/合计的中文区域（如广西区外、省级销售区）
    # 按境内计；否则这类国内分区会被整块归到「其他/未归类」。
    return "domestic" if text else None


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


def _refresh_region_ratios(payload: Dict[str, Any]) -> Dict[str, Any]:
    """按名称重算境内/境外占比，兼容旧缓存里「广西区外/区内」被归到其他的口径。"""
    rows = payload.get("region")
    if not rows:
        return payload
    domestic = overseas = 0.0
    for row in rows:
        ratio = _num(row.get("ratio"))
        if ratio is None:
            continue
        kind = _match_region(row.get("name"))
        if kind == "domestic":
            domestic += ratio
        elif kind == "overseas":
            overseas += ratio
    payload["domestic_ratio"] = round(domestic, 4)
    payload["overseas_ratio"] = round(overseas, 4)
    return payload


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
    latest = max((row["report_date"] for row in rows if row["kind"] == "按产品分类"), default="")
    top_products = [
        {"name": row["name"], "ratio": round(row["ratio"], 4)}
        for row in rows
        if row["kind"] == "按产品分类" and row["report_date"] == latest and row["ratio"]
    ]
    top_products.sort(key=lambda item: -item["ratio"])
    return {
        **mix,
        "top_products": top_products[:4],
        "product_report_date": latest or None,
    }


def load_business(code: str, *, refresh: bool = False) -> Dict[str, Any]:
    """个股业务画像；读缓存优先，缓存过期才联网（失败降级，不抛异常）。"""
    key = str(code or "").zfill(6)
    path = _cache_path(key)
    payload: Optional[Dict[str, Any]] = None
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = None
        if not isinstance(payload, dict):
            payload = None
        if payload and not refresh:
            ttl = CACHE_TTL_DAYS if payload.get("status") == "ok" else FAILED_TTL_DAYS
            try:
                age_days = (datetime.now() - datetime.fromisoformat(str(payload.get("checked_at") or payload.get("updated_at")))).days
            except (TypeError, ValueError):
                age_days = None
            if age_days is not None and 0 <= age_days < ttl:
                return _refresh_region_ratios(payload)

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

    now = datetime.now().isoformat(timespec="seconds")
    previous = payload or {}
    fresh_main = bool(main.get("main_business"))
    fresh_segments = bool(segments.get("region") or segments.get("top_products"))
    retained = []
    if not fresh_main and previous.get("main_business"):
        main = {key: previous.get(key) for key in ("main_business", "products")}
        retained.append("主营介绍")
    if not fresh_segments and (previous.get("region") or previous.get("top_products")):
        segments = {key: previous.get(key) for key in (
            "region", "top_products", "product_report_date", "domestic_ratio", "overseas_ratio", "report_date",
        )}
        retained.append("主营构成")
    has_data = bool(main.get("main_business") or segments.get("region") or segments.get("top_products"))
    payload = {
        "code": key,
        "status": "stale" if retained else ("ok" if has_data and not reasons else "limited"),
        "reason": "；".join(reasons),
        "main_business": main.get("main_business") or "",
        "products": main.get("products") or [],
        "top_products": segments.get("top_products") or [],
        "product_report_date": segments.get("product_report_date"),
        "region": segments.get("region") or [],
        "domestic_ratio": segments.get("domestic_ratio"),
        "overseas_ratio": segments.get("overseas_ratio"),
        "report_date": segments.get("report_date"),
        "main_updated_at": now if fresh_main else previous.get("main_updated_at") or previous.get("updated_at"),
        "segments_updated_at": now if fresh_segments else previous.get("segments_updated_at") or previous.get("updated_at"),
        "updated_at": now if fresh_main or fresh_segments else previous.get("updated_at") or now,
        "source": "ths_zyjs + eastmoney_zygc",
    }
    if retained:
        # 各来源独立保旧、独立标采集日；不能一边成功就擦掉另一边的已有资料。
        payload["reason"] = "刷新失败，沿用旧" + "/".join(retained) + "；" + (payload["reason"] or "来源未返回数据")
        payload["checked_at"] = now
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:  # noqa: BLE001 - 写缓存失败不影响返回
        logger.warning("业务画像缓存写入失败 %s: %s", key, exc)
    return _refresh_region_ratios(payload)


def cached_business(code: str) -> Dict[str, Any]:
    """只读缓存、绝不联网：拿不到就返回空 dict。

    页面组合用它；采集脚本应走 load_business，让过期检查真正生效。
    """
    path = _cache_path(str(code or "").zfill(6))
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return _refresh_region_ratios(payload) if isinstance(payload, dict) else {}
