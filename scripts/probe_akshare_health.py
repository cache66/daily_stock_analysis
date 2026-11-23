# -*- coding: utf-8 -*-
"""数据源健康探针：按接口各跑一次，记录可用性/耗时/降级项。

背景：akshare 是爬虫集合，稳定性取决于上游站点与子域（2026-11-19 实测：东财
datacenter-web/push2ex 正常，push2/push2his 在本机被重置；同花顺需伪装请求头；
财联社实现无超时会卡死）。本脚本只做体检，不做业务判断。

产物：``data/cache/source_health/health_<YYYYMMDD>.json``（同日重跑覆盖）。

用法：
  ``./.venv-linux/bin/python scripts/probe_akshare_health.py``
  ``./.venv-linux/bin/python scripts/probe_akshare_health.py --full --timeout 15``
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CACHE_DIR = ROOT / "data" / "cache" / "source_health"
DEFAULT_TIMEOUT = 12.0


# ---------------------------------------------------------------- 探针定义
# 每个探针都是模块级函数（可被 multiprocessing fork 安全调用），签名 (date_stamp)。


def _probe_zt_pool(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_zt_pool_em(date=date_stamp)


def _probe_board_em(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_board_industry_name_em()


def _probe_board_ths(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_board_industry_summary_ths()


def _probe_news_em(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_info_global_em()


def _probe_news_ths(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_info_global_ths()


def _probe_hist_em(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_zh_a_hist(
        symbol="600519",
        period="daily",
        start_date=date_stamp,
        end_date=date_stamp,
        adjust="qfq",
    )


def _probe_hist_sina(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_zh_a_daily(
        symbol="sh600519", start_date=date_stamp, end_date=date_stamp, adjust="qfq"
    )


def _probe_hist_tx(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_zh_a_hist_tx(
        symbol="sh600519",
        start_date=date_stamp,
        end_date=date_stamp,
        adjust="qfq",
        timeout=8,
    )


def _probe_lhb_em(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_lhb_detail_em(start_date=date_stamp, end_date=date_stamp)


def _probe_gdhs_detail(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_zh_a_gdhs_detail_em(symbol="600519")


def _probe_fhps(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_fhps_em(date="20251231")


def _probe_yjbb(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_yjbb_em(date="20260930")


def _probe_report(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_research_report_em(symbol="600519")


def _probe_notice(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_notice_report(symbol="全部", date=date_stamp)


def _probe_fund_flow_ths(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_fund_flow_individual(symbol="即时")


def _probe_tick_tx(date_stamp: str) -> Any:
    import akshare as ak

    return ak.stock_zh_a_tick_tx_js(symbol="sh600519")


PROBES: List[Dict[str, Any]] = [
    {
        "key": "zt_pool_em",
        "name": "涨停/炸板池（东财）",
        "channel": "eastmoney/push2ex",
        "tier": "core",
        "quick": True,
        "fn": _probe_zt_pool,
    },
    {
        "key": "board_em",
        "name": "行业板块行情（东财）",
        "channel": "eastmoney/push2",
        "tier": "core",
        "quick": True,
        "fn": _probe_board_em,
    },
    {
        "key": "board_ths",
        "name": "行业板块行情（同花顺兜底）",
        "channel": "10jqka",
        "tier": "core",
        "quick": True,
        "fn": _probe_board_ths,
    },
    {
        "key": "news_em",
        "name": "财经快讯（东财）",
        "channel": "eastmoney/np-weblist",
        "tier": "core",
        "quick": True,
        "fn": _probe_news_em,
    },
    {
        "key": "news_ths",
        "name": "财经直播（同花顺）",
        "channel": "10jqka",
        "tier": "optional",
        "quick": True,
        "fn": _probe_news_ths,
    },
    {
        "key": "hist_em",
        "name": "个股日线（东财）",
        "channel": "eastmoney/push2his",
        "tier": "core",
        "quick": True,
        "fn": _probe_hist_em,
    },
    {
        "key": "hist_sina",
        "name": "个股日线（新浪替代）",
        "channel": "sina",
        "tier": "core",
        "quick": True,
        "fn": _probe_hist_sina,
    },
    {
        "key": "hist_tx",
        "name": "个股日线（腾讯替代）",
        "channel": "tencent",
        "tier": "optional",
        "quick": True,
        "fn": _probe_hist_tx,
    },
    {
        "key": "gdhs_detail",
        "name": "股东户数历史（东财）",
        "channel": "eastmoney/datacenter",
        "tier": "core",
        "quick": True,
        "fn": _probe_gdhs_detail,
    },
    {
        "key": "lhb_em",
        "name": "龙虎榜（东财）",
        "channel": "eastmoney/datacenter",
        "tier": "optional",
        "quick": True,
        "fn": _probe_lhb_em,
    },
    {
        "key": "fhps_em",
        "name": "分红送配（东财）",
        "channel": "eastmoney/datacenter",
        "tier": "optional",
        "quick": False,
        "fn": _probe_fhps,
    },
    {
        "key": "yjbb_em",
        "name": "业绩报表（东财）",
        "channel": "eastmoney/datacenter",
        "tier": "optional",
        "quick": False,
        "fn": _probe_yjbb,
    },
    {
        "key": "report_em",
        "name": "研报（东财）",
        "channel": "eastmoney/datacenter",
        "tier": "optional",
        "quick": False,
        "fn": _probe_report,
    },
    {
        "key": "notice_em",
        "name": "公告（东财）",
        "channel": "eastmoney/datacenter",
        "tier": "optional",
        "quick": False,
        "fn": _probe_notice,
    },
    {
        "key": "fund_flow_ths",
        "name": "个股资金流（同花顺，慢）",
        "channel": "10jqka",
        "tier": "slow",
        "quick": False,
        "fn": _probe_fund_flow_ths,
    },
    {
        "key": "tick_tx",
        "name": "分笔（腾讯，慢）",
        "channel": "tencent",
        "tier": "slow",
        "quick": False,
        "fn": _probe_tick_tx,
    },
]


# 能力分组：只要组内任一通道可用，就认为该能力未降级（例如东财 push2 被封，
# 但新浪/腾讯日线可用，则「个股日线」不算核心降级）。
CORE_GROUPS: List[Dict[str, Any]] = [
    {"key": "zt_pool", "name": "涨停/炸板池", "any_of": ["zt_pool_em"]},
    {"key": "board", "name": "板块行情", "any_of": ["board_em", "board_ths"]},
    {"key": "news", "name": "财经快讯", "any_of": ["news_em", "news_ths"]},
    {"key": "history", "name": "个股日线", "any_of": ["hist_em", "hist_sina", "hist_tx"]},
    {"key": "holders", "name": "股东户数", "any_of": ["gdhs_detail"]},
]


# ---------------------------------------------------------------- 执行


def _call_with_timeout(func: Callable[..., Any], *args: Any, timeout: float) -> Any:
    from data_provider.akshare_fetcher import akshare_call_with_timeout_retry

    return akshare_call_with_timeout_retry(
        func,
        *args,
        timeout=timeout,
        call_name=f"probe.{getattr(func, '__name__', 'akshare')}",
        attempts=1,
    )


def run_probes(
    date_stamp: str, *, timeout: float = DEFAULT_TIMEOUT, full: bool = False
) -> Dict[str, Any]:
    probes: List[Dict[str, Any]] = []
    for spec in PROBES:
        if not full and not spec["quick"]:
            continue
        start = time.monotonic()
        status = "ok"
        rows: Optional[int] = None
        error: Optional[str] = None
        try:
            frame = _call_with_timeout(spec["fn"], date_stamp, timeout=timeout)
            rows = int(len(frame)) if frame is not None else 0
        except TimeoutError as exc:  # noqa: PERF203 - 每个源独立计时
            status = "timeout"
            error = str(exc)[:120]
        except Exception as exc:  # noqa: BLE001 - 探针只记录，不中断
            status = "failed"
            error = f"{type(exc).__name__}: {str(exc)[:100]}"
        probes.append(
            {
                "key": spec["key"],
                "name": spec["name"],
                "channel": spec["channel"],
                "tier": spec["tier"],
                "status": status,
                "rows": rows,
                "elapsed": round(time.monotonic() - start, 2),
                "error": error,
            }
        )

    status_by_key = {item["key"]: item["status"] for item in probes}
    failed = [item["key"] for item in probes if item["status"] != "ok"]
    groups: List[Dict[str, Any]] = []
    for group in CORE_GROUPS:
        members = [key for key in group["any_of"] if key in status_by_key]
        if not members:
            continue
        ok_members = [key for key in members if status_by_key[key] == "ok"]
        groups.append(
            {
                "key": group["key"],
                "name": group["name"],
                "ok": bool(ok_members),
                "available": ok_members,
                "members": members,
            }
        )
    core_down = [group["key"] for group in groups if not group["ok"]]
    return {
        "as_of": f"{date_stamp[:4]}-{date_stamp[4:6]}-{date_stamp[6:]}",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "mode": "full" if full else "quick",
        "timeout": timeout,
        "status": "ok" if not core_down else "degraded",
        "summary": {
            "total": len(probes),
            "ok": len(probes) - len(failed),
            "failed": len(failed),
            "degraded": failed,
            "core_groups": groups,
            "core_down": core_down,
        },
        "probes": probes,
    }


# ---------------------------------------------------------------- 缓存


def cache_path(date_stamp: str) -> Path:
    stamp = str(date_stamp).replace("-", "")
    return CACHE_DIR / f"health_{stamp}.json"


def save_health(date_stamp: str, payload: Dict[str, Any]) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = cache_path(str(date_stamp).replace("-", ""))
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_health(as_of: str) -> Optional[Dict[str, Any]]:
    stamp = as_of.replace("-", "")
    path = cache_path(stamp)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _default_date() -> str:
    try:
        from src.services.shortline import base

        table = base.metrics(None)
        if not table.empty:
            return str(table["date"].max()).replace("-", "")
    except Exception:  # noqa: BLE001 - 探针不因取数失败而中断
        pass
    return date.today().strftime("%Y%m%d")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="akshare 数据源健康探针")
    parser.add_argument("--date", default=None, help="探针日期（默认最新行情日）")
    parser.add_argument("--full", action="store_true", help="包含慢接口与扩展数据集")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    args = parser.parse_args(argv)

    date_stamp = (args.date or _default_date()).replace("-", "")
    payload = run_probes(date_stamp, timeout=args.timeout, full=args.full)
    path = save_health(date_stamp, payload)
    summary = payload["summary"]
    print(
        f"[source_health] as_of={payload['as_of']} mode={payload['mode']} "
        f"status={payload['status']} ok={summary['ok']}/{summary['total']} "
        f"degraded={summary['degraded']} core_down={summary['core_down']} -> {path}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
