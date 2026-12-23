# -*- coding: utf-8 -*-
"""热榜与涨停共用的公司线索：只读已有资料，不评分、不建研究案。

重复上榜按近30自然日本地有效快照逐日去重；新闻只作待核验线索，不能推断客户关系。
本模块的批量补采仅由夜间脚本显式调用 refresh_company_sources，首页组合默认不联网。
"""
from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional, Sequence
from urllib.parse import urlparse

from src.services.profile_card_service import _earnings_section
from src.services.stock_business_service import cached_business, load_business

logger = logging.getLogger(__name__)
CACHE_ROOT = Path(__file__).resolve().parents[2] / "data" / "cache"
LOOKBACK_DAYS = 30
MAX_CLUES = 2
FINANCIAL_MAX_AGE_DAYS = 7
STOCK_NEWS_DIR = "company_news"  # 与 scan_triggers 的 stock_news/<日期>/<代码>.json 区分
STOCK_NEWS_MAX_ITEMS = 120
STOCK_NEWS_FETCH_DELAY = 0.2
STOCK_NEWS_REQUEST_TIMEOUT = 8.0
STOCK_NEWS_BUDGET_SECONDS = 180
CUSTOMER_ORDER_TERMS = (
    "客户", "订单", "中标", "合同", "供货", "供应商", "采购", "签订", "签署",
    "定点", "量产", "交付", "入围", "配套",
)
# 异动公告常写「没有任何应披露而未披露的协议、合同」；这是模板否认，不是订单线索。
BOILERPLATE_DENIALS = ("未披露", "应披露而未披露", "没有任何根据", "不存在应披露")
NAME_SUFFIXES = ("股份有限公司", "有限公司", "控股集团", "集团", "控股", "股份", "科技")
SENTENCE_SPLIT = re.compile(r"[。！？!?；;\n]+")


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}  # 首次运行/该票没有缓存是正常缺口，不在日志里刷警告。
    except (OSError, ValueError) as exc:
        logger.warning("公司线索快照不可读 %s: %s", path.name, exc)
        return {}
    return value if isinstance(value, dict) else {}


def _date(value: Any) -> str | None:
    try:
        return date.fromisoformat(str(value or "")[:10]).isoformat()
    except ValueError:
        return None


def _snapshots(folder: str, prefix: str, cutoff: str):
    since = (date.fromisoformat(cutoff) - timedelta(days=LOOKBACK_DAYS - 1)).isoformat()
    for path in sorted((CACHE_ROOT / folder).glob(f"{prefix}_*.json")):
        stamp = path.stem.removeprefix(prefix + "_")
        if len(stamp) != 8 or not stamp.isdigit():
            continue  # 不把 failed / state 等文件算作有效记录
        day = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}"
        if since <= day <= cutoff:
            payload = _read(path)
            if payload.get("status") == "ok" and payload.get("as_of") == day:
                yield day, payload


def _groups(sections: dict[str, Any]):
    review = sections.get("market_review") or {}
    hot = sections.get("hot_board") or {}
    return [
        (_date(review.get("as_of")), review.get("limit_up") or []),
        (_date(hot.get("as_of")), (hot.get("rows") or []) + (hot.get("up_rows") or [])),
    ]


def _history(cutoff: str) -> dict[str, Any]:
    hot, limit = {}, {}
    for day, payload in _snapshots("hot_board", "hot", cutoff):
        hot[day] = {str(row.get("code")) for row in (payload.get("rows") or []) + (payload.get("up_rows") or [])}
    for day, payload in _snapshots("market_review", "review", cutoff):
        # pool_index 覆盖展示名单以外的涨停票；炸板不能算涨停。
        codes = {str(row.get("code")) for row in payload.get("limit_up") or []}
        codes.update(str(code) for code, row in (payload.get("pool_index") or {}).items() if row.get("kind") == "limit_up")
        limit[day] = codes
    return {"hot": hot, "limit_up": limit}


def _news(cutoff: str) -> list[dict[str, Any]]:
    since = (date.fromisoformat(cutoff) - timedelta(days=LOOKBACK_DAYS - 1)).isoformat()
    items = []
    for _, payload in _snapshots("market_news", "news", cutoff):
        for row in payload.get("items") or []:
            published = _date(row.get("published_date") or row.get("published_at"))
            if published and since <= published <= cutoff:
                items.append({**row, "date": published})
    return sorted(items, key=lambda row: (row["date"], str(row.get("published_at") or "")), reverse=True)


