# -*- coding: utf-8 -*-
"""事件身份（v2）：确定性指纹 + 文本相似判定。

背景见 `docs/个人策略文档/个人投研工作台重构方案.md` §3.1.1 与 §8.4.7：

- 现有来源（akshare 业绩预告/快报/报表等）**没有原生事件 ID**；
- 现有 `build_event_key()`（`scripts/select_earnings_surprise_candidates.py`）
  只用事件日期或报告期，粒度较粗，无法区分同一天的不同公告；
- 本模块提供 v2 身份：`(market, code, report_date, kind, announcement_date)`，
  文本摘要只用于**判定两个身份是否同一事件**，不进入指纹本身，这样同一公告
  修订文字后仍保持同一身份。

设计原则：

1. 只做确定性计算，不猜；字段不足时返回 ``undecided`` 而不是 ``different``；
2. 不改变既有 `event_key` 语义，调用方可并行写入、逐步切换；
3. 纯函数、无 IO，便于测试与复用。
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Optional

EVENT_IDENTITY_VERSION = "v2"

VERDICT_SAME = "same"
VERDICT_DIFFERENT = "different"
VERDICT_UNDECIDED = "undecided"

_DATE_RE = re.compile(r"(\d{4})[-/.]?(\d{1,2})[-/.]?(\d{1,2})")
_CODE_PREFIX_RE = re.compile(r"^(?:SH|SZ|BJ|HK)(\d{5,6})$", re.IGNORECASE)
_CODE_SUFFIX_RE = re.compile(r"^(\d{5,6})\.(?:SH|SZ|BJ|HK)$", re.IGNORECASE)
_CODE_BARE_RE = re.compile(r"^\d{5,6}$")
_NON_WORD_RE = re.compile(r"[\s\u3000,，。;；:：!！?？()（）\[\]【】<>《》\"'“”‘’\-—_/\\|]+")

# 中文短文本比较用「字二元组」，比分词稳定，且不需要额外依赖。
_STOP_CHARS = set("的了和与及或在为是有无之其这那也就都而而且但所以因为")


def normalize_date(value: Any) -> Optional[str]:
    """把 20260228 / 2026-02-28 / 2026/02/28 统一成 YYYY-MM-DD；无法识别返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    match = _DATE_RE.search(text)
    if not match:
        return None
    year, month, day = match.groups()
    month_value, day_value = int(month), int(day)
    if not (1 <= month_value <= 12 and 1 <= day_value <= 31):
        return None
    return f"{year}-{month_value:02d}-{day_value:02d}"


def normalize_code(value: Any) -> str:
    """统一代码：去市场前缀或 .SH/.SZ/.BJ/.HK 后缀，保留 5~6 位数字。"""
    if value is None:
        return ""
    text = str(value).strip().upper()
    if not text:
        return ""
    if _CODE_BARE_RE.match(text):
        return text
    prefix_match = _CODE_PREFIX_RE.match(text)
    if prefix_match:
        return prefix_match.group(1)
    suffix_match = _CODE_SUFFIX_RE.match(text)
    if suffix_match:
        return suffix_match.group(1)
    return text


def normalize_text(value: Any) -> str:
    """去掉空白与标点、全角转半角、转小写，供相似度比较使用。"""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).lower()
    return _NON_WORD_RE.sub("", text)


def text_digest(value: Any) -> Optional[str]:
    """文本指纹；空文本返回 None（不把“没有文本”伪装成一个值）。"""
    normalized = normalize_text(value)
    if not normalized:
        return None
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:12]


def text_features(value: Any) -> FrozenSet[str]:
    """字符二元组集合；长度为 1 的文本退化为单字集合。"""
    normalized = normalize_text(value)
    if not normalized:
        return frozenset()
    if len(normalized) == 1:
        return frozenset({normalized})
    return frozenset(
        normalized[i : i + 2]
        for i in range(len(normalized) - 1)
        if not (normalized[i] in _STOP_CHARS and normalized[i + 1] in _STOP_CHARS)
    )


def text_similarity(left: Any, right: Any) -> Optional[float]:
    """Jaccard 相似度；任一为空返回 None（未知，不是 0）。"""
    left_set = text_features(left)
    right_set = text_features(right)
    if not left_set or not right_set:
        return None
    return len(left_set & right_set) / len(left_set | right_set)


@dataclass(frozen=True)
class EventIdentity:
    market: str
    code: str
    kind: str
    report_date: Optional[str] = None
    announcement_date: Optional[str] = None
    digest: Optional[str] = None
    version: str = EVENT_IDENTITY_VERSION

    @property
    def key(self) -> str:
        return "ev2:{market}:{code}:{report}:{kind}:{announce}".format(
            market=self.market or "unknown",
            code=self.code or "unknown",
            report=self.report_date or "unknown_report",
            kind=self.kind or "unknown_kind",
            announce=self.announcement_date or "unknown_announce",
        )

    @property
    def confidence(self) -> str:
        """身份置信度：high=报告期/公告日齐全，medium=缺一，low=都缺。"""
        if self.report_date and self.announcement_date:
            return "high"
        if self.report_date or self.announcement_date:
            return "medium"
        return "low"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "version": self.version,
            "market": self.market,
            "code": self.code,
            "kind": self.kind,
            "report_date": self.report_date,
            "announcement_date": self.announcement_date,
            "text_digest": self.digest,
            "confidence": self.confidence,
        }


