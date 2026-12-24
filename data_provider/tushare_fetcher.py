# -*- coding: utf-8 -*-
"""
===================================
TushareFetcher - 备用数据源 1 (Priority 2)
===================================

数据来源：Tushare Pro API（挖地兔）
特点：需要 Token、有请求配额限制
优点：数据质量高、接口稳定

流控策略：
1. 实现"每分钟调用计数器"
2. 超过配置配额时，强制休眠到下一分钟
3. 使用 tenacity 实现指数退避重试
"""

import hashlib
import json as _json
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import Optional, Tuple, List, Dict, Any
from urllib.parse import urlsplit

import pandas as pd
import requests
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
    before_sleep_log,
)

from .base import BaseFetcher, DataFetchError, RateLimitError, STANDARD_COLUMNS,is_bse_code, is_st_stock, is_kc_cy_stock, normalize_stock_code, _is_hk_market
from .realtime_types import UnifiedRealtimeQuote, ChipDistribution, chip_unavailable, chip_error_code
from src.config import get_config
from src.core.trading_calendar import get_effective_trading_date
import os
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)


# ETF code prefixes by exchange
# Shanghai: 51xxxx, 52xxxx, 56xxxx, 58xxxx
# Shenzhen: 15xxxx, 16xxxx, 18xxxx
_ETF_SH_PREFIXES = ('51', '52', '56', '58')
_ETF_SZ_PREFIXES = ('15', '16', '18')
_ETF_ALL_PREFIXES = _ETF_SH_PREFIXES + _ETF_SZ_PREFIXES


def _is_etf_code(stock_code: str) -> bool:
    """
    Check if the code is an ETF fund code.

    ETF code ranges:
    - Shanghai ETF: 51xxxx, 52xxxx, 56xxxx, 58xxxx
    - Shenzhen ETF: 15xxxx, 16xxxx, 18xxxx
    """
    code = normalize_stock_code(stock_code)
    return code.startswith(_ETF_ALL_PREFIXES) and len(code) == 6


def _is_us_code(stock_code: str) -> bool:
    """
    判断代码是否为美股
    
    美股代码规则：
    - 1-5个大写字母，如 'AAPL', 'TSLA'
    - 可能包含 '.'，如 'BRK.B'
    """
    code = stock_code.strip().upper()
    return bool(re.match(r'^[A-Z]{1,5}(\.[A-Z])?$', code))


def _resolve_tushare_http_url() -> Optional[str]:
    """读取 ``TUSHARE_HTTP_URL`` 环境变量并做基本校验。

    - 留空 / 仅空白 / 未设置 → 返回 ``None``，调用方继续走官方默认地址。
    - 设置则去掉首尾空白后返回，并校验必须是 ``http://`` 或 ``https://`` 前缀，
      避免有人误填成纯主机名（如 ``api.tushare.pro``）导致 ``requests`` 把它
      当成相对路径请求失败。
    """
    raw = os.getenv("TUSHARE_HTTP_URL")
    if not raw:
        return None
    url = raw.strip()
    if not url:
        return None
    if not (url.startswith("http://") or url.startswith("https://")):
        raise ValueError(
            "TUSHARE_HTTP_URL 必须以 http:// 或 https:// 开头，"
            f"当前值为 {url!r}"
        )
    return url


_DEFAULT_TUSHARE_PRO_URL = "http://api.tushare.pro"
TUSHARE_PERMISSION_COOLDOWN_SECONDS = 6 * 3600

# Frequency / rate-limit phrases MUST be checked before permission phrases,
# because Tushare's rate-limit message ("抱歉，您每分钟最多访问该接口80次，权限的具体详情访问...")
# also contains the substring "权限".
_RATE_LIMIT_PATTERNS = (
    "每分钟最多访问",
    "每天最多访问",
    "每小时最多访问",
    "每秒最多访问",
    "访问频次",
    "访问频率",
    "调用频次",
    "调用频率",
    "请求过于频繁",
    "超过限制",
    "too many requests",
    "rate limit",
    "rate_limit",
    "quota",
    "配额",
)

_PERMISSION_DENIED_PATTERNS = (
    "没有访问该接口的权限",
    "没有接口访问权限",
    "无接口访问权限",
    "没有该接口的访问权限",
    "暂无访问权限",
    "无访问权限",
    "没有访问权限",
    "权限不足",
    "没有权限",
    "积分不足",
    "所需积分",
    "请先积累积分",
    "您的token不对",
    "无效的token",
    "token无效",
    "token不对",
    "permission denied",
    "insufficient points",
    "unauthorized api",
    "invalid token",
)

_PERMISSION_DENIED_CODES = frozenset({40101, 40203})

_GLOBAL_DENIED_TUSHARE_APIS: Dict[Tuple[str, str, str], Tuple[float, str]] = {}
_GLOBAL_DENIED_LOCK = threading.RLock()


class TusharePermissionError(DataFetchError):
    """Raised when a Tushare Pro endpoint is unauthorized or lacks required points."""

    def __init__(
        self,
        api_name: str,
        raw_message: str,
        *,
        code: Optional[int] = None,
    ) -> None:
        self.api_name = str(api_name or "").strip() or "unknown"
        self.raw_message = " ".join(str(raw_message or "").split())
        self.tushare_code = code
        super().__init__(
            f"Tushare 接口 [{self.api_name}] 无访问权限或积分不足: {self.raw_message}"
        )


def is_tushare_rate_limit_message(message: str) -> bool:
    """Return True when a Tushare error string indicates call-frequency or quota throttling."""
    lowered = str(message or "").strip().lower()
    if not lowered:
        return False
    if any(pattern in lowered for pattern in _RATE_LIMIT_PATTERNS):
        return True
    if any(pattern in lowered for pattern in _PERMISSION_DENIED_PATTERNS):
        return False
    return "limit" in lowered


def is_tushare_permission_message(message: str, *, code: Optional[int] = None) -> bool:
    """Return True when a Tushare response indicates missing endpoint permission or points."""
    text = str(message or "").strip()
    if text and any(pattern in text.lower() for pattern in _RATE_LIMIT_PATTERNS):
        return False
    if code in _PERMISSION_DENIED_CODES:
        return True
    lowered = text.lower()
    if not lowered:
        return False
    return any(pattern in lowered for pattern in _PERMISSION_DENIED_PATTERNS)


def is_tushare_permission_error(exc: BaseException) -> bool:
    """Return True when ``exc`` represents a non-retryable Tushare permission/points error."""
    if isinstance(exc, TusharePermissionError):
        return True
    if isinstance(exc, RateLimitError):
        return False
    code = getattr(exc, "tushare_code", None)
    return is_tushare_permission_message(str(exc), code=code)


def is_tushare_rate_limit_error(exc: BaseException) -> bool:
    """Return True when ``exc`` represents a Tushare call-frequency or quota limit error."""
    if isinstance(exc, RateLimitError):
        return True
    if is_tushare_permission_error(exc):
        return False
    return is_tushare_rate_limit_message(str(exc))


def _build_tushare_token_scope(
    token: Optional[str],
    api_url: Optional[str] = None,
) -> Optional[Tuple[str, str]]:
    """Build a non-sensitive ``(normalized_url, token_hash_prefix)`` scope key."""
    cleaned_token = str(token or "").strip()
    if not cleaned_token:
        return None
    normalized_url = (api_url or _DEFAULT_TUSHARE_PRO_URL).strip()
    try:
        url_parts = urlsplit(normalized_url)
    except ValueError:
        # Scope lookup must not block fallback on malformed gateway addresses.
        # Keep an opaque key and let the request path report the invalid URL.
        pass
    else:
        # Only scheme/host are case-insensitive; gateway routes and credentials are not.
        userinfo, separator, host_port = url_parts.netloc.rpartition("@")
        normalized_url = url_parts._replace(
            scheme=url_parts.scheme.lower(),
            netloc=f"{userinfo}{separator}{host_port.lower()}",
        ).geturl()
    digest = hashlib.sha256(cleaned_token.encode("utf-8")).hexdigest()[:16]
    return (normalized_url, digest)


def get_denied_tushare_api_reason(
    token_scope: Optional[Tuple[str, str]],
    api_name: str,
) -> Optional[str]:
    """Return cached denial reason if ``(token_scope, api_name)`` is still cooling down."""
    if token_scope is None or not api_name:
        return None
    key = (token_scope[0], token_scope[1], api_name)
    now = time.monotonic()
    with _GLOBAL_DENIED_LOCK:
        entry = _GLOBAL_DENIED_TUSHARE_APIS.get(key)
        if entry is None:
            return None
        expires_at, reason = entry
        if expires_at <= now:
            _GLOBAL_DENIED_TUSHARE_APIS.pop(key, None)
            return None
        return reason


def record_denied_tushare_api(
    token_scope: Optional[Tuple[str, str]],
    api_name: str,
    reason: str,
    *,
    cooldown_seconds: float = TUSHARE_PERMISSION_COOLDOWN_SECONDS,
) -> bool:
    """Record a denied Tushare endpoint for ``token_scope``; return True if newly recorded."""
    if token_scope is None or not api_name:
        return True
    key = (token_scope[0], token_scope[1], api_name)
    now = time.monotonic()
    expires_at = now + max(float(cooldown_seconds), 1.0)
    cleaned_reason = " ".join(str(reason or "").split())
    with _GLOBAL_DENIED_LOCK:
        existing = _GLOBAL_DENIED_TUSHARE_APIS.get(key)
        newly_recorded = existing is None or existing[0] <= now
        _GLOBAL_DENIED_TUSHARE_APIS[key] = (expires_at, cleaned_reason)
    return newly_recorded


def reset_tushare_permission_cache() -> None:
    """Clear process-wide Tushare permission circuit-breaker state (for tests/diagnostics)."""
    with _GLOBAL_DENIED_LOCK:
        _GLOBAL_DENIED_TUSHARE_APIS.clear()