def _stock_news_path(code: str) -> Path:
    return CACHE_ROOT / STOCK_NEWS_DIR / f"{str(code).zfill(6)}.json"


def load_stock_news(code: str, cutoff: str) -> list[dict[str, Any]]:
    """读个股新闻滚动缓存；只取截止日之前 30 自然日内的条目。"""
    payload = _read(_stock_news_path(code))
    since = (date.fromisoformat(cutoff) - timedelta(days=LOOKBACK_DAYS - 1)).isoformat()
    items = []
    for row in payload.get("items") or []:
        day = _date(row.get("date"))
        if day and since <= day <= cutoff:
            items.append(row)
    return sorted(
        items, key=lambda row: (row.get("date") or "", row.get("published_at") or ""), reverse=True
    )


def _fetch_stock_news_frame(code: str):
    """东财个股新闻（最近 10 条）；单独抽出来便于测试替换。"""
    import akshare as ak
    from data_provider.akshare_fetcher import akshare_call_with_timeout_retry

    return akshare_call_with_timeout_retry(
        ak.stock_news_em,
        symbol=str(code).zfill(6) if str(code).isdigit() else code,
        timeout=STOCK_NEWS_REQUEST_TIMEOUT,
        call_name=f"ak.stock_news_em:{code}",
        attempts=1,
    )


def _stock_news_items(frame) -> list[dict[str, Any]]:
    items = []
    for _, row in frame.iterrows():
        title = str(row.get("新闻标题") or "").strip()
        content = str(row.get("新闻内容") or "").strip()
        published = str(row.get("发布时间") or "").strip().replace("/", "-")
        day = _date(published)
        if not title or not day:
            continue
        items.append(
            {
                "title": title,
                "summary": content,
                "date": day,
                "published_at": published,
                "source": str(row.get("文章来源") or "东方财富"),
                "url": _clean_url(row.get("新闻链接")),
                "channel": "stock",
            }
        )
    return items


def _merge_stock_news(
    new_items: Sequence[dict[str, Any]],
    old_items: Sequence[dict[str, Any]],
    as_of: str,
) -> list[dict[str, Any]]:
    """新抓到的在前，保留旧条目；按标题+日期去重，只留近 30 日。"""
    cutoff = date.fromisoformat(as_of)
    since = (cutoff - timedelta(days=LOOKBACK_DAYS - 1)).isoformat()
    seen: set[tuple[str, str]] = set()
    merged = []
    for row in [*new_items, *old_items]:
        day = _date(row.get("date"))
        if not day or day < since or day > as_of:
            continue
        key = (re.sub(r"\s+", "", str(row.get("title") or "")), day)
        if not key[0] or key in seen:
            continue
        seen.add(key)
        merged.append(row)
    merged.sort(key=lambda row: (row.get("date") or "", row.get("published_at") or ""), reverse=True)
    return merged[:STOCK_NEWS_MAX_ITEMS]