def build_event_identity(
    *,
    market: str,
    code: Any,
    kind: str,
    report_date: Any = None,
    announcement_date: Any = None,
    text: Any = "",
) -> EventIdentity:
    """构造事件身份；日期做归一化，文本只存指纹。"""
    return EventIdentity(
        market=str(market or "").strip().lower() or "unknown",
        code=normalize_code(code),
        kind=str(kind or "").strip().lower() or "unknown_kind",
        report_date=normalize_date(report_date),
        announcement_date=normalize_date(announcement_date),
        digest=text_digest(text),
    )


def build_event_ref(
    *,
    market: str,
    code: Any,
    kind: str,
    report_date: Any = None,
    announcement_date: Any = None,
) -> str:
    """通用 `ev2` 引用：财报事件给报告期/公告日，市场事件（上榜/涨停）给事件日。"""
    return build_event_identity(
        market=market,
        code=code,
        kind=kind,
        report_date=report_date,
        announcement_date=announcement_date,
    ).key


def build_market_event_ref(*, market: str, code: Any, kind: str, event_date: Any) -> str:
    """市场事件引用：事件日同时作为「报告期」与「公告日」，便于复用同一套观察协议。"""
    return build_event_ref(
        market=market,
        code=code,
        kind=kind,
        report_date=event_date,
        announcement_date=event_date,
    )


# 业绩类事件的分阶段口径：同一报告期的「预告 → 快报 → 正式报告」是一条线，
# 不是三个独立事件（用户口径：业绩要分预告和正式，但不能因此重复建案）。
EARNINGS_STAGES: Dict[str, str] = {
    "forecast": "forecast",
    "performance_forecast": "forecast",
    "quick_report": "quick",
    "express": "quick",
    "report": "report",
    "annual_report": "report",
}

_REF_PREFIX = "ev2"
_GROUP_PREFIX = "ev2g"


def event_stage(kind: Any) -> Optional[str]:
    """事件阶段：forecast/quick/report；非业绩事件返回 None。"""
    return EARNINGS_STAGES.get(str(kind or "").strip().lower())


def parse_event_ref(ref: Any) -> Optional[Dict[str, Optional[str]]]:
    """把 ``ev2:{market}:{code}:{report}:{kind}:{announce}`` 拆回字段；不合格式返回 None。"""
    parts = str(ref or "").split(":")
    if len(parts) != 6 or parts[0] != _REF_PREFIX:
        return None
    return {
        "market": parts[1] or None,
        "code": parts[2] or None,
        "report_date": None if parts[3] == "unknown_report" else parts[3],
        "kind": None if parts[4] == "unknown_kind" else parts[4],
        "announcement_date": None if parts[5] == "unknown_announce" else parts[5],
    }


def build_event_group_ref(*, market: Any, code: Any, report_date: Any) -> str:
    """业绩事件阶段分组的引用：``ev2g:{market}:{code}:{report_date}``。"""
    return "{prefix}:{market}:{code}:{report}".format(
        prefix=_GROUP_PREFIX,
        market=str(market or "").strip().lower() or "unknown",
        code=normalize_code(code) or "unknown",
        report=normalize_date(report_date) or "unknown_report",
    )


def event_group_ref(ref: Any) -> Optional[str]:
    """从 ``ev2`` 引用得到阶段分组；市场事件（无报告期/非业绩类型）返回 None。"""
    parsed = parse_event_ref(ref)
    if not parsed or not parsed.get("report_date"):
        return None
    if not event_stage(parsed.get("kind")):
        return None
    return build_event_group_ref(market=parsed["market"], code=parsed["code"], report_date=parsed["report_date"])


@dataclass(frozen=True)
class EventComparison:
    verdict: str
    reason: str
    similarity: Optional[float] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "verdict": self.verdict,
            "reason": self.reason,
            "similarity": self.similarity,
        }


def compare_events(
    left: EventIdentity,
    right: EventIdentity,
    *,
    left_text: Any = "",
    right_text: Any = "",
    similarity_threshold: float = 0.6,
) -> EventComparison:
    """判断两个身份是否同一事件。

    判定顺序（先硬约束，再文本）：
    1. 市场/代码不同 → different
    2. 类型不同 → different
    3. 报告期都已知且不同 → different
    4. 公告日都已知且相同 → same
    5. 文本都可用 → 相似度 >= 阈值记 same，否则 different
    6. 其余 → undecided（缺字段不猜）
    """
    if left.market != right.market or left.code != right.code:
        return EventComparison(VERDICT_DIFFERENT, "different_code")
    if left.kind != right.kind:
        return EventComparison(VERDICT_DIFFERENT, "different_kind")
    if left.report_date and right.report_date and left.report_date != right.report_date:
        return EventComparison(VERDICT_DIFFERENT, "different_report_period")
    if left.announcement_date and right.announcement_date:
        if left.announcement_date == right.announcement_date:
            return EventComparison(VERDICT_SAME, "same_announcement_date")
        similarity = text_similarity(left_text, right_text)
        if similarity is None and left.digest and right.digest:
            similarity = 1.0 if left.digest == right.digest else None
        if similarity is not None:
            verdict = VERDICT_SAME if similarity >= similarity_threshold else VERDICT_DIFFERENT
            reason = "similar_text" if verdict == VERDICT_SAME else "different_text"
            return EventComparison(verdict, reason, round(similarity, 4))
        return EventComparison(VERDICT_UNDECIDED, "different_announcement_date_without_text")
    similarity = text_similarity(left_text, right_text)
    if similarity is not None:
        verdict = VERDICT_SAME if similarity >= similarity_threshold else VERDICT_DIFFERENT
        reason = "similar_text" if verdict == VERDICT_SAME else "different_text"
        return EventComparison(verdict, reason, round(similarity, 4))
    return EventComparison(VERDICT_UNDECIDED, "insufficient_fields")