class _TushareHttpClient:
    """Lightweight Tushare Pro client that does not require the tushare SDK."""

    def __init__(self, token: str, timeout: int = 30, api_url: str = _DEFAULT_TUSHARE_PRO_URL) -> None:
        self._token = token
        self._timeout = timeout
        self._api_url = api_url

    def query(self, api_name: str, fields: str = "", **kwargs) -> pd.DataFrame:
        req_params = {
            "api_name": api_name,
            "token": self._token,
            "params": kwargs,
            "fields": fields,
        }
        res = requests.post(self._api_url, json=req_params, timeout=self._timeout)
        if res.status_code != 200:
            raise DataFetchError(f"Tushare API HTTP {res.status_code}")

        result = _json.loads(res.text)
        code = result.get("code")
        if code != 0:
            msg = str(result.get("msg") or f"Tushare API error code {code}")
            try:
                numeric_code = int(code) if code is not None else None
            except (TypeError, ValueError):
                numeric_code = None
            if is_tushare_permission_message(msg, code=numeric_code):
                raise TusharePermissionError(api_name, msg, code=numeric_code)
            if is_tushare_rate_limit_message(msg):
                raise RateLimitError(msg)
            err = DataFetchError(msg)
            err.tushare_code = numeric_code
            raise err

        data = result.get("data") or {}
        columns = data.get("fields") or []
        items = data.get("items") or []
        return pd.DataFrame(items, columns=columns)

    def __getattr__(self, api_name: str):
        if api_name.startswith("_"):
            raise AttributeError(api_name)

        def caller(**kwargs) -> pd.DataFrame:
            return self.query(api_name, **kwargs)

        return caller