def fetch_stock_news(code: str, *, as_of: str, force: bool = False) -> dict[str, Any]:
    """抓单票新闻并写滚动缓存；失败保留旧条目，只记录原因。"""
    path = _stock_news_path(code)
    cached = _read(path)
    if not force and cached.get("fetched_on") == as_of and cached.get("status") in ("ok", "empty"):
        return cached
    try:
        fresh = _stock_news_items(_fetch_stock_news_frame(code))
    except Exception as exc:  # noqa: BLE001 - 单票失败保留旧资料
        return {
            **cached,
            "code": str(code).zfill(6),
            "as_of": as_of,
            "fetched_on": as_of,
            "status": "failed",
            "reason": type(exc).__name__,
        }
    # 滚动合并不能把次日新抓到的旧闻伪装成复盘日已经采到的材料。
    fetched_at = datetime.now().isoformat(timespec="seconds")
    previous = cached.get("items") or []
    for row in previous:
        row.setdefault("first_seen_at", cached.get("fetched_at") or cached.get("fetched_on"))
    first_seen = {(r.get("title"), r.get("date")): r.get("first_seen_at") for r in previous}
    for row in fresh:
        row["first_seen_at"] = first_seen.get((row["title"], row["date"])) or fetched_at
    merged = _merge_stock_news(fresh, previous, as_of)
    payload = {
        "code": str(code).zfill(6),
        "as_of": as_of,
        "fetched_on": as_of,
        "fetched_at": fetched_at,
        "status": "ok" if merged else "empty",
        "reason": "" if merged else "近30日无个股新闻",
        "items": merged,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        logger.warning("个股新闻缓存写入失败 %s: %s", code, exc)
    return payload


def refresh_stock_news(
    codes: Sequence[str], as_of: str, *, force: bool = False
) -> list[str]:
    """夜间显式补个股新闻；单票失败只返回告警，不阻断其他票。"""
    unique = []
    for code in codes:
        value = str(code).strip()
        if value.isdigit() and len(value) <= 6:
            unique.append(value.zfill(6))
    unique = list(dict.fromkeys(unique))
    errors: list[str] = []
    started = time.monotonic()
    for index, code in enumerate(unique):
        if time.monotonic() - started > STOCK_NEWS_BUDGET_SECONDS:
            errors.append(
                f"个股新闻：本轮超过 {STOCK_NEWS_BUDGET_SECONDS}s 预算，"
                f"剩余 {len(unique) - index} 只留待下次"
            )
            break
        cached = _read(_stock_news_path(code)) if not force else {}
        if cached.get("fetched_on") == as_of and cached.get("status") in ("ok", "empty"):
            continue
        payload = fetch_stock_news(code, as_of=as_of, force=force)
        # 没有新闻是正常缺口，只有抓取失败才写进首页限制，避免几十条空结果刷屏。
        if payload.get("status") == "failed":
            errors.append(f"个股新闻 {code}：{payload.get('reason') or '抓取失败'}")
        if index + 1 < len(unique):
            time.sleep(STOCK_NEWS_FETCH_DELAY)
    return errors


def refresh_stock_news_parallel(
    codes: Sequence[str],
    as_of: str,
    *,
    force: bool = True,
    max_workers: int = 4,
    budget_seconds: float = 60.0,
) -> dict[str, Any]:
    """按需并行刷新一批个股新闻（工作台手动刷新用）。

    与夜间串行的 ``refresh_stock_news`` 共用 ``fetch_stock_news`` 与滚动合并语义，
    区别只是并发抓取并在预算内截断；单票失败保留旧缓存并汇总告警，不阻断其他票。
    返回 ``requested / refreshed / skipped / remaining / errors``。
    """
    unique: list[str] = []
    for code in codes:
        value = str(code).strip()
        if value.isdigit() and len(value) <= 6:
            unique.append(value.zfill(6))
    unique = list(dict.fromkeys(unique))
    result: dict[str, Any] = {
        "requested": len(unique),
        "refreshed": 0,
        "skipped": 0,
        "remaining": 0,
        "errors": [],
    }
    if not unique:
        return result

    def one(code: str) -> tuple[str, str]:
        cached = _read(_stock_news_path(code)) if not force else {}
        if not force and cached.get("fetched_on") == as_of and cached.get("status") in ("ok", "empty"):
            return "skipped", code
        payload = fetch_stock_news(code, as_of=as_of, force=force)
        if payload.get("status") == "failed":
            return "failed", f"个股新闻 {code}：{payload.get('reason') or '抓取失败'}"
        return "ok", code

    workers = max(1, min(int(max_workers), len(unique)))
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="stock-news")
    futures = {}
    try:
        futures = {pool.submit(one, code): code for code in unique}
        done, not_done = wait(futures, timeout=max(1.0, float(budget_seconds)))
        for future in done:
            if future.cancelled():
                result["skipped"] += 1
                continue
            try:
                status, detail = future.result()
            except Exception as exc:  # noqa: BLE001 - 单票异常只记告警
                result["errors"].append(f"个股新闻 {futures[future]}：{type(exc).__name__}")
                continue
            if status == "ok":
                result["refreshed"] += 1
            elif status == "skipped":
                result["skipped"] += 1
            else:
                result["errors"].append(detail)
        result["remaining"] = len(not_done)
        result["skipped"] += len(not_done)
    finally:
        for future in futures:
            future.cancel()
        pool.shutdown(wait=False, cancel_futures=True)
    return result


def _name_terms(name: str) -> list[str]:
    """公司名与去掉「股份/科技/集团」等后缀的短名，覆盖新闻里的常见写法。"""
    text = str(name or "").strip()
    terms = [text] if len(text) >= 2 else []
    for suffix in NAME_SUFFIXES:
        if text.endswith(suffix) and len(text) - len(suffix) >= 2:
            terms.append(text[: -len(suffix)])
    return list(dict.fromkeys(terms))


def _named(text: str, terms: Sequence[str], code: str) -> bool:
    """公司名/简称或代码出现在文本里；代码前后不能紧邻其他数字。"""
    return any(term in text for term in terms) or bool(
        re.search(rf"(?<!\d){re.escape(code)}(?!\d)", text)
    )


def _has_order_term(text: str) -> bool:
    return any(term in text for term in CUSTOMER_ORDER_TERMS)


def _is_boilerplate_denial(text: str) -> bool:
    """「没有任何应披露而未披露的协议/合同」是异动公告模板，不算客户/订单线索。"""
    return any(key in text for key in BOILERPLATE_DENIALS) and not any(
        key in text for key in ("客户", "订单", "供货", "中标", "采购", "交付")
    )


def _clue_snippet(content: str, terms: Sequence[str], code: str) -> str:
    """正文按句切分；公司名与客户/订单词必须同句，摘要泛提不算单票证据。"""
    for sentence in SENTENCE_SPLIT.split(content):
        text = sentence.strip()
        if (
            text
            and not _is_boilerplate_denial(text)
            and _named(text, terms, code)
            and _has_order_term(text)
        ):
            return text[:160]
    return ""


def _clean_url(url: Any) -> str:
    text = str(url or "").strip()
    try:
        parsed = urlparse(text)
        return text if parsed.scheme in ("https", "http") and parsed.netloc else ""
    except ValueError:
        return ""  # 损坏的来源链接不能拖垮整份复盘。


def _customer_clues(code: str, name: str, news: list[dict[str, Any]]) -> dict[str, Any]:
    terms = _name_terms(name)
    items, seen = [], set()
    for row in news:
        title = str(row.get("title") or "").strip()
        content = str(row.get("summary") or "").strip()
        key = re.sub(r"\s+", "", title)
        if not title or key in seen:
            continue
        # 标题直接命中优先；标题没写清时再看正文同句命中，保留原句供人工核验。
        snippet = ""
        title_hit = _named(title, terms, code) and _has_order_term(title)
        if not title_hit:
            snippet = _clue_snippet(content, terms, code)
        if not title_hit and not snippet:
            continue
        seen.add(key)
        items.append({
            "title": title, "summary": content,
            "snippet": snippet,
            "channel": str(row.get("channel") or "market"),
            "date": row["date"],
            "source": row.get("source_label") or row.get("source") or "来源未标注",
            "url": _clean_url(row.get("url")),
        })
        if len(items) >= MAX_CLUES:
            break
    return {
        "status": "clues" if items else "pending", "items": items,
        "reason": (
            "仅为待核验线索，不代表客户关系或订单成立"
            if items
            else "近30日市场快讯与个股新闻未命中客户/订单线索，不代表没有"
        ),
    }