class TushareFetcher(BaseFetcher):
    """
    Tushare Pro 数据源实现
    
    优先级：2
    数据来源：Tushare Pro API
    
    关键策略：
    - 每分钟调用计数器，防止超出配额
    - 超过配置的每分钟配额时强制等待
    - 失败后指数退避重试
    
    配额说明：
    - 每分钟请求数受账号档位和运行配置共同约束
    - 项目默认使用保守限速，优先保证单机日常任务稳定运行
    """

    _GLOBAL_RATE_LIMIT_LOCK = Lock()
    _GLOBAL_RATE_LIMIT_WINDOW_START: Optional[float] = None
    _GLOBAL_RATE_LIMIT_CALL_COUNT: int = 0
    _GLOBAL_RATE_LIMIT_COOLDOWN_UNTIL: float = 0.0
    
    name = "TushareFetcher"
    priority = int(os.getenv("TUSHARE_PRIORITY", "2"))  # 默认优先级，会在 __init__ 中根据配置动态调整

    def __init__(self, rate_limit_per_minute: Optional[int] = None):
        """
        初始化 TushareFetcher

        Args:
            rate_limit_per_minute: 每分钟最大请求数；未显式传入时读取配置。
        """
        config = get_config()
        resolved_rate_limit = (
            getattr(config, "tushare_rate_limit_per_minute", 80)
            if rate_limit_per_minute is None
            else rate_limit_per_minute
        )
        self.rate_limit_per_minute = max(1, int(resolved_rate_limit))
        self._call_count = 0  # 当前分钟内的调用次数
        self._minute_start: Optional[float] = None  # 当前计数周期开始时间
        self._api: Optional[object] = None  # Tushare API 实例
        self.date_list: Optional[List[str]] = None  # 交易日列表缓存（倒序，最新日期在前）
        self._date_list_end: Optional[str] = None  # 缓存对应的截止日期，用于跨日刷新
        self._denied_apis: Dict[str, Tuple[float, str]] = {}
        self._denied_lock = threading.RLock()
        self._token_scope: Optional[Tuple[str, str]] = None
        self.last_error: Optional[str] = None
        self._permission_cooldown_seconds: float = float(TUSHARE_PERMISSION_COOLDOWN_SECONDS)

        # 尝试初始化 API
        self._init_api()

        # 根据 API 初始化结果动态调整优先级
        self.priority = self._determine_priority()

    @classmethod
    def reset_global_rate_limit_state(cls) -> None:
        """Reset process-wide Tushare rate-limit bookkeeping for tests."""
        with cls._GLOBAL_RATE_LIMIT_LOCK:
            cls._GLOBAL_RATE_LIMIT_WINDOW_START = None
            cls._GLOBAL_RATE_LIMIT_CALL_COUNT = 0
            cls._GLOBAL_RATE_LIMIT_COOLDOWN_UNTIL = 0.0

    @staticmethod
    def _looks_like_server_rate_limit_message(error_text: str) -> bool:
        normalized = str(error_text or "").strip().lower()
        if not normalized:
            return False
        rate_limit_markers = (
            "频率超限",
            "rate limit",
            "too many requests",
            "次数/分钟",
            "次/分钟",
            "requests per minute",
        )
        return any(marker in normalized for marker in rate_limit_markers)

    @classmethod
    def _arm_global_rate_limit_cooldown(
        cls,
        *,
        cooldown_seconds: float = 65.0,
    ) -> None:
        """Pause future Tushare calls across fetcher instances after a provider-side limit hit."""
        now = time.time()
        with cls._GLOBAL_RATE_LIMIT_LOCK:
            cls._GLOBAL_RATE_LIMIT_COOLDOWN_UNTIL = max(
                cls._GLOBAL_RATE_LIMIT_COOLDOWN_UNTIL,
                now + max(1.0, float(cooldown_seconds)),
            )
            cls._GLOBAL_RATE_LIMIT_WINDOW_START = now
            cls._GLOBAL_RATE_LIMIT_CALL_COUNT = 0
    
    def _init_api(self) -> None:
        """
        初始化 Tushare API

        如果 Token 未配置，此数据源将不可用。
        这里直接使用内置 HTTP client，避免运行时强依赖 tushare SDK，
        从而减少 Docker / PyInstaller / 多虚拟环境场景下因缺包导致的初始化失败。
        """
        config = get_config()

        if not config.tushare_token:
            logger.warning("Tushare Token is not configured; this data source is unavailable")
            return

        try:
            self._api = self._build_api_client(config.tushare_token)
            logger.info("Tushare API initialized successfully")
        except Exception as e:
            logger.error(f"Tushare API initialization failed: {e}")
            self._api = None

    def _build_api_client(self, token: str) -> _TushareHttpClient:
        """
        Build a lightweight Tushare Pro client over direct HTTP requests.

        The project already normalizes all Pro calls through the same request
        contract, so we do not need the official tushare SDK during runtime.

        支持通过 ``TUSHARE_HTTP_URL`` 环境变量将请求指向自建或第三方兼容
        端点，便于在网络无法直达 ``api.tushare.pro`` 时切换镜像/网关。
        留空或不设置则保持官方默认地址，行为与历史版本完全一致。
        """
        api_url = _resolve_tushare_http_url()
        if api_url:
            logger.info("Tushare using custom endpoint URL: %s", api_url)
            client = _TushareHttpClient(token=token, api_url=api_url)
        else:
            client = _TushareHttpClient(token=token)
        self._token_scope = _build_tushare_token_scope(token, api_url)
        logger.debug("Tushare API client configured for direct HTTP calls")
        return client

    def _get_reference_cache_dir(self) -> Path:
        """Return the shared local cache directory for low-frequency reference data."""
        config = get_config()
        history_cache_dir = Path(getattr(config, "history_disk_cache_dir", "./data/cache/history"))
        reference_dir = history_cache_dir.resolve().parent / "reference"
        reference_dir.mkdir(parents=True, exist_ok=True)
        return reference_dir

    def _get_stock_basic_cache_path(self) -> Path:
        return self._get_reference_cache_dir() / "tushare_stock_basic_list.csv"

    def _get_trade_calendar_cache_path(self) -> Path:
        return self._get_reference_cache_dir() / "tushare_trade_cal_sse.csv"

    @staticmethod
    def _is_cache_fresh(cache_path: Path, *, max_age_hours: float) -> bool:
        if not cache_path.exists():
            return False
        age_seconds = max(0.0, time.time() - cache_path.stat().st_mtime)
        return age_seconds <= max(1.0, float(max_age_hours)) * 3600.0

    def _read_stock_basic_cache(self) -> Optional[pd.DataFrame]:
        cache_path = self._get_stock_basic_cache_path()
        if not cache_path.exists():
            return None
        try:
            df = pd.read_csv(cache_path, dtype=str)
        except Exception as e:
            logger.warning("Tushare 股票列表缓存读取失败: %s", e)
            return None

        if df is None or df.empty:
            return None

        work = df.copy()
        if "code" not in work.columns and "ts_code" in work.columns:
            work["code"] = work["ts_code"].astype(str).str.split(".").str[0]

        required_columns = ["code", "name", "industry", "area", "market"]
        missing = [column for column in required_columns if column not in work.columns]
        if missing:
            logger.warning("Tushare 股票列表缓存缺少字段: %s", ",".join(missing))
            return None
        return work

    def _write_stock_basic_cache(self, df: pd.DataFrame) -> None:
        cache_path = self._get_stock_basic_cache_path()
        try:
            df.to_csv(cache_path, index=False, encoding="utf-8-sig")
        except Exception as e:
            logger.warning("Tushare 股票列表缓存写入失败: %s", e)

    def _read_trade_calendar_cache(self) -> Optional[pd.DataFrame]:
        cache_path = self._get_trade_calendar_cache_path()
        if not cache_path.exists():
            return None
        try:
            df = pd.read_csv(cache_path, dtype=str)
        except Exception as e:
            logger.warning("Tushare trade calendar cache read failed: %s", e)
            return None

        if df is None or df.empty:
            return None

        work = df.copy()
        if "exchange" not in work.columns:
            work["exchange"] = "SSE"

        required_columns = ["exchange", "cal_date", "is_open"]
        missing = [column for column in required_columns if column not in work.columns]
        if missing:
            logger.warning("Tushare trade calendar cache missing columns: %s", ",".join(missing))
            return None

        work["exchange"] = work["exchange"].astype(str).str.strip().replace("", "SSE")
        work["cal_date"] = work["cal_date"].astype(str).str.strip()
        work["is_open"] = pd.to_numeric(work["is_open"], errors="coerce").fillna(0).astype(int)
        work = work[required_columns].drop_duplicates(subset=["exchange", "cal_date"], keep="last")
        work = work.sort_values("cal_date", ascending=True).reset_index(drop=True)
        return work

    def _write_trade_calendar_cache(self, df: pd.DataFrame) -> None:
        cache_path = self._get_trade_calendar_cache_path()
        try:
            work = df.copy()
            if "exchange" not in work.columns:
                work["exchange"] = "SSE"
            work = work[["exchange", "cal_date", "is_open"]].drop_duplicates(
                subset=["exchange", "cal_date"],
                keep="last",
            )
            work = work.sort_values("cal_date", ascending=True).reset_index(drop=True)
            work.to_csv(cache_path, index=False, encoding="utf-8-sig")
        except Exception as e:
            logger.warning("Tushare trade calendar cache write failed: %s", e)

    def _resolve_trade_dates_from_cache(
        self,
        cached_df: Optional[pd.DataFrame],
        *,
        start_date: str,
        end_date: str,
    ) -> List[str]:
        if cached_df is None or cached_df.empty:
            return []

        work = cached_df[
            (cached_df["exchange"].astype(str).str.upper() == "SSE")
            & (cached_df["cal_date"] >= start_date)
            & (cached_df["cal_date"] <= end_date)
        ].copy()
        if work.empty:
            return []

        if work["cal_date"].min() > start_date or work["cal_date"].max() < end_date:
            return []

        return sorted(
            work[work["is_open"] == 1]["cal_date"].astype(str).tolist(),
            reverse=True,
        )

    @staticmethod
    def _build_weekday_trade_calendar_frame(start_date: str, end_date: str) -> pd.DataFrame:
        """Build a simple Mon-Fri fallback calendar when Tushare trade_cal is unavailable."""
        try:
            dates = pd.date_range(start=start_date, end=end_date, freq="D")
        except Exception:
            return pd.DataFrame(columns=["exchange", "cal_date", "is_open"])
        return pd.DataFrame(
            {
                "exchange": ["SSE"] * len(dates),
                "cal_date": [ts.strftime("%Y%m%d") for ts in dates],
                "is_open": [1 if ts.weekday() < 5 else 0 for ts in dates],
            }
        )

    @classmethod
    def _build_weekday_trade_dates(cls, start_date: str, end_date: str) -> List[str]:
        fallback_df = cls._build_weekday_trade_calendar_frame(start_date, end_date)
        if fallback_df.empty:
            return []
        return sorted(
            fallback_df[fallback_df["is_open"] == 1]["cal_date"].astype(str).tolist(),
            reverse=True,
        )

    def _prime_stock_name_cache(self, df: Optional[pd.DataFrame]) -> None:
        if df is None or df.empty:
            return
        if not hasattr(self, "_stock_name_cache"):
            self._stock_name_cache = {}
        for _, row in df.iterrows():
            code = str(row.get("code") or "").strip()
            name = str(row.get("name") or "").strip()
            if code and name:
                self._stock_name_cache[code] = name

    def _determine_priority(self) -> int:
        """
        根据 Token 配置和 API 初始化状态确定优先级

        策略：
        - Token 配置且 API 初始化成功：优先级 -1（绝对最高，优于 efinance）
        - 其他情况：优先级 2（默认）

        Returns:
            优先级数字（0=最高，数字越大优先级越低）
        """
        config = get_config()

        if config.tushare_token and self._api is not None:
            # Token 配置且 API 初始化成功，提升为最高优先级
            logger.info(
                "✅ TUSHARE_TOKEN detected and API initialized; "
                "Tushare data source priority elevated to highest (Priority -1)"
            )
            return -1

        # Token 未配置或 API 初始化失败，保持默认优先级
        return 2

    def is_available(self) -> bool:
        """
        检查数据源是否可用

        Returns:
            True 表示可用，False 表示不可用
        """
        return self._api is not None

    def is_available_for_request(self, capability: str = "") -> bool:
        """Return request-time capability availability without premature whole-provider lockout."""
        if not self.is_available():
            return False
        if capability == "stock_list":
            return not self.is_api_denied("stock_basic")
        if capability == "daily_data":
            return not (
                self.is_api_denied("daily")
                and self.is_api_denied("fund_daily")
                and self.is_api_denied("hk_daily")
            )
        if capability == "stock_name":
            return not (
                self.is_api_denied("stock_basic")
                and self.is_api_denied("fund_basic")
                and self.is_api_denied("hk_basic")
            )
        return True

    def _ensure_permission_state(self) -> None:
        if not hasattr(self, "_denied_apis") or self._denied_apis is None:
            self._denied_apis = {}
        if not hasattr(self, "_denied_lock") or self._denied_lock is None:
            self._denied_lock = threading.RLock()
        if not hasattr(self, "_token_scope"):
            self._token_scope = None
        if not hasattr(self, "_permission_cooldown_seconds"):
            self._permission_cooldown_seconds = float(TUSHARE_PERMISSION_COOLDOWN_SECONDS)

    def _get_api_denied_reason(self, api_name: str) -> Optional[str]:
        self._ensure_permission_state()
        now = time.monotonic()
        with self._denied_lock:
            entry = self._denied_apis.get(api_name)
            if entry is not None:
                expires_at, reason = entry
                if expires_at > now:
                    return reason
                self._denied_apis.pop(api_name, None)
        return get_denied_tushare_api_reason(self._token_scope, api_name)

    def is_api_denied(self, api_name: str) -> bool:
        """Return True if ``api_name`` is currently in permission-denied cooldown."""
        return self._get_api_denied_reason(api_name) is not None

    def _mark_api_denied(self, api_name: str, reason: str) -> bool:
        self._ensure_permission_state()
        now = time.monotonic()
        cooldown = max(float(self._permission_cooldown_seconds), 1.0)
        expires_at = now + cooldown
        cleaned_reason = " ".join(str(reason or "").split())
        with self._denied_lock:
            existing = self._denied_apis.get(api_name)
            newly_local = existing is None or existing[0] <= now
            self._denied_apis[api_name] = (expires_at, cleaned_reason)
        if self._token_scope is not None:
            return record_denied_tushare_api(
                self._token_scope,
                api_name,
                cleaned_reason,
                cooldown_seconds=cooldown,
            )
        return newly_local

    def _invoke_pro_api(self, method_name: str, **kwargs) -> pd.DataFrame:
        """Execute a Tushare Pro endpoint with pre-rate-limit permission circuit-breaking."""
        if self._api is None:
            raise DataFetchError("Tushare API 未初始化，请检查 Token 配置")

        denied_reason = self._get_api_denied_reason(method_name)
        if denied_reason is not None:
            logger.debug(
                "[Tushare] API %s is circuit-broken due to insufficient permissions/points, "
                "switching to fallback source: %s",
                method_name,
                denied_reason,
            )
            raise TusharePermissionError(method_name, denied_reason)

        self._check_rate_limit()
        method = getattr(self._api, method_name)
        try:
            return method(**kwargs)
        except Exception as exc:
            if is_tushare_permission_error(exc):
                raw_msg = getattr(exc, "raw_message", None) or str(exc)
                newly_denied = self._mark_api_denied(method_name, raw_msg)
                self.last_error = f"permission_denied:{method_name}: {' '.join(str(raw_msg).split())}"
                if newly_denied:
                    cooldown_min = max(int(round(self._permission_cooldown_seconds / 60.0)), 1)
                    logger.warning(
                        "[Tushare] API %s lacks permission or points; circuit-broken and "
                        "falling back to backup source (cooldown %d min): %s",
                        method_name,
                        cooldown_min,
                        raw_msg,
                    )
                if isinstance(exc, TusharePermissionError):
                    raise
                raise TusharePermissionError(
                    method_name,
                    raw_msg,
                    code=getattr(exc, "tushare_code", None),
                ) from exc
            raise

    def _check_rate_limit(self) -> None:
        """
        检查并执行速率限制
        
        流控策略：
        1. 检查是否进入新的一分钟
        2. 如果是，重置计数器
        3. 如果当前分钟调用次数超过限制，强制休眠
        """
        cls = type(self)
        effective_limit = max(1, int(self.rate_limit_per_minute))

        with cls._GLOBAL_RATE_LIMIT_LOCK:
            current_time = time.time()

            if cls._GLOBAL_RATE_LIMIT_COOLDOWN_UNTIL > current_time:
                sleep_time = cls._GLOBAL_RATE_LIMIT_COOLDOWN_UNTIL - current_time
                logger.warning(
                    "Tushare process-level cooldown active, waiting %.1fs before continuing...",
                    sleep_time,
                )
                time.sleep(sleep_time)
                current_time = time.time()
                cls._GLOBAL_RATE_LIMIT_COOLDOWN_UNTIL = 0.0
                cls._GLOBAL_RATE_LIMIT_WINDOW_START = current_time
                cls._GLOBAL_RATE_LIMIT_CALL_COUNT = 0

            if cls._GLOBAL_RATE_LIMIT_WINDOW_START is None:
                cls._GLOBAL_RATE_LIMIT_WINDOW_START = current_time
                cls._GLOBAL_RATE_LIMIT_CALL_COUNT = 0
            elif current_time - cls._GLOBAL_RATE_LIMIT_WINDOW_START >= 60:
                cls._GLOBAL_RATE_LIMIT_WINDOW_START = current_time
                cls._GLOBAL_RATE_LIMIT_CALL_COUNT = 0
                logger.debug("Tushare process-level rate limit counter reset")

            if cls._GLOBAL_RATE_LIMIT_CALL_COUNT >= effective_limit:
                elapsed = current_time - cls._GLOBAL_RATE_LIMIT_WINDOW_START
                sleep_time = max(0, 60 - elapsed) + 1
                logger.warning(
                    "Tushare process-level rate limit reached (%s/%s calls/min), waiting %.1fs...",
                    cls._GLOBAL_RATE_LIMIT_CALL_COUNT,
                    effective_limit,
                    sleep_time,
                )
                time.sleep(sleep_time)
                current_time = time.time()
                cls._GLOBAL_RATE_LIMIT_WINDOW_START = current_time
                cls._GLOBAL_RATE_LIMIT_CALL_COUNT = 0
                cls._GLOBAL_RATE_LIMIT_COOLDOWN_UNTIL = 0.0

            cls._GLOBAL_RATE_LIMIT_CALL_COUNT += 1
            self._minute_start = cls._GLOBAL_RATE_LIMIT_WINDOW_START
            self._call_count = cls._GLOBAL_RATE_LIMIT_CALL_COUNT
            logger.debug(
                "Tushare process-level call count: %s/%s",
                self._call_count,
                effective_limit,
            )

    def _call_api_with_rate_limit(self, method_name: str, **kwargs) -> pd.DataFrame:
        """统一通过权限熔断与速率限制包装 Tushare API 调用。"""
        return self._invoke_pro_api(method_name, **kwargs)

    def _get_china_now(self) -> datetime:
        """返回上海时区当前时间，方便测试覆盖跨日刷新逻辑。"""
        return datetime.now(ZoneInfo("Asia/Shanghai"))

    def _get_trade_dates(self, end_date: Optional[str] = None) -> List[str]:
        """按自然日刷新交易日历缓存，避免服务跨日后继续复用旧日历。"""
        china_now = self._get_china_now()
        requested_end_date = end_date or china_now.strftime("%Y%m%d")
        start_date = (china_now - timedelta(days=20)).strftime("%Y%m%d")
        cache_path = self._get_trade_calendar_cache_path()

        if self.date_list is not None and self._date_list_end == requested_end_date:
            return self.date_list

        cached_calendar = self._read_trade_calendar_cache()
        cached_trade_dates = self._resolve_trade_dates_from_cache(
            cached_calendar,
            start_date=start_date,
            end_date=requested_end_date,
        )
        if cached_trade_dates and self._is_cache_fresh(cache_path, max_age_hours=36):
            self.date_list = cached_trade_dates
            self._date_list_end = requested_end_date
            logger.info("Tushare trade calendar hit local cache: %s", cache_path)
            self._trade_dates_approximate = False
            return self.date_list

        if self._api is None or self.is_api_denied("trade_cal"):
            if cached_trade_dates:
                self.date_list = cached_trade_dates
                self._date_list_end = requested_end_date
                logger.warning("Tushare API unavailable, falling back to local trade calendar cache: %s", cache_path)
                return self.date_list
            fallback_calendar = self._build_weekday_trade_calendar_frame(start_date, requested_end_date)
            if not fallback_calendar.empty:
                self._write_trade_calendar_cache(fallback_calendar)
            self.date_list = self._build_weekday_trade_dates(start_date, requested_end_date)
            self._date_list_end = requested_end_date
            self._trade_dates_approximate = True
            logger.warning("Tushare API unavailable, falling back to weekday approximation")
            return self.date_list

        try:
            df_cal = self._call_api_with_rate_limit(
                "trade_cal",
                exchange="SSE",
                start_date=start_date,
                end_date=requested_end_date,
            )
        except TusharePermissionError:
            return []
        except Exception as e:
            if cached_trade_dates:
                self.date_list = cached_trade_dates
                self._date_list_end = requested_end_date
                logger.warning("Tushare trade_cal failed, falling back to local trade calendar cache: %s", e)
                return self.date_list
            fallback_calendar = self._build_weekday_trade_calendar_frame(start_date, requested_end_date)
            if not fallback_calendar.empty:
                self._write_trade_calendar_cache(fallback_calendar)
            self.date_list = self._build_weekday_trade_dates(start_date, requested_end_date)
            self._date_list_end = requested_end_date
            self._trade_dates_approximate = True
            logger.warning("Tushare trade_cal failed, falling back to weekday approximation: %s", e)
            return self.date_list

        if df_cal is None or not hasattr(df_cal, "empty") or isinstance(df_cal, pd.DataFrame) is False:
            return []
        if df_cal.empty or "cal_date" not in df_cal.columns or "is_open" not in df_cal.columns:
            if cached_trade_dates:
                self.date_list = cached_trade_dates
                self._date_list_end = requested_end_date
                logger.warning("[Tushare] trade_cal returned empty, falling back to local trade calendar cache")
                return self.date_list
            logger.warning("[Tushare] trade_cal returned empty, falling back to weekday approximation")
            fallback_calendar = self._build_weekday_trade_calendar_frame(start_date, requested_end_date)
            if not fallback_calendar.empty:
                self._write_trade_calendar_cache(fallback_calendar)
            self.date_list = self._build_weekday_trade_dates(start_date, requested_end_date)
            self._date_list_end = requested_end_date
            self._trade_dates_approximate = True
            return self.date_list

        df_cal = df_cal.copy()
        if "exchange" not in df_cal.columns:
            df_cal["exchange"] = "SSE"
        self._write_trade_calendar_cache(df_cal[["exchange", "cal_date", "is_open"]])

        trade_dates = sorted(
            df_cal[df_cal["is_open"] == 1]["cal_date"].astype(str).tolist(),
            reverse=True,
        )
        self.date_list = trade_dates
        self._date_list_end = requested_end_date
        self._trade_dates_approximate = False
        return trade_dates

    def _resolve_expected_cn_index_date(self, china_now: datetime) -> Optional[date]:
        """Resolve latest expected CN trading date, or None when calendars lack coverage."""
        import src.core.trading_calendar as tc

        if getattr(tc, "_XCALS_AVAILABLE", False) and getattr(tc, "xcals", None) is not None:
            ex = tc.MARKET_EXCHANGE.get("cn")
            if ex:
                try:
                    cal = tc.xcals.get_calendar(ex)
                    first_session = cal.first_session.date()
                    last_session = cal.last_session.date()
                    if first_session <= china_now.date() <= last_session:
                        return get_effective_trading_date("cn", current_time=china_now)
                except Exception as e:
                    logger.debug("[Tushare] Failed to check CN trading calendar coverage: %s", e)

        try:
            current_date = china_now.strftime("%Y%m%d")
            current_clock = china_now.strftime("%H:%M")
            trade_dates = self._get_trade_dates(current_date)
        except Exception:
            return None

        if not isinstance(trade_dates, list) or not trade_dates:
            return None
        if getattr(self, "_trade_dates_approximate", False):
            # Weekday approximation is not a real exchange calendar; do not
            # filter out the latest bar returned by index_daily based on it.
            return None

        use_today = current_date not in trade_dates or current_clock >= "15:00"
        picked = self._pick_trade_date(trade_dates, use_today=use_today)
        if not isinstance(picked, str):
            return None
        try:
            return datetime.strptime(picked.strip().replace("-", "")[:8], "%Y%m%d").date()
        except ValueError:
            return None

    @staticmethod
    def _pick_trade_date(trade_dates: List[str], use_today: bool) -> Optional[str]:
        """根据可用交易日列表选择当天或前一交易日。"""
        if not trade_dates:
            return None
        if use_today or len(trade_dates) == 1:
            return trade_dates[0]
        return trade_dates[1]

    @staticmethod
    def _detect_exchange_hint(stock_code: str) -> Optional[str]:
        """Return SH/SZ/BJ when the raw user input carries an explicit exchange hint."""
        upper = (stock_code or "").strip().upper()
        if upper.startswith(("SH", "SS")) or upper.endswith((".SH", ".SS")):
            return "SH"
        if upper.startswith("SZ") or upper.endswith(".SZ"):
            return "SZ"
        if upper.startswith("BJ") or upper.endswith(".BJ"):
            return "BJ"
        return None

    @classmethod
    def _get_legacy_realtime_symbol(cls, stock_code: str) -> str:
        """Build the legacy tushare symbol while preserving explicit SH/SZ hints."""
        code = normalize_stock_code(stock_code)
        exchange_hint = cls._detect_exchange_hint(stock_code)

        if code == '000001' and exchange_hint == 'SH':
            return 'sh000001'
        if code == '399001':
            return 'sz399001'
        if code == '399006':
            return 'sz399006'
        if code == '000300':
            return 'sh000300'
        if is_bse_code(code):
            return f"bj{code}"
        return code
    
    def _convert_stock_code(self, stock_code: str) -> str:
        """
        转换 A 股 / ETF / 北交所等为 Tushare ts_code（不含港股逻辑）。

        Tushare 要求的格式示例：
        - 沪市股票：600519.SH
        - 深市股票：000001.SZ
        - 沪市 ETF：510050.SH
        - 深市 ETF：159919.SZ

        Args:
            stock_code: 原始代码，如 '600519', '000001', '563230'

        Returns:
            Tushare 格式代码，如 '600519.SH', '000001.SZ'
        """
        raw_code = stock_code.strip()
        
        # Already has suffix.
        if '.' in raw_code:
            upper = raw_code.upper()
            code = normalize_stock_code(raw_code)
            exchange_hint = self._detect_exchange_hint(raw_code)
            if exchange_hint in ("SH", "SZ", "BJ") and code.isdigit():
                return f"{code}.{exchange_hint}"

            ts_code = upper
            if ts_code.endswith('.SS'):
                return f"{ts_code[:-3]}.SH"
            return ts_code

        if _is_us_code(raw_code):
            raise DataFetchError(f"TushareFetcher 不支持美股 {raw_code}，请使用 AkshareFetcher 或 YfinanceFetcher")

        if _is_hk_market(raw_code):
            #raise DataFetchError(f"TushareFetcher 不支持港股 {raw_code}，请使用 AkshareFetcher")
            return normalize_stock_code(raw_code)

        code = normalize_stock_code(raw_code)
        exchange_hint = self._detect_exchange_hint(raw_code)

        if exchange_hint == "SH":
            return f"{code}.SH"
        if exchange_hint == "SZ":
            return f"{code}.SZ"
        if exchange_hint == "BJ":
            return f"{code}.BJ"

        # ETF: determine exchange by prefix
        if code.startswith(_ETF_SH_PREFIXES) and len(code) == 6:
            return f"{code}.SH"
        if code.startswith(_ETF_SZ_PREFIXES) and len(code) == 6:
            return f"{code}.SZ"
        
        # BSE (Beijing Stock Exchange): 8xxxxx, 4xxxxx, 920xxx
        if is_bse_code(code):
            return f"{code}.BJ"
        
        # Regular stocks
        # Shanghai: 600xxx, 601xxx, 603xxx, 605xxx, 688xxx (STAR Market), 689xxx (STAR CDRs)
        # Shenzhen: 000xxx, 001xxx, 002xxx, 003xxx, 300xxx, 301xxx (ChiNext)
        if code.startswith(('600', '601', '603', '605', '688', '689')):
            return f"{code}.SH"
        elif code.startswith(('000', '001', '002', '003', '300', '301')):
            return f"{code}.SZ"
        else:
            logger.warning(f"Unable to determine market for stock {code}, defaulting to SZ")
            return f"{code}.SZ"

    def _convert_hk_stock_code_for_tushare(self, stock_code: str) -> str:
        """
        将用户输入转为 Tushare Pro 接口所需的 ts_code（含港股 nnnnn.HK）。

        - 非港股：委托 _convert_stock_code（A 股 / ETF / 北交所等）。
        - 港股：从 HK00700、00700、00700.HK 等形式归一为 5 位数字 + .HK。
        """
        raw_code = stock_code.strip()
        if _is_hk_market(raw_code):
            if "." in raw_code:
                ts_code = raw_code.upper()
                if ts_code.endswith(".SS"):
                    return f"{ts_code[:-3]}.SH"
                if ts_code.endswith(".HK"):
                    return ts_code
            digits = re.sub(r"\D", "", raw_code)
            if not digits:
                raise DataFetchError(f"无法识别港股代码 {raw_code}")
            code = digits[-5:].rjust(5, "0")
            return f"{code}.HK"
        return self._convert_stock_code(stock_code)

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        retry=retry_if_exception_type((ConnectionError, TimeoutError)),
        before_sleep=before_sleep_log(logger, logging.WARNING),
    )
    def _fetch_raw_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        从 Tushare 获取原始数据
        
        根据代码类型选择不同接口：
        - 普通股票：daily()
        - ETF 基金：fund_daily()
        
        流程：
        1. 检查 API 是否可用
        2. 检查是否为美股（不支持）
        3. 执行速率限制检查
        4. 转换股票代码格式
        5. 根据代码类型选择接口并调用
        """
        if self._api is None:
            raise DataFetchError("Tushare API 未初始化，请检查 Token 配置")
        
        # US stocks not supported
        if _is_us_code(stock_code):
            raise DataFetchError(f"TushareFetcher 不支持美股 {stock_code}，请使用 AkshareFetcher 或 YfinanceFetcher")
        
        is_hk = _is_hk_market(stock_code)
         # 判断是否为 ETF / 港股，以选择不同接口
        is_etf = _is_etf_code(stock_code)
        if is_hk:
            ts_code = self._convert_hk_stock_code_for_tushare(stock_code)
            api_name = "hk_daily"
        else:
            ts_code = self._convert_stock_code(stock_code)
            api_name = "fund_daily" if is_etf else "daily"
        
        # Convert date format (Tushare requires YYYYMMDD)
        ts_start = start_date.replace('-', '')
        ts_end = end_date.replace('-', '')

        logger.debug(f"Calling Tushare {api_name}({ts_code}, {ts_start}, {ts_end})")
        
        try:
            return self._invoke_pro_api(
                api_name,
                ts_code=ts_code,
                start_date=ts_start,
                end_date=ts_end,
            )
        except TusharePermissionError:
            raise
        except Exception as e:
            error_msg = str(e).lower()
            if is_tushare_rate_limit_error(e) or any(
                keyword in error_msg
                for keyword in ['quota', '配额', 'limit', '权限', '频率超限', '次/分钟']
            ):
                if self._looks_like_server_rate_limit_message(str(e)):
                    self._arm_global_rate_limit_cooldown()
                logger.warning(f"Tushare quota may be exceeded: {e}")
                raise RateLimitError(f"Tushare 配额超限: {e}") from e

            raise DataFetchError(f"Tushare 获取数据失败: {e}") from e
    
    def _normalize_data(self, df: pd.DataFrame, stock_code: str) -> pd.DataFrame:
        """
        标准化 Tushare 数据
        
        Tushare daily / fund_daily 返回的列名：
        ts_code, trade_date, open, high, low, close, pre_close, change, pct_chg, vol, amount
        
        需要映射到标准列名：
        date, open, high, low, close, volume, amount, pct_chg

        单位缩放仅适用于 A 股（及 ETF 等使用同一套单位的接口）：
        - vol 按「手」计，乘以 100 转为「股」
        - amount 按「千元」计，乘以 1000 转为「元」

        港股 hk_daily 返回的 vol / amount 已是可直接使用的量级，不做上述缩放。
        """
        df = df.copy()
        is_hk = _is_hk_market(stock_code)

        # 列名映射
        column_mapping = {
            'trade_date': 'date',
            'vol': 'volume',
            # open, high, low, close, amount, pct_chg 列名相同
        }
        
        df = df.rename(columns=column_mapping)
        
        # 转换日期格式（YYYYMMDD -> YYYY-MM-DD）
        if 'date' in df.columns:
            df['date'] = pd.to_datetime(df['date'], format='%Y%m%d')
        
        # 成交量 / 成交额：仅 A 股类接口做单位换算（港股 hk_daily 不换算）
        if 'volume' in df.columns and not is_hk:
            df['volume'] = df['volume'] * 100
        
        if 'amount' in df.columns and not is_hk:
            df['amount'] = df['amount'] * 1000
        
        # 添加股票代码列
        df['code'] = stock_code
        
        # 只保留需要的列
        keep_cols = ['code'] + STANDARD_COLUMNS
        existing_cols = [col for col in keep_cols if col in df.columns]
        df = df[existing_cols]
        df.attrs['price_adjustment'] = 'unadjusted'
        
        return df

    def get_stock_name(self, stock_code: str) -> Optional[str]:
        """
        获取股票名称
        
        使用 Tushare 的 stock_basic 接口获取股票基本信息
        
        Args:
            stock_code: 股票代码
            
        Returns:
            股票名称，失败返回 None
        """
        if self._api is None:
            logger.warning("Tushare API not initialized, cannot fetch stock name")
            return None

        # 检查缓存
        if hasattr(self, '_stock_name_cache') and stock_code in self._stock_name_cache:
            return self._stock_name_cache[stock_code]

        cached_stock_list = self._read_stock_basic_cache()
        if cached_stock_list is not None:
            self._prime_stock_name_cache(cached_stock_list)
            if hasattr(self, "_stock_name_cache") and stock_code in self._stock_name_cache:
                return self._stock_name_cache[stock_code]
        
        # 初始化缓存
        if not hasattr(self, '_stock_name_cache'):
            self._stock_name_cache = {}
        
        try:
            # 根据市场/类型选择基础信息接口
            if _is_hk_market(stock_code):
                ts_code = self._convert_hk_stock_code_for_tushare(stock_code)
                api_name = "hk_basic"
            elif _is_etf_code(stock_code):
                ts_code = self._convert_stock_code(stock_code)
                api_name = "fund_basic"
            else:
                ts_code = self._convert_stock_code(stock_code)
                api_name = "stock_basic"

            df = self._invoke_pro_api(
                api_name,
                ts_code=ts_code,
                fields='ts_code,name',
            )
            
            if df is not None and not df.empty:
                name = df.iloc[0]['name']
                self._stock_name_cache[stock_code] = name
                logger.debug(f"Tushare fetched stock name successfully: {stock_code} -> {name}")
                return name
        except TusharePermissionError:
            return None
        except Exception as e:
            logger.warning(f"Tushare failed to fetch stock name for {stock_code}: {e}")
        
        return None
    
    def get_stock_list(self) -> Optional[pd.DataFrame]:
        """
        获取股票列表
        
        使用 Tushare 的 stock_basic 接口获取 A 股列表（不含港股）。
        
        Returns:
            包含 code, name, industry, area, market 列的 DataFrame，失败返回 None
        """
        cache_path = self._get_stock_basic_cache_path()
        cached_df = self._read_stock_basic_cache()
        if cached_df is not None and self._is_cache_fresh(cache_path, max_age_hours=24 * 7):
            self._prime_stock_name_cache(cached_df)
            logger.info("Tushare 股票列表命中本地缓存: %s", cache_path)
            return cached_df[["code", "name", "industry", "area", "market"]].copy()

        if self._api is None:
            if cached_df is not None:
                self._prime_stock_name_cache(cached_df)
                logger.warning("Tushare API not initialized, falling back to local stock list cache: %s", cache_path)
                return cached_df[["code", "name", "industry", "area", "market"]].copy()
            logger.warning("Tushare API not initialized, cannot fetch stock list")
            return None

        try:
            df = self._invoke_pro_api(
                "stock_basic",
                exchange='',
                list_status='L',
                fields='ts_code,name,industry,area,market',
            )

            if df is None or df.empty:
                return None

            df = df.copy()
            df['code'] = df['ts_code'].astype(str).str.split('.').str[0]

            if not hasattr(self, '_stock_name_cache'):
                self._stock_name_cache = {}
            for _, row in df.iterrows():
                self._stock_name_cache[row['code']] = row['name']

            self._write_stock_basic_cache(df[["ts_code", "code", "name", "industry", "area", "market"]])

            logger.info(f"Tushare fetched stock list successfully: {len(df)} records")
            return df[['code', 'name', 'industry', 'area', 'market']]
        except TusharePermissionError:
            return None
        except Exception as e:
            if cached_df is not None:
                self._prime_stock_name_cache(cached_df)
                logger.warning("Tushare failed to fetch stock list, falling back to local cache: %s", e)
                return cached_df[["code", "name", "industry", "area", "market"]].copy()
            logger.warning(f"Tushare failed to fetch stock list: {e}")

        return None
    
    def get_realtime_quote(self, stock_code: str) -> Optional[UnifiedRealtimeQuote]:
        """
        获取实时行情

        策略：
        1. 优先尝试 Pro 接口（需要2000积分）：数据全，稳定性高
        2. 失败降级到旧版接口：门槛低，数据较少

        Args:
            stock_code: 股票代码

        Returns:
            UnifiedRealtimeQuote 对象，失败返回 None
        """
        if self._api is None:
            return None

        # HK stocks not supported by Tushare
        if _is_hk_market(stock_code):
            logger.debug(f"TushareFetcher skipping HK stock realtime quote for {stock_code}")
            return None

        normalized_code = normalize_stock_code(stock_code)

        from .realtime_types import (
            RealtimeSource,
            safe_float, safe_int
        )

        # 尝试 Pro 接口（若此前已确认无权限则直接跳过，不占用限流配额）
        try:
            ts_code = self._convert_stock_code(stock_code)
            df = self._invoke_pro_api("quotation", ts_code=ts_code)

            if df is not None and not df.empty:
                row = df.iloc[0]
                logger.debug(f"Tushare Pro realtime quote fetched successfully: {stock_code}")

                return UnifiedRealtimeQuote(
                    code=normalized_code,
                    name=str(row.get('name', '')),
                    source=RealtimeSource.TUSHARE,
                    price=safe_float(row.get('price')),
                    change_pct=safe_float(row.get('pct_chg')),  # Pro 接口通常直接返回涨跌幅
                    change_amount=safe_float(row.get('change')),
                    volume=safe_int(row.get('vol')),
                    amount=safe_float(row.get('amount')),
                    high=safe_float(row.get('high')),
                    low=safe_float(row.get('low')),
                    open_price=safe_float(row.get('open')),
                    pre_close=safe_float(row.get('pre_close')),
                    turnover_rate=safe_float(row.get('turnover_ratio')), # Pro 接口可能有换手率
                    pe_ratio=safe_float(row.get('pe')),
                    pb_ratio=safe_float(row.get('pb')),
                    total_mv=safe_float(row.get('total_mv')),
                )
        except Exception as e:
            # 仅记录调试日志，不报错，继续尝试降级
            logger.debug(f"Tushare Pro realtime quote unavailable (possibly insufficient points): {e}")

        # 降级：尝试旧版接口
        try:
            import tushare as ts

            symbol = self._get_legacy_realtime_symbol(stock_code)

            # 调用旧版实时接口 (ts.get_realtime_quotes)
            df = ts.get_realtime_quotes(symbol)

            if df is None or df.empty:
                return None

            row = df.iloc[0]

            # 计算涨跌幅（缺失价格或昨收时不伪造 0 涨跌幅，交由备用数据源补全）
            price = safe_float(row.get('price'))
            pre_close = safe_float(row.get('pre_close'))
            if price is None or price <= 0 or pre_close is None or pre_close <= 0:
                return None

            change_amount = price - pre_close
            change_pct = (change_amount / pre_close) * 100

            raw_volume = safe_int(row.get('volume'))
            volume = raw_volume // 100 if raw_volume is not None else None
            raw_name = row.get('name')
            name = "" if pd.isna(raw_name) else str(raw_name)

            # 构建统一对象
            return UnifiedRealtimeQuote(
                code=normalized_code,
                name=name,
                source=RealtimeSource.TUSHARE,
                price=price,
                change_pct=round(change_pct, 2),
                change_amount=round(change_amount, 2),
                volume=volume,  # 转换为手
                amount=safe_float(row.get('amount')),
                high=safe_float(row.get('high')),
                low=safe_float(row.get('low')),
                open_price=safe_float(row.get('open')),
                pre_close=pre_close,
            )

        except Exception as e:
            logger.warning(f"Tushare (legacy) failed to fetch realtime quote for {stock_code}: {e}")
            return None

    def get_main_indices(self, region: str = "cn") -> Optional[List[dict]]:
        """
        获取主要指数实时行情 (Tushare Pro)，仅支持 A 股
        """
        if region != "cn":
            return None
        if self._api is None or self.is_api_denied("index_daily"):
            return None

        from .realtime_types import safe_float

        # 指数映射：Tushare代码 -> 名称
        indices_map = {
            '000001.SH': '上证指数',
            '399001.SZ': '深证成指',
            '399006.SZ': '创业板指',
            '000688.SH': '科创50',
            '000016.SH': '上证50',
            '000300.SH': '沪深300',
        }

        try:
            # Tushare index_daily 获取历史数据，实时数据需用其他接口或估算
            # 由于 Tushare 免费用户可能无法获取指数实时行情，这里作为备选
            # 使用 index_daily 获取最近交易日数据（20 天窗口可覆盖春节/国庆长假）

            china_now = self._get_china_now()
            expected_date = self._resolve_expected_cn_index_date(china_now)
            end_date = china_now.strftime('%Y%m%d')
            start_date = (china_now - timedelta(days=20)).strftime('%Y%m%d')

            results = []

            # 批量获取所有指数数据
            for ts_code, name in indices_map.items():
                try:
                    df = self._invoke_pro_api(
                        "index_daily",
                        ts_code=ts_code,
                        start_date=start_date,
                        end_date=end_date,
                    )
                    if df is not None and not df.empty:
                        if 'trade_date' not in df.columns:
                            continue
                        row = df.sort_values('trade_date', ascending=False).iloc[0]
                        raw_trade_date = str(row.get('trade_date') or '').strip().replace('-', '')[:8]
                        try:
                            row_date = datetime.strptime(raw_trade_date, '%Y%m%d').date()
                        except ValueError:
                            continue
                        if expected_date is not None and row_date < expected_date:
                            continue

                        current = safe_float(row.get('close'))
                        change_pct = safe_float(row.get('pct_chg'))
                        if current is None or current <= 0 or change_pct is None:
                            continue
                        prev_close = safe_float(row.get('pre_close'), default=0.0)
                        change_val = safe_float(row.get('change'))
                        if change_val is None:
                            change_val = round(current - prev_close, 4) if prev_close > 0 else 0.0
                        amount_val = safe_float(row.get('amount'), default=0.0)

                        results.append({
                            'code': ts_code.split('.')[0], # 兼容 sh000001 格式需转换，这里保持纯数字
                            'name': name,
                            'current': current,
                            'change': change_val,
                            'change_pct': change_pct,
                            'open': safe_float(row.get('open'), default=0.0),
                            'high': safe_float(row.get('high'), default=0.0),
                            'low': safe_float(row.get('low'), default=0.0),
                            'prev_close': prev_close,
                            'volume': safe_float(row.get('vol'), default=0.0),
                            'amount': amount_val * 1000, # 千元转元
                            'amplitude': 0.0 # Tushare index_daily 不直接返回振幅
                        })
                except TusharePermissionError:
                    return None
                except Exception as e:
                    logger.debug(f"Tushare failed to fetch index {name}: {e}")
                    continue

            if results:
                return results
            else:
                logger.warning("[Tushare] No index quote data fetched")

        except Exception as e:
            logger.error(f"[Tushare] Failed to fetch index quotes: {e}")

        return None

    def get_market_stats(self, *, allow_cache: bool = True) -> Optional[dict]:
        """
        获取市场涨跌统计 (Tushare Pro)
        2000积分 每天访问该接口 ts.pro_api().rt_k 两次
        接口限制见：https://tushare.pro/document/1?doc_id=108

        实时行情与日线均发起新请求，交易日历可从缓存读取。
        """
        if self._api is None:
            return None

        try:
            logger.info("[Tushare] Fetching market stats via ts.pro_api()...")
            
            # 获取当前中国时间，判断是否在交易时间内
            china_now = self._get_china_now()
            current_clock = china_now.strftime("%H:%M")
            current_date = china_now.strftime("%Y%m%d")

            trade_dates = self._get_trade_dates(current_date)
            if not trade_dates:
                return None

            if current_date in trade_dates:
                if current_clock < '09:30' or current_clock > '16:30':
                    use_realtime = False
                else:
                    use_realtime = True
            else:
                use_realtime = False

            # 若实盘的时候使用 则使用其他可以实盘获取的数据源 akshare、efinance
            if use_realtime:
                if self.is_api_denied("rt_k"):
                    return None
                try:
                    df = self._call_api_with_rate_limit("rt_k", ts_code='3*.SZ,6*.SH,0*.SZ,92*.BJ')
                    if df is not None and not df.empty:
                        return self._calc_market_stats(df)
                except TusharePermissionError:
                    return None
                except Exception as e:
                    logger.error(f"[Tushare] ts.pro_api().rt_k failed to fetch realtime data: {e}")
                    return None
            else:

                if current_date not in trade_dates:
                    last_date = self._pick_trade_date(trade_dates, use_today=True)  # 拿最近的日期
                else:
                    if current_clock < '09:30': 
                        last_date = self._pick_trade_date(trade_dates, use_today=False)  # 拿取前一天的数据
                    else:  # 即 '> 16:30'                  
                        last_date = self._pick_trade_date(trade_dates, use_today=True)  # 拿取当天的数据

                if last_date is None or self.is_api_denied("daily") or self.is_api_denied("stock_basic"):
                    return None

                try:
                    df = self._call_api_with_rate_limit(
                        "daily",
                        ts_code='3*.SZ,6*.SH,0*.SZ,92*.BJ',
                        start_date=last_date,
                        end_date=last_date,
                    )
                    if df is None or df.empty:
                        return None
                    # 为防止不同接口返回的列名大小写不一致（例如 rt_k 返回小写，daily 返回大写），统一将列名转为小写
                    df = df.copy()
                    df.columns = [col.lower() for col in df.columns]

                    # 获取股票基础信息（包含代码和名称）
                    df_basic = self._call_api_with_rate_limit("stock_basic", fields='ts_code,name')
                    if df_basic is not None and not df_basic.empty:
                        df_basic = df_basic.copy()
                        df_basic.columns = [col.lower() for col in df_basic.columns]
                        if 'ts_code' in df_basic.columns and 'ts_code' in df.columns:
                            df = pd.merge(df, df_basic, on='ts_code', how='left')
                    # 将 daily 的 amount 列的值乘以 1000 来和其他数据源保持一致；
                    # 保留无法解析的非空原始值，避免将损坏数据静默转为 NaN 伪装成停牌空值
                    if 'amount' in df.columns:
                        numeric_amounts = pd.to_numeric(df['amount'], errors='coerce')
                        df['amount'] = [
                            val * 1000 if pd.notna(val) else raw
                            for val, raw in zip(numeric_amounts, df['amount'])
                        ]

                    return self._calc_market_stats(df)
                except TusharePermissionError:
                    return None
                except Exception as e:
                    logger.error(f"[Tushare] ts.pro_api().daily failed to fetch data: {e}")
                    

            
        except Exception as e:
            logger.error(f"[Tushare] Failed to fetch market stats: {e}")

        return None
    
    def _calc_market_stats(
            self,
            df: pd.DataFrame,
            ) -> Optional[Dict[str, Any]]:
            """从行情 DataFrame 计算涨跌统计。"""
            import math
            import numpy as np
            from .realtime_types import safe_float

            df = df.copy()
            
            # 1. 提取基础比对数据：最新价、昨收
            # 兼容不同接口返回的列名 sina/em efinance tushare xtdata
            code_col = next((c for c in ['代码', '股票代码', 'ts_code','stock_code'] if c in df.columns), None)
            name_col = next((c for c in ['名称', '股票名称','name','name'] if c in df.columns), None)
            close_col = next((c for c in ['最新价', '最新价', 'close','lastPrice'] if c in df.columns), None)
            pre_close_col = next((c for c in ['昨收', '昨日收盘', 'pre_close','lastClose'] if c in df.columns), None)
            amount_col = next((c for c in ['成交额', '成交额', 'amount','amount'] if c in df.columns), None) 
            
            if (
                code_col is None
                or name_col is None
                or close_col is None
                or pre_close_col is None
                or amount_col is None
            ):
                return None

            codes = df[code_col]
            names = df[name_col]
            amounts = df[amount_col]

            limit_up_count = 0
            limit_down_count = 0
            up_count = 0
            down_count = 0
            flat_count = 0
            valid_rows = 0
            total_amount = 0.0

            for code, name, raw_close, raw_pre_close, raw_amount in zip(
                codes, names, df[close_col], df[pre_close_col], amounts
            ):
                current_price = safe_float(raw_close)
                pre_close = safe_float(raw_pre_close)
                amount_val = safe_float(raw_amount)

                if amount_val is not None and (not math.isfinite(amount_val) or amount_val < 0):
                    return None

                # Genuine suspended stocks have 0 turnover or standard blank/'-' quotes without turnover.
                if amount_val == 0:
                    continue

                is_blank_close = pd.isna(raw_close) or str(raw_close).strip() in {"", "-"}
                is_blank_pre_close = pd.isna(raw_pre_close) or str(raw_pre_close).strip() in {"", "-"}
                is_blank_amount = pd.isna(raw_amount) or str(raw_amount).strip() in {"", "-"}
                if amount_val is None and is_blank_amount and (is_blank_close or is_blank_pre_close):
                    continue

                # Active/traded or corrupted rows must have valid finite prices, finite positive
                # turnover, and stock_basic identity; fail closed (return None) so
                # DataFetcherManager falls back to complete market stats.
                if (
                    current_price is None
                    or not math.isfinite(current_price)
                    or current_price <= 0
                    or pre_close is None
                    or not math.isfinite(pre_close)
                    or pre_close <= 0
                    or amount_val is None
                ):
                    return None

                code_str = "" if pd.isna(code) else str(code).strip()
                name_str = "" if pd.isna(name) else str(name).strip()
                if not code_str or not name_str:
                    return None

                # 获取去除前缀的纯数字代码
                pure_code = normalize_stock_code(code_str)

                # A. 确定每只股票的涨跌幅比例 (使用纯数字代码判断)
                if is_bse_code(pure_code): 
                    ratio = 0.30
                elif is_kc_cy_stock(pure_code): #pure_code.startswith(('688', '30')):
                    ratio = 0.20
                elif is_st_stock(name_str): #'ST' in str_name:
                    ratio = 0.05
                else:
                    ratio = 0.10

                # B. 严格按照 A 股规则计算涨跌停价：昨收 * (1 ± 比例) -> 四舍五入保留2位小数
                limit_up_price = np.floor(pre_close * (1 + ratio) * 100 + 0.5) / 100.0
                limit_down_price = np.floor(pre_close * (1 - ratio) * 100 + 0.5) / 100.0

                limit_up_price_Tolerance = round(abs(pre_close * (1 + ratio) - limit_up_price), 10)
                limit_down_price_Tolerance = round(abs(pre_close * (1 - ratio) - limit_down_price), 10)

                # C. 精确比对
                valid_rows += 1
                total_amount += amount_val
                is_limit_up = abs(current_price - limit_up_price) <= limit_up_price_Tolerance
                is_limit_down = abs(current_price - limit_down_price) <= limit_down_price_Tolerance

                if is_limit_up:
                    limit_up_count += 1
                if is_limit_down:
                    limit_down_count += 1

                if current_price > pre_close:
                    up_count += 1
                elif current_price < pre_close:
                    down_count += 1
                else:
                    flat_count += 1
                    
            if valid_rows == 0 or not math.isfinite(total_amount):
                return None

            # 统计数量
            return {
                'up_count': up_count,
                'down_count': down_count,
                'flat_count': flat_count,
                'limit_up_count': limit_up_count,
                'limit_down_count': limit_down_count,
                'total_amount': float(total_amount) / 1e8,
            }

    def get_trade_time(self,early_time='09:30',late_time='16:30') -> Optional[str]:
        '''
        获取当前时间可以获得数据的开始时间日期

        Args:
                early_time: 默认 '09:30'
                late_time: 默认 '16:30'
                early_time-late_time 之间为使用上一个交易日数据的时间段，其他时间为使用当天数据的时间段
        Returns:
                start_date: 可以获得数据的开始日期
        '''
        china_now = self._get_china_now()
        china_date = china_now.strftime("%Y%m%d")
        china_clock = china_now.strftime("%H:%M")

        trade_dates = self._get_trade_dates(china_date)
        if not trade_dates:
            return None

        if china_date in trade_dates:
            if  early_time < china_clock < late_time: # 使用上一个交易日数据的时间段
                use_today = False
            else:
                use_today = True
        else:
            # 非交易日： today不在trade_dates中，trade_dates[0]就是最近交易日
            use_today = True

        start_date = self._pick_trade_date(trade_dates, use_today=use_today)
        if start_date is None:
            return None

        if not use_today:
            logger.info(
                f"[Tushare] Current time {china_clock} may not have today's chip distribution yet; "
                f"trying previous trade date {start_date}"
            )

        return start_date

    def _normalize_board_concept_pool_frame(self, df: Optional[pd.DataFrame], *, api_name: str) -> pd.DataFrame:
        """Normalize THS/DC board pool rows into a compact board list."""
        if df is None or df.empty:
            return pd.DataFrame(columns=["board_name", "board_code", "board_source"])

        work = df.copy()
        if api_name == "moneyflow_ind_ths":
            name_col = "industry"
            code_col = "ts_code" if "ts_code" in work.columns else None
            source_name = "ths"
        else:
            name_col = "name"
            code_col = "ts_code" if "ts_code" in work.columns else None
            source_name = "dc"

        if name_col not in work.columns:
            return pd.DataFrame(columns=["board_name", "board_code", "board_source"])

        work["board_name"] = work[name_col].astype(str).str.strip()
        work = work[work["board_name"] != ""].copy()
        if code_col and code_col in work.columns:
            work["board_code"] = work[code_col].astype(str).str.strip()
        else:
            work["board_code"] = work["board_name"]
        work["board_source"] = source_name
        work = work[["board_name", "board_code", "board_source"]].drop_duplicates(
            subset=["board_name"],
            keep="first",
        )
        return work.reset_index(drop=True)

    def get_board_concept_pool(self, source: str = "auto") -> pd.DataFrame:
        """Fetch a reusable board-name pool from Tushare THS/DC feeds."""
        if self._api is None:
            raise DataFetchError("Tushare API 未初始化")

        resolved_source = str(source or "auto").strip().lower()
        if resolved_source not in {"auto", "ths", "dc"}:
            raise ValueError(f"unsupported board concept pool source: {source}")

        trade_date = self.get_trade_time(early_time="00:00", late_time="15:30")
        if not trade_date:
            raise DataFetchError("unable to resolve trade date for board concept pool")

        api_candidates = (
            ["moneyflow_ind_ths", "moneyflow_ind_dc"]
            if resolved_source == "auto"
            else ["moneyflow_ind_ths" if resolved_source == "ths" else "moneyflow_ind_dc"]
        )
        errors: List[str] = []

        for api_name in api_candidates:
            try:
                df = self._call_api_with_rate_limit(api_name, trade_date=trade_date)
            except Exception as exc:
                errors.append(f"{api_name}:{exc}")
                continue

            normalized = self._normalize_board_concept_pool_frame(df, api_name=api_name)
            if normalized is not None and not normalized.empty:
                return normalized
            errors.append(f"{api_name}:empty")

        raise DataFetchError("; ".join(errors) or "board concept pool fetch failed")

    def get_sector_rankings(self, n: int = 5) -> Optional[Tuple[list, list]]:
        """
        获取行业板块涨跌榜 (Tushare Pro)
        
        数据源优先级：
        1. 同花顺接口 (ts.pro_api().moneyflow_ind_ths)
        2. 东财接口 (ts.pro_api().moneyflow_ind_dc)
        注意：每个接口的行业分类和板块定义不同，会导致结果两者不一致
        """
        def _get_rank_top_n(df: pd.DataFrame, change_col: str, industry_name: str, n: int) -> Optional[Tuple[list, list]]:
            if change_col not in df.columns or industry_name not in df.columns:
                return None
            df = df.copy()
            df[change_col] = pd.to_numeric(df[change_col], errors='coerce')
            df = df.dropna(subset=[change_col])
            if df.empty:
                return None

            # 涨幅前n
            top = df.nlargest(n, change_col)
            top_sectors = [
                {'name': row[industry_name], 'change_pct': row[change_col]}
                for _, row in top.iterrows()
            ]

            bottom = df.nsmallest(n, change_col)
            bottom_sectors = [
                {'name': row[industry_name], 'change_pct': row[change_col]}
                for _, row in bottom.iterrows()
            ]
            return top_sectors, bottom_sectors

        if self._api is None or (
            self.is_api_denied("moneyflow_ind_ths") and self.is_api_denied("moneyflow_ind_dc")
        ):
            return None

        # 15:30之后才有当天数据
        start_date = self.get_trade_time(early_time='00:00', late_time='15:30')
        if not start_date:
            return None

        # 优先同花顺接口
        if not self.is_api_denied("moneyflow_ind_ths"):
            logger.info("[Tushare] Fetching sector rankings via ts.pro_api().moneyflow_ind_ths (THS)...")
            try:
                df = self._call_api_with_rate_limit("moneyflow_ind_ths", trade_date=start_date)
                if df is not None and not df.empty:
                    change_col = 'pct_change'
                    name = 'industry'
                    ranked = _get_rank_top_n(df, change_col, name, n)
                    if ranked is not None:
                        return ranked
            except TusharePermissionError:
                pass
            except Exception as e:
                logger.warning(
                    f"[Tushare] Failed to fetch THS industry sector rankings: {e}; "
                    "trying EastMoney endpoint"
                )

        # 同花顺接口失败，降级尝试东财接口
        if not self.is_api_denied("moneyflow_ind_dc"):
            logger.info("[Tushare] Fetching sector rankings via ts.pro_api().moneyflow_ind_dc (EastMoney)...")
            try:
                df = self._call_api_with_rate_limit("moneyflow_ind_dc", trade_date=start_date)
                if df is not None and not df.empty:
                    if 'content_type' not in df.columns:
                        return None
                    df = df[df['content_type'] == '行业']  # 过滤出行业板块
                    change_col = 'pct_change'
                    name = 'name'
                    ranked = _get_rank_top_n(df, change_col, name, n)
                    if ranked is not None:
                        return ranked
            except TusharePermissionError:
                return None
            except Exception as e:
                logger.warning(f"[Tushare] Failed to fetch EastMoney industry sector rankings: {e}")
                return None
        
        # 获取为空或者接口调用失败，返回 None
        return None
    
    

    
    def get_chip_distribution(self, stock_code: str) -> Optional[ChipDistribution]:
        """
        获取筹码分布数据
        
        数据来源：ts.pro_api().cyq_chips()
        包含：获利比例、平均成本、筹码集中度
        
        注意：ETF/指数没有筹码分布数据，会直接返回 None；港股不支持，直接返回 None。
        5000积分以下每天访问15次,每小时访问5次
        
        Args:
            stock_code: 股票代码
            
        Returns:
            ChipDistribution 对象（最新交易日的数据），获取失败返回 None

        """
        if _is_us_code(stock_code):
            logger.warning(f"[Tushare] TushareFetcher does not support chip distribution for US stock {stock_code}")
            return chip_unavailable('Unsupported')
        
        if _is_etf_code(stock_code):
            logger.warning(f"[Tushare] TushareFetcher does not support chip distribution for ETF {stock_code}")
            return chip_unavailable('Unsupported')

        if _is_hk_market(stock_code):
            logger.warning(f"[Tushare] TushareFetcher does not support chip distribution for HK stock {stock_code}")
            return chip_unavailable('Unsupported')
        
        if self._api is None:
            return chip_unavailable("NotConfigured")
        if self.is_api_denied("cyq_chips"):
            return chip_unavailable("PermissionCooldown")

        try:
            # 19点之后才有当天数据
            start_date = self.get_trade_time(early_time='00:00', late_time='19:00') 
            if not start_date:
                return None

            ts_code = self._convert_stock_code(stock_code)

            df = self._call_api_with_rate_limit(
                "cyq_chips",
                ts_code=ts_code,
                start_date=start_date,
                end_date=start_date,
            )
            if df is not None and not df.empty:
                from .realtime_types import safe_float

                daily_df = self._call_api_with_rate_limit(
                    "daily",
                    ts_code=ts_code,
                    start_date=start_date,
                    end_date=start_date,
                )
                if daily_df is None or daily_df.empty:
                    return None
                current_price = safe_float(daily_df.iloc[0].get('close'))
                if current_price is None or current_price <= 0:
                    return None
                metrics = self.compute_cyq_metrics(df, current_price)

                chip = ChipDistribution(
                    code=stock_code,
                    source="tushare",
                    date=datetime.strptime(start_date, '%Y-%m-%d' if '-' in start_date else '%Y%m%d').strftime('%Y-%m-%d'),
                    profit_ratio=metrics['获利比例'],
                    avg_cost=metrics['平均成本'],
                    cost_90_low=metrics['90成本-低'],
                    cost_90_high=metrics['90成本-高'],
                    concentration_90=metrics['90集中度'],
                    cost_70_low=metrics['70成本-低'],
                    cost_70_high=metrics['70成本-高'],
                    concentration_70=metrics['70集中度'],
                )
                
                logger.info(
                    f"[ChipDistribution] {stock_code} date={chip.date}: profit_ratio={chip.profit_ratio:.1%}, "
                    f"avg_cost={chip.avg_cost}, concentration_90={chip.concentration_90:.2%}, "
                    f"concentration_70={chip.concentration_70:.2%}"
                )
                return chip
        except TusharePermissionError:
            return chip_unavailable("PermissionDenied")
        except Exception as e:
            reason = chip_error_code(e)
            logger.warning("Tushare chip distribution failed for %s (%s)", stock_code, reason)
            return chip_unavailable(reason)

    def compute_cyq_metrics(self, df: pd.DataFrame, current_price: float) -> dict:
        """
        基于 Tushare 的筹码分布明细表 (cyq_chips) 计算常用筹码指标  
        :param df: 包含 'price' 和 'percent' 列的 DataFrame  
        :param current_price: 股票当天的当前价/收盘价 (用于计算获利比例)  
        :return: 包含各项筹码指标的字典  
        """
        import numpy as np

        if df is None or df.empty or 'price' not in df.columns or 'percent' not in df.columns:
            raise ValueError("Invalid cyq_chips data: missing required price/percent columns")

        df_clean = df.copy()
        df_clean['price'] = pd.to_numeric(df_clean['price'], errors='coerce')
        df_clean['percent'] = pd.to_numeric(df_clean['percent'], errors='coerce')
        if (
            df_clean['price'].isna().any()
            or df_clean['percent'].isna().any()
            or (~np.isfinite(df_clean['price'])).any()
            or (~np.isfinite(df_clean['percent'])).any()
            or (df_clean['price'] <= 0).any()
            or (df_clean['percent'] < 0).any()
        ):
            raise ValueError("Invalid cyq_chips data: contains invalid price or percent rows")

        # 1. 确保按价格从小到大排序 (Tushare 返回的数据往往是纯倒序的)
        df_sorted = df_clean.sort_values(by='price', ascending=True).reset_index(drop=True)

        # 2. 防止原始数据 percent 总和产生浮点数误差，归一化到 100%
        total_percent = float(df_sorted['percent'].sum())
        if df_sorted.empty or not np.isfinite(total_percent) or total_percent <= 0:
            raise ValueError("Invalid cyq_chips data: empty or non-positive total percent")

        df_sorted['norm_percent'] = df_sorted['percent'] / total_percent * 100

        # 3. 计算筹码的累积分布
        df_sorted['cumsum'] = df_sorted['norm_percent'].cumsum()

        # --- 获利比例 ---
        # 所有价格 <= 当前价的筹码之和
        winner_rate = df_sorted[df_sorted['price'] <= current_price]['norm_percent'].sum()

        # --- 平均成本 ---
        # 价格的加权平均值
        avg_cost = np.average(df_sorted['price'], weights=df_sorted['norm_percent'])

        # --- 辅助函数：求指定累积比例处的价格 ---
        def get_percentile_price(target_pct):
            # 寻找累积求和第一次大于等于目标百分比的行索引
            idx = df_sorted['cumsum'].searchsorted(target_pct)
            idx = min(idx, len(df_sorted) - 1) # 防止越界
            return df_sorted.loc[idx, 'price']

        # --- 90% 成本区与集中度 ---
        # 去头去尾各 5%
        cost_90_low = get_percentile_price(5)
        cost_90_high = get_percentile_price(95)
        if (cost_90_high + cost_90_low) != 0:
            concentration_90 = (cost_90_high - cost_90_low) / (cost_90_high + cost_90_low) * 100
        else:
            concentration_90 = 0.0
            
        # --- 70% 成本区与集中度 ---
        # 去头去尾各 15%
        cost_70_low = get_percentile_price(15)
        cost_70_high = get_percentile_price(85)
        if (cost_70_high + cost_70_low) != 0:
            concentration_70 = (cost_70_high - cost_70_low) / (cost_70_high + cost_70_low) * 100
        else:
            concentration_70 = 0.0

        # 返回格式化结果
        return {
            "获利比例": round(winner_rate/100, 4), # /100 与akshare保持一致，返回小数格式
            "平均成本": round(avg_cost, 4),
            "90成本-低": round(cost_90_low, 4),
            "90成本-高": round(cost_90_high, 4),
            "90集中度": round(concentration_90/100, 4),
            "70成本-低": round(cost_70_low, 4),
            "70成本-高": round(cost_70_high, 4),
            "70集中度": round(concentration_70/100, 4)
        }



if __name__ == "__main__":
    # 测试代码
    logging.basicConfig(level=logging.DEBUG)
    
    fetcher = TushareFetcher()
    
    try:
        # 测试历史数据
        df = fetcher.get_daily_data('600519')  # 茅台
        print(f"获取成功，共 {len(df)} 条数据")
        print(df.tail())
        
        # 测试股票名称
        name = fetcher.get_stock_name('600519')
        print(f"股票名称: {name}")
        
    except Exception as e:
        print(f"获取失败: {e}")

    # 测试市场统计
    print("\n" + "=" * 50)
    print("Testing get_market_stats (tushare)")
    print("=" * 50)
    try:
        stats = fetcher.get_market_stats()
        if stats:
            print(f"Market Stats successfully computed:")
            print(f"Up: {stats['up_count']} (Limit Up: {stats['limit_up_count']})")
            print(f"Down: {stats['down_count']} (Limit Down: {stats['limit_down_count']})")
            print(f"Flat: {stats['flat_count']}")
            print(f"Total Amount: {stats['total_amount']:.2f} 亿 (Yi)")
        else:
            print("Failed to compute market stats.")
    except Exception as e:
        print(f"Failed to compute market stats: {e}")


    # 测试筹码分布数据
    print("\n" + "=" * 50)
    print("测试筹码分布数据获取")
    print("=" * 50)
    try:
        chip = fetcher.get_chip_distribution('600519')  # 茅台
    except Exception as e:
        print(f"[筹码分布] 获取失败: {e}")

    # 测试行业板块排名
    print("\n" + "=" * 50)
    print("测试行业板块排名获取")
    print("=" * 50)
    try:
        rankings = fetcher.get_sector_rankings(n=5)
        if rankings:
            top, bottom = rankings
            print("涨幅榜 Top 5:")
            for sector in top:
                print(f"{sector['name']}: {sector['change_pct']}%")
            print("\n跌幅榜 Top 5:")
            for sector in bottom:
                print(f"{sector['name']}: {sector['change_pct']}%")
        else:
            print("未获取到行业板块排名数据")
    except Exception as e:
        print(f"[行业板块排名] 获取失败: {e}")