def attach_company_clues(
    sections: dict[str, Any], *, business_as_of: Optional[str] = None
) -> None:
    """就地补充可选字段；同票同日复用一份资料，老快照/缺数据仍能展示。

    ``business_as_of``：最新视图允许用到今天已采集的资料（页面标采集日），
    历史视图仍按复盘日截止，避免把后来的公司介绍/公告塞进过去。
    """
    history_cache, news_cache, stock_news_cache, briefs = {}, {}, {}, {}
    for cutoff, rows in _groups(sections):
        if not cutoff:
            continue
        clue_as_of = business_as_of or cutoff
        if clue_as_of < cutoff:
            clue_as_of = cutoff
        if cutoff not in history_cache:
            history_cache[cutoff] = _history(cutoff)
        if clue_as_of not in news_cache:
            news_cache[clue_as_of] = _news(clue_as_of)
        history, news = history_cache[cutoff], news_cache[clue_as_of]
        for row in rows:
            code = str(row.get("code") or "")
            if not re.fullmatch(r"\d{6}", code):
                continue
            key = (cutoff, code)
            if key not in briefs:
                business = cached_business(code)
                captured = _date(business.get("updated_at"))
                if not captured or captured > clue_as_of:
                    business = {
                        "status": "pending",
                        "reason": f"截止 {clue_as_of} 无可用业务快照，未套用更晚资料",
                    }
                try:
                    earnings = _earnings_section(code, as_of=clue_as_of)
                except (OSError, ValueError) as exc:
                    logger.warning("公司线索财务缓存不可读 %s: %s", code, exc)
                    earnings = {"status": "limited", "reason": "财务缓存不可读，需补采"}
                news_key = (clue_as_of, code)
                if news_key not in stock_news_cache:
                    stock_news_cache[news_key] = load_stock_news(code, clue_as_of)
                briefs[key] = {
                    "as_of": cutoff,
                    "industry": row.get("industry") or (row.get("evidence") or {}).get("industry"),
                    "business": business,
                    "earnings": earnings,
                    "customer_orders": _customer_clues(
                        code,
                        str(row.get("name") or ""),
                        [*news, *stock_news_cache[news_key]],
                    ),
                    "recurrence": {
                        "since": (date.fromisoformat(cutoff) - timedelta(days=LOOKBACK_DAYS - 1)).isoformat(),
                        "until": cutoff,
                        "hot_dates": [day for day, codes in history["hot"].items() if code in codes],
                        "limit_up_dates": [day for day, codes in history["limit_up"].items() if code in codes],
                        "hot_snapshot_days": len(history["hot"]),
                        "limit_up_snapshot_days": len(history["limit_up"]),
                    },
                }
            row["company_clues"] = briefs[key]


def refresh_company_sources(sections: dict[str, Any]) -> list[str]:
    """夜间显式补热榜∪涨停的资料；复用业绩批量缓存，不启停策略、不创建跟踪。"""
    import pandas as pd
    from scripts.select_longterm_candidates import write_profile_cache_earnings
    from scripts.watch_earnings_divergence import load_earnings, recent_quarters

    groups = _groups(sections)
    codes = sorted({str(row.get("code")) for _, rows in groups for row in rows if re.fullmatch(r"\d{6}", str(row.get("code") or ""))})
    cutoffs = [cutoff for cutoff, _ in groups if cutoff]
    if not codes or not cutoffs:
        return []
    # 历史复盘只组合本地资料，不用今天采到的公司介绍回填过去。
    if max(cutoffs) < date.today().isoformat():
        return ["公司资料：历史复盘仅使用本地缓存，未联网回填"]
    errors = []
    for code in codes:
        try:
            value = load_business(code)
            if value.get("status") != "ok":
                errors.append(f"公司业务 {code}：{value.get('reason') or '来源未返回资料'}")
        except Exception as exc:  # noqa: BLE001 - 单票采集失败保留旧资料
            errors.append(f"公司业务 {code}：{type(exc).__name__}: {exc}")
    frames = {}
    for quarter in recent_quarters(pd.Timestamp(max(cutoffs)), count=3):
        try:
            frame = load_earnings(quarter, max_age_days=FINANCIAL_MAX_AGE_DAYS)
            if frame is None:
                errors.append(f"公司业绩 {quarter}：刷新失败，保留旧缓存")
            else:
                frames[quarter] = frame
        except Exception as exc:  # noqa: BLE001 - 来源失败显式保留缺口
            errors.append(f"公司业绩 {quarter}：{type(exc).__name__}: {exc}")
    if frames:
        for code in codes:
            try:
                write_profile_cache_earnings([{"code": code}], frames)
            except Exception as exc:  # noqa: BLE001 - 坏缓存不能覆盖旧历史
                errors.append(f"公司业绩 {code}：缓存写入失败 {type(exc).__name__}: {exc}")
    # 个股新闻补采放在最后：单票失败只留告警，不影响业务/业绩缓存。
    errors.extend(refresh_stock_news(codes, max(cutoffs)))
    return errors
