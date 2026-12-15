# -*- coding: utf-8 -*-
"""每日复盘的重要事件读层：只读同日证据，不取网、不推送、不推断涨因。

最新视图可把入选事件落到本地 ``data/cache/workbench/events/``，用于保留首次可见
时间和首次映射依据；历史回放只读，不补写。
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from datetime import datetime, time
from pathlib import Path
from typing import Any, Dict, List, Sequence
from urllib.parse import urlsplit

from src.services.market_news_cache import cache_path
from src.services.news_flash_service import daily_path, normalize_title
from src.services.news_quality import CATEGORY_ORDER, classify

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EVENT_ARCHIVE_DIR = PROJECT_ROOT / "data" / "cache" / "workbench" / "events"
COMPANY_NEWS_DIR = PROJECT_ROOT / "data" / "cache" / "company_news"
HOT_THEME_LIMIT = 3
# 题材热点：不要求官方确认，但必须带可核事件词；纯盘面异动/涨停标题只算行情播报，不聚合。
HOT_THEME_EVENT_WORDS = (
    "上市", "IPO", "估值", "融资", "递表", "借壳", "资产注入", "参股", "入股",
    "并购", "重组", "开源", "大模型", "官宣", "发布会", "量产", "订单", "中标",
    "获批", "批复", "规划", "意见", "方案", "通知", "补贴", "试点", "涨价",
    "提价", "突破", "签约", "合作", "供货", "牌照", "白皮书",
)
HOT_THEME_MOMENTUM_WORDS = ("概念", "涨停", "连板", "龙头", "爆发", "拉升")
HOT_THEME_WORDS = HOT_THEME_EVENT_WORDS + HOT_THEME_MOMENTUM_WORDS
HOT_THEME_STRONG_WORDS = ("概念", "涨停", "连板", "龙头", "爆发", "拉升")
HOT_THEME_RECAP_WORDS = (
    "复盘", "资金流向", "主力资金", "净流入", "净流出", "龙虎榜", "收盘",
    "行情播报", "涨幅偏离", "成交额", "沪指", "创指", "大盘",
)
_THEME_ASCII_STOP = {"IPO", "AI", "ETF", "A", "H", "US", "PE", "PB", "CPO", "PCB", "GPU", "API", "POC"}
_THEME_NAME_STOP = {
    "这一", "该", "板块", "两大", "三大", "多只", "个股", "产业链", "概念股",
    "相关", "龙头", "题材", "全线",
}
DEFAULT_EVENT_LIMIT = 3
MAX_CORROBORATING_REPORTS = 3
MARKET_OPEN = time(9, 30)
MORNING_CLOSE = time(11, 30)
AFTERNOON_OPEN = time(13, 0)
MARKET_CLOSE = time(15)
EVENT_WORDS = (
    "组建", "重组", "涨价", "提价", "供不应求", "紧缺", "停产", "减产", "出口管制",
    "限制出口", "关税", "补贴", "试点", "中标", "业绩预告", "制裁", "降准", "降息",
    "规划", "意见", "办法", "条例", "批复", "核准", "批准",
)
PRICE_WORDS = ("涨价", "提价", "调价", "供应", "紧缺", "供不应求", "价格")
CCL_WORDS = ("覆铜板", "电子布", "电子级玻纤")
GROUP_RE = re.compile(r"中国[\u4e00-\u9fff]{2,12}?集团")
_QUOTE_SOURCE_STOP = {"领事直通车", "新华社", "人民财讯", "央视新闻", "中证金牛座", "同花顺", "东方财富"}
_PROGRAM_NAME_RE = re.compile(r"关于开展[“《]([^”》]{2,30})[”》]")
_POLICY_ACTION_TERMS = ("免签", "集采", "出口管制", "关税", "降准", "降息", "医保谈判")
_POLICY_OBJECT_TERMS = {"出口管制", "关税"}
# 纯流动性操作/海外机构预测：用户口径「毫无价值，不要发」，不进事件卡。
LOW_VALUE_EVENT_WORDS = (
    "逆回购", "正回购", "买断式逆回购", "公开市场操作", "MLF", "中期借贷便利",
    "国库现金定存", "BNEF", "NEF", "彭博新能源财经", "行业走向成熟",
    "集邦咨询", "TrendForce", "Counterpoint", "Omdia", "CINNO", "群智咨询",
    "研报", "机构：", "投资避雷针", "需求征集", "生猪产品价格",
)
# 已核实的事件方向 -> 复盘行业名（只登记语义明确、不会误配的映射）。
EVENT_SECTOR_ALIASES = {
    "基础教育": "教育",
    "教育信息化": "教育",
    "职业教育": "教育",
}
CATEGORY_LABELS = {"policy": "政策", "industry": "产业", "company": "公司", "market": "市场"}
FACT_STATUS_LABELS = {
    "confirmed": "已确认",
    "proposed": "拟组建",
    "denied": "已否认",
    "announced": "已发布",
    "conflict": "表述冲突",
    "reported": "市场报道",
    "unverified": "待核",
}
LISTING_STATUS_LABELS = {
    "denied": "上市公司否认资产注入",
    "no_comment": "公司不予置评",
    "unverified": "上市关系未披露",
}
# 只让「重大且够热」的事件进入卡片：中央/部委正式动作、行业级供需冲击、
# 重大重组或贸易管制。例会、征集、公示、标准、研报和单公司日常公告不进。
_MAJOR_ROUTINE_WORDS = (
    "征集", "公示", "征求意见", "标准制修订", "名录更新", "会议", "调研", "座谈",
    "论坛", "活动", "讲话", "致辞", "周报", "早报", "晚报", "避雷针", "研报",
    "机构：", "论证", "保障措施项下", "达到规定数量",
)
_MAJOR_FORMAL_POLICY_WORDS = ("规划", "意见", "办法", "条例")
_MAJOR_TRADE_WORDS = ("出口管制", "限制出口", "暂停所有", "暂停出口", "关税", "制裁")
_MAJOR_SUPPLY_WORDS = (
    "涨价", "提价", "上调", "供不应求", "紧缺", "停产", "减产", "暂停所有",
    "暂停出口", "涨价函",
)
_MAJOR_POLICY_TEST_WORDS = ("试点", "通知", "方案")
_MAJOR_LEVEL_3_WORDS = (
    "中共中央", "国务院", "中办", "国办", "中央办公厅", "国务院办公厅",
    "国务院国资委", "国资委",
)
_MAJOR_LEVEL_2_WORDS = (
    "工信部", "工业和信息化部", "发改委", "国家发展改革委", "商务部", "财政部",
    "中国人民银行", "央行", "外交部", "证监会", "海关总署", "国家能源局",
    "教育部", "科技部", "国家数据局", "市场监管总局", "国家卫健委",
)


def _read_source(path: Path, as_of: str, label: str) -> tuple[List[dict], dict]:
    """不用最近快照回退；损坏、失败和未采集与正常空结果分别报告。"""
    coverage = {"label": label, "status": "missing", "count": 0}
    if not path.is_file():
        return [], {**coverage, "reason": "当日未采集"}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], {**coverage, "status": "error", "reason": "当日缓存无法读取"}
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        return [], {**coverage, "status": "error", "reason": "当日缓存格式无效"}
    if payload.get("as_of", payload.get("date")) != as_of:
        return [], {**coverage, "status": "error", "reason": "缓存日期与复盘日不一致"}
    rows = []
    skipped = 0
    for item in payload["items"]:
        if not isinstance(item, dict):
            skipped += 1
            continue
        stamp = _timestamp(item.get("published_at"))
        if stamp is None or stamp.date().isoformat() != as_of or not item.get("title"):
            skipped += 1
            continue
        rows.append(item)
    coverage.update(status="ok", count=len(rows))
    reasons = []
    if skipped:
        reasons.append(f"{skipped} 条日期/结构不完整或非当日消息已排除")
    if payload.get("failures") or payload.get("status", "ok") != "ok":
        reasons.append("采集源部分失败或当日快照不完整")
    if reasons:
        coverage.update(status="limited", reason="；".join(reasons))
    return rows, coverage


def _timestamp(value: Any) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(value or "").replace("/", "-"))
    except ValueError:
        return None
    if stamp.tzinfo is not None:
        from zoneinfo import ZoneInfo

        stamp = stamp.astimezone(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    return stamp


def _url(value: Any) -> str | None:
    text = str(value or "").strip()
    try:
        parsed = urlsplit(text)
    except (TypeError, ValueError):
        return None
    return text if parsed.scheme in ("https", "http") and parsed.netloc else None


def _evaluation(row: dict) -> dict:
    value = row.get("evaluation")
    return value if isinstance(value, dict) else {}


def _session(stamp: datetime) -> str:
    """按发布时间给时段，不推断「这是报道还是回顾」；午休不是连续交易。"""
    if stamp.time() < MARKET_OPEN:
        return "盘前发布"
    if stamp.time() < MORNING_CLOSE:
        return "交易时段"
    if stamp.time() < AFTERNOON_OPEN:
        return "午间休市"
    if stamp.time() < MARKET_CLOSE:
        return "交易时段"
    return "盘后发布"


def _strength(row: dict) -> int:
    value = _evaluation(row).get("strength")
    return int(value) if isinstance(value, (int, float)) and math.isfinite(value) and 1 <= value <= 5 else 0


def _is_low_value_event(text: str) -> bool:
    lowered = str(text or "").lower()
    return any(word.lower() in lowered for word in LOW_VALUE_EVENT_WORDS)


def _group_text(rows: Sequence[dict]) -> str:
    return " ".join(
        f"{row.get('title') or ''} {row.get('summary') or ''}" for row in rows
    )


def _official_level(text: str) -> int:
    """粗略区分中央/部委/地方；只用于排序和准入门槛，不做事实结论。"""
    if any(word in text for word in _MAJOR_LEVEL_3_WORDS):
        return 3
    if any(word in text for word in _MAJOR_LEVEL_2_WORDS):
        return 2
    if re.search(r"[1-9]\d?部门", text):
        return 2
    if any(word in text for word in ("省", "市", "区", "县", "协会", "联盟")):
        return 1
    return 0


def _major_tier(rows: Sequence[dict], kind: str, strength: int) -> int:
    """0=不展示；2=重大；3=重大且带中央/贸易/重组级别。

    这是准入门槛，不是新闻价值评分：宁可少显示，也不拿例会、征集、研报
    或单公司日常公告填满卡片。
    """
    text = _group_text(rows)
    routine = any(word in text for word in _MAJOR_ROUTINE_WORDS)
    official = _official_level(text)
    trade = any(word in text for word in _MAJOR_TRADE_WORDS)
    formal = any(word in text for word in _MAJOR_FORMAL_POLICY_WORDS)
    supply = any(word in text for word in _MAJOR_SUPPLY_WORDS)
    if kind == "organization" and any(word in text for word in ("组建", "重组", "成立")) and official >= 2:
        return 3
    if trade and official >= 2 and strength >= 4:
        return 3
    if official >= 3 and formal and strength >= 4:
        return 3
    if official >= 2 and formal and strength >= 4 and not routine:
        return 2
    if official >= 2 and any(word in text for word in _MAJOR_POLICY_TEST_WORDS) and strength >= 4 and not routine:
        return 2
    if supply and strength >= 4 and not routine:
        return 2
    if official >= 3 and strength >= 5 and not routine:
        return 2
    return 0


def _major_score(rows: Sequence[dict], tier: int, strength: int) -> int:
    text = _group_text(rows)
    return (
        tier * 100
        + strength * 10
        + _official_level(text) * 5
        + min(len(rows), MAX_CORROBORATING_REPORTS) * 2
    )


def _sector_names(rows: Sequence[dict]) -> List[str]:
    names: List[str] = []
    for row in rows:
        sectors = _evaluation(row).get("sectors")
        for name in sectors if isinstance(sectors, list) else []:
            text = str(name or "").strip()
            if text and text not in names:
                names.append(text)
    return names[:4]


def _direction_payload(
    verdict: str,
    positive: Sequence[str],
    negative: Sequence[str],
    reason: str,
    limits: str,
    horizon: str = "短期",
    confidence: str = "中",
) -> dict:
    pos = [str(item) for item in positive if str(item).strip()][:3]
    neg = [str(item) for item in negative if str(item).strip()][:3]
    if pos and neg:
        summary = f"{'、'.join(pos)}偏利好；{'、'.join(neg)}偏利空"
    elif pos:
        summary = f"{'、'.join(pos)}：{verdict}；暂无直接利空"
    elif neg:
        summary = f"{'、'.join(neg)}：{verdict}；暂无直接利好"
    else:
        summary = "方向不明确"
    return {
        "verdict": verdict,
        "summary": summary,
        "positive": pos,
        "negative": neg,
        "reason": reason,
        "limits": limits,
        "horizon": horizon,
        "confidence": confidence,
    }


def _identity(row: dict, category: str = "") -> tuple[str, str]:
    text = f"{row['title']} {row.get('summary') or ''}"
    if any(word in text for word in ("组建", "央企名录", "新央企")):
        entity = GROUP_RE.search(text)
        if entity:
            return f"organization:{entity.group()}", "organization"
    if any(word in text for word in CCL_WORDS) and any(word in text for word in PRICE_WORDS):
        return "supply_price:electronic_cloth_ccl", "supply_price"
    if category == "policy":
        # 同一政策常被拆成多条标题：优先用「关于开展……的通知」里的专项名称
        # （如「智赋万企」），其次引号专项名，最后用政策动作 + 年份/国家数
        # （如免签延长 49 国、至 2028 年）。
        program = _PROGRAM_NAME_RE.search(text)
        if program:
            normalized = normalize_title(program.group(1))
            if len(normalized) >= 4:
                return f"policy_program:{normalized}", "policy"
        for token in re.findall(r"[“《]([^”》]{2,40})[”》]", text):
            if token in _QUOTE_SOURCE_STOP:
                continue
            normalized = normalize_title(token)
            if len(normalized) >= 4:
                return f"policy_program:{normalized}", "policy"
        for term in _POLICY_ACTION_TERMS:
            if term not in text:
                continue
            numbers = "|".join(sorted(set(re.findall(r"\d{4}|\d+国|\d+%|第\d+批", text))))
            target = ""
            if term in _POLICY_OBJECT_TERMS:
                hit = re.search(
                    rf"对([^，。；：]{{1,30}}?)(?:实施|加征|征收|开展|进行|继续)?{re.escape(term)}",
                    text,
                )
                target = normalize_title(hit.group(1)) if hit else ""
            descriptor = "|".join(part for part in (numbers, target) if part)
            # 只有动作词不够：没有年份/数量/政策对象时，不把不同对象合并。
            if descriptor:
                return f"policy_action:{term}:{descriptor}", "policy"
    return f"headline:{normalize_title(row['title'])}", "other"


_GROUP_DENIED_RE = re.compile(r"(否认|从未|不存在|不实|辟谣).{0,6}(组建|成立|设立)|(组建|成立|设立).{0,6}(被否认|不实|传闻不实)")
_GROUP_CONFIRMED_RE = re.compile(
    r"(经.{0,12}批准|国务院批准|批准|批复|核准|同意)[，,、\s]{0,6}(组建|设立|成立)|"
    r"(已|正式|完成)(组建|设立|成立)"
)
_GROUP_PROPOSED_RE = re.compile(r"(拟|计划|筹备).{0,8}(组建|设立|成立)|方案.{0,8}(尚未|未)获批")
_LISTING_DENIED_RE = re.compile(
    r"(否认|无|没有|不存在|不实|澄清).{0,10}(资产注入|注入|上市平台|股权划转|重组|关联)|"
    r"(资产注入|注入|上市平台|股权划转|重组|关联).{0,10}(传闻|不实|澄清|否认)"
)


def _organization_facts(rows_or_text: Any) -> dict:
    """分别判断「集团是否获批/组建」与「上市公司是否有关联/资产注入」。

    多条来源合并判断，但不能用一条「否认资产注入」去否定集团组建。每条依据保留
    对应标题，供卡片展示；没有明确措辞时默认「已发布消息」而非已确认。
    """
    if isinstance(rows_or_text, str):
        rows = [{"title": rows_or_text, "summary": ""}]
    else:
        rows = list(rows_or_text or [])
    denied = confirmed = proposed = False
    listing_denied = listing_no_comment = False
    group_evidence: List[str] = []
    listing_evidence: List[str] = []
    for row in rows:
        text = f"{row.get('title') or ''} {row.get('summary') or ''}"
        title = str(row.get("title") or "").strip()
        if _GROUP_DENIED_RE.search(text):
            denied = True
            group_evidence.append(title)
        if _GROUP_CONFIRMED_RE.search(text):
            confirmed = True
            group_evidence.append(title)
        if _GROUP_PROPOSED_RE.search(text):
            proposed = True
            group_evidence.append(title)
        if _LISTING_DENIED_RE.search(text):
            listing_denied = True
            listing_evidence.append(title)
        elif "不予置评" in text:
            listing_no_comment = True
            listing_evidence.append(title)
    if denied and confirmed:
        group = "conflict"
    elif denied:
        group = "denied"
    elif confirmed:
        group = "confirmed"
    elif proposed:
        group = "proposed"
    else:
        group = "announced"
    listing = "denied" if listing_denied else "no_comment" if listing_no_comment else "unverified"
    return {
        "group": group,
        "group_evidence": "；".join(dict.fromkeys(group_evidence)),
        "listing": listing,
        "listing_evidence": "；".join(dict.fromkeys(listing_evidence)),
    }


def _impact(kind: str, context: Any = "") -> tuple[str, List[str], str, str]:
    # 仅给产业结构/核验路径，不将“涨价”统一解释为全链受益。
    if kind == "supply_price":
        return (
            "电子布 / 铜箔 / 电子树脂 → 覆铜板（CCL）→ PCB；仅为产业结构，不代表全部受益。",
            ["核实具体产品、规格与生效日，区分涨价函、公司回应和市场传闻。",
             "电子布、覆铜板分别核验；覆铜板成本上升能否向下游传导仍待确认。"],
            "原料涨价也可能压缩中下游利润，不能据此认定整条链受益。",
            "reported",
        )
    if kind == "organization":
        facts = _organization_facts(context)
        group = facts["group"]
        listing = facts["listing"]
        if group == "conflict":
            impact = "原文同时出现批准/已组建与否认表述，事实存在冲突；不能按单一方向写结论，需核对国资委公告和上市公司公告。"
            risk = "冲突表述下不要推断任何上市公司受益或关系成立。"
        elif group == "denied":
            impact = "原文否认/不实/从未组建，集团组建本身未成立；上市公司关系也未核。"
            risk = "否认集团组建的消息不能用来推演受益股票。"
        elif group == "proposed":
            impact = "原文仍是拟组建/方案阶段，尚未获批；上市平台、股权划转和资产注入方案均待披露。"
            risk = "拟议方案可能不获批；不能把拟组建写成已组建，也不能证明上市公司受益。"
        elif group == "confirmed":
            impact = "原文明确已获批准或已完成组建；上市平台、股权划转和资产注入方案仍待披露。组织设立 → 股权 / 资产归属 → 核验上市公司关系；不等同于已启动资产注入。"
            risk = "集团获批或成立本身不能证明某家上市公司受益。"
        else:
            impact = "原文发布组建消息，是否完成批复/工商登记以公告为准；上市平台、股权划转和资产注入方案尚未披露。组织设立 → 股权 / 资产归属 → 核验上市公司关系；不等同于已启动资产注入。"
            risk = "组建消息本身不能证明某家上市公司受益，不能把「发布消息」写成「已完成组建」。"
        if listing == "denied":
            impact += " 上市公司已否认资产注入/关联传闻；集团组建不能外推为资产注入。"
            risk += " 上市公司已明确否认资产注入，不能把两者混为一谈。"
        elif listing == "no_comment":
            impact += " 上市公司对资产注入不予置评；不予置评既不等于确认，也不等于否认。"
            risk += " 不予置评不能当作资产注入已确认或已否认。"
        else:
            impact += " 上市公司关联/资产注入尚未披露，待核。"
        return (
            impact,
            ["核对国资委公告、正式批复、股权划转和上市公司公告；分别记录集团状态与上市公司关系。"],
            risk,
            group,
        )
    return (
        "影响链尚未核实，需用政策原文、公司公告或主营证据补齐。",
        ["核实原文、执行条件及公司直接关系，再观察后续价格和成交证据。"],
        "事件与同日行情并存不构成因果证据，不据此生成买卖信号。",
        "unverified",
    )


def _direction(kind: str, rows: Sequence[dict], category: str = "policy") -> dict:
    """给事件一个「对谁、偏利好还是偏利空」的方向；证据不足就写不明确。"""
    text = _group_text(rows)
    sectors = _sector_names(rows)
    horizon = str(_evaluation(rows[0]).get("horizon") or "短期") if rows else "短期"
    price_up = any(word in text for word in ("涨价", "提价", "上调", "供不应求", "紧缺", "停产", "减产", "暂停所有", "暂停出口"))
    price_down = any(word in text for word in ("跌价", "降价", "下调", "回落", "过剩", "价格下跌"))

    if kind == "organization":
        facts = _organization_facts(rows)
        group = facts["group"]
        if group == "denied":
            return _direction_payload(
                "不明确", [], [], "原文否认或澄清了组建/成立消息，事件本身未成立。",
                "不据此判断任何板块或个股受益。", horizon, "低",
            )
        if group == "conflict":
            return _direction_payload(
                "不明确", [], [], "原文同时出现批准/已组建与否认表述，事实存在冲突。",
                "先核对国资委公告和上市公司公告，不按单一方向写结论。", horizon, "低",
            )
        verdict = "结构性偏利好（待批）" if group == "proposed" else "结构性偏利好"
        limits = "集团获批/组建不等于资产注入；具体上市公司关系未披露时不判断个股。"
        if facts["listing"] == "denied":
            limits = "上市公司已否认资产注入；集团组建不能外推为上市公司受益。"
        elif facts["listing"] == "no_comment":
            limits = "上市公司对资产注入不予置评，既不等于确认也不等于否认。"
        return _direction_payload(
            verdict, sectors or ["央企重组"], [],
            "央企/国企专业化整合，提升行业集中度；不是需求扩张或产品涨价。",
            limits, "中期", "中" if group == "confirmed" else "低",
        )

    if kind != "policy" and (kind == "supply_price" or price_up or price_down):
        if any(word in text for word in CCL_WORDS) and (price_up or price_down):
            if price_down:
                return _direction_payload(
                    "上游偏利空", ["覆铜板", "PCB"], ["电子布", "电子级玻纤"],
                    "电子布价格下跌，上游价格和毛利承压；下游成本下降。",
                    "价格下跌也可能来自需求走弱，不能只看成本改善。", horizon,
                )
            return _direction_payload(
                "上游偏利好", ["电子布", "电子级玻纤"], ["覆铜板", "PCB"],
                "电子布涨价，上游量价受益；覆铜板/PCB 成本上升。",
                "涨价能否向下游传导仍待确认，不能认定整条链都受益。", horizon,
            )
        if any(word in text for word in ("硅片", "电池片")) and price_down:
            return _direction_payload(
                "上游偏利空", ["光伏电站", "绿电运营"], ["硅片", "电池片"],
                "硅片/电池片价格下跌，上游盈利承压；下游成本下降。",
                "终端需求回落可能抵消成本改善，方向不是单边利好。", horizon,
            )
        if any(word in text for word in ("钴", "稀土", "稀有金属")) and price_up:
            return _direction_payload(
                "上游偏利好", sectors, ["电池", "正极材料"],
                "供给收缩/出口暂停，钴等上游资源价格预期改善；下游成本上升。",
                "价格弹性和库存未知，不等于所有下游环节都受损。", horizon,
            )
        if price_up:
            return _direction_payload(
                "上游偏利好", sectors, [],
                "供给收缩或涨价，相关上游环节量价受益。",
                "涨价能否持续、能否传导到下游仍待确认。", horizon,
            )
        if price_down:
            return _direction_payload(
                "偏利空", [], sectors,
                "价格下跌，相关环节价格和毛利承压。",
                "成本下降可能利好下游，但需求走弱时不能只看成本。", horizon,
            )
        if any(word in text for word in _MAJOR_SUPPLY_WORDS):
            return _direction_payload(
                "上游偏利好", sectors, [],
                "供给收缩，相关上游环节量价预期改善。",
                "实际影响取决于库存、复产时间和需求，不直接推个股。", horizon,
            )

    if any(word in text for word in _MAJOR_TRADE_WORDS):
        return _direction_payload(
            "结构性", ["国产替代", "非受限产能"], ["出口依赖", "海外收入占比高"],
            "出口管制/关税改变供需和准入，国产替代偏利好，出口依赖环节偏利空。",
            "管制清单、适用范围和执行时间未明确前，不判断具体公司。", horizon, "中",
        )

    if "免签" in text:
        return _direction_payload(
            "偏利好", ["入境旅游", "航空机场", "免税"], [],
            "单方面免签延长，入境游和航空需求预期改善。",
            "政策已落地，但客流恢复还取决于航班和消费，不等于业绩立即兑现。", horizon,
        )
    if "教育" in text.replace("教育部", ""):
        return _direction_payload(
            "偏利好（政策）", ["教育", "教育信息化", "智慧教育"], [],
            "基础教育高质量发展意见出台，优质教育供给和信息化投入预期提升。",
            "政策是中期方向，不等于短期订单或所有教育股受益。", horizon,
        )
    if "生物制造" in text or "合成生物" in text:
        return _direction_payload(
            "偏利好（规划）", ["生物制造", "合成生物", "生物医药"], [],
            "生物制造十五五规划明确产值目标，产业方向和中长期投入预期改善。",
            "规划是方向性文件，不等于短期订单或业绩。", "中期",
        )
    if "城市治理" in text or "智慧城市" in text:
        return _direction_payload(
            "偏利好（试点）", sectors or ["智慧城市", "人工智能", "政务信息化"], [],
            "多部门开展人工智能+城市治理试点，政务和城市治理场景投入预期提升。",
            "试点城市数量、资金和项目清单未披露，不等于短期订单。", horizon,
        )
    if "人工智能" in text or "AI" in text:
        return _direction_payload(
            "偏利好（主题）", sectors or ["AI应用", "AI算力"], [],
            "人工智能相关政策/融资支持改善预期，应用和算力环节受益。",
            "讲话、融资支持或试点不等同于订单和利润，具体看落地项目。", horizon,
        )
    if "微短剧" in text and any(word in text for word in ("治理", "监管", "整治")):
        return _direction_payload(
            "结构性偏利空", ["合规内容", "头部平台"], ["微短剧", "传媒"],
            "微短剧专项治理压缩低质内容供给，合规头部相对受益、题材板块承压。",
            "监管执行力度和范围未定，不判断具体公司。", horizon,
        )
    if any(word in text for word in ("整治", "专项整治", "治理行动", "限制", "禁止", "立案", "处罚", "取消")):
        return _direction_payload(
            "偏利空", ["合规龙头"], sectors,
            "监管收紧/整治，相关板块风险偏好和盈利预期承压。",
            "监管范围和执行力度未定，合规龙头也可能相对受益。", horizon,
        )

    if category == "company" or kind == "company":
        if any(word in text for word in ("中标", "订单", "增资", "收购", "获批", "合同", "量产")):
            return _direction_payload(
                "偏利好", sectors, [], "公司层面订单/融资/并购事件，直接改善预期。",
                "单公司事件，不代表整个板块；金额和落地进度仍需核对。", horizon,
            )
        if any(word in text for word in ("终止", "立案", "处罚", "下滑", "亏损", "停牌")):
            return _direction_payload(
                "偏利空", [], sectors, "公司层面终止/立案/处罚事件，短期承压。",
                "单公司事件，不代表整个板块。", horizon,
            )
        return _direction_payload(
            "中性", sectors, [], "单公司事件，暂无明确的板块级方向。",
            "不把单公司公告外推为板块利好或利空。", horizon, "低",
        )

    if category == "industry":
        if any(word in text for word in ("中标", "订单", "突破", "量产", "供不应求", "紧缺")):
            return _direction_payload(
                "偏利好（产业）", sectors, [],
                str(_evaluation(rows[0]).get("thesis") or "产业订单/供给变化改善预期。"),
                "产业事件仍要看价格、订单和公司暴露，不直接推个股。", horizon,
            )
        if any(word in text for word in ("下滑", "亏损", "召回", "事故")):
            return _direction_payload(
                "偏利空（产业）", [], sectors,
                str(_evaluation(rows[0]).get("thesis") or "产业需求/供给走弱。"),
                "产业事件不等于所有公司受损，需看具体环节。", horizon,
            )
        return _direction_payload(
            "中性", sectors, [], "产业事件，方向取决于价格、订单和竞争格局。",
            "没有价格/订单证据时不硬给利好利空。", horizon, "低",
        )

    if sectors and (kind == "policy" or category == "policy"):
        return _direction_payload(
            "偏利好（政策）", sectors, [],
            str(_evaluation(rows[0]).get("thesis") or "政策方向明确，具体落地看执行文件和配套资金。"),
            "政策方向不等于短期订单/业绩；受益环节取决于资金规模和公司暴露。", horizon,
        )

    if kind == "market" or category == "market":
        if any(word in text for word in ("加息", "收益率上升", "收紧")):
            return _direction_payload(
                "结构性偏利空", ["银行", "保险"], ["高估值成长"],
                "海外利率上行/收紧，高估值成长承压，金融股相对受益。",
                "A 股传导还看汇率、外资和国内政策，不直接推个股。", horizon, "低",
            )
        return _direction_payload(
            "中性", sectors, [], "宏观/资金面事件，方向取决于后续政策和市场定价。",
            "不把单日资金面波动当作板块趋势。", horizon, "低",
        )

    return _direction_payload(
        "不明确", sectors, [],
        "事件类型或影响链未明确，暂时不能给出可靠方向。",
        "不硬猜利好利空；等官方文件、价格或公司公告补齐。", horizon, "低",
    )


def _clues(rows: List[dict], watch_codes: Sequence[str]) -> List[dict]:
    """现有 LLM 个股仅作线索，不把名称索引校验升级成主营/受益验证。"""
    clues: Dict[str, dict] = {}
    for row in rows:
        stocks = _evaluation(row).get("stocks")
        for stock in stocks if isinstance(stocks, list) else []:
            if not isinstance(stock, dict):
                continue
            code = str(stock.get("code") or "")
            if not re.fullmatch(r"[036]\d{5}", code):
                continue
            clues.setdefault(code, {
                "code": code, "name": str(stock.get("name") or code),
                "reason": str(stock.get("reason") or "关联关系待核"),
                "in_watchlist": code in watch_codes,
                "source_title": row["title"], "source_url": _url(row.get("url")),
            })
    return list(clues.values())


def _market_context(review: dict, as_of: str, clues: List[dict], rows: List[dict]) -> dict:
    context: Dict[str, Any] = {
        "status": "missing", "stocks": [], "sectors": [],
        "note": "无同口径板块数据；不使用相近行业代替，成交额放大倍数暂未覆盖。",
    }
    if review.get("as_of") != as_of or review.get("status") != "ok":
        context["note"] = "同日完整复盘行情不可用，不用旧行情或日线近似判断涨停表现。"
        return context
    listed = {str(item.get("code")): item for item in
              (review.get("limit_up") or []) + (review.get("broken") or [])}
    index = review.get("pool_index") or {}
    for clue in clues:
        code = clue["code"]
        pool = index.get(code) or {}
        stock = listed.get(code) or {}
        kind = pool.get("kind")
        if kind not in ("limit_up", "broken"):
            continue
        context["stocks"].append({
            "code": code, "name": stock.get("name") or clue["name"], "kind": kind,
            "change_pct": stock.get("change_pct"), "first_seal": pool.get("first_seal"),
        })
    sectors = {
        name for row in rows for name in (_evaluation(row).get("sectors") or [])
        if isinstance(name, str)
    }
    from src.services.market_review_service import board_quote

    counts = review.get("sector_counts") or {}
    reviewed = {
        row.get("industry"): row for row in (review.get("sectors") or [])
        if row.get("industry")
    }
    sector_rows: Dict[str, Dict[str, Any]] = {}
    for name in sorted(sectors):
        candidates = [name]
        alias = EVENT_SECTOR_ALIASES.get(name)
        if alias and alias not in candidates:
            candidates.append(alias)
        matched_name = name
        stat: Dict[str, Any] = {}
        quote: Dict[str, Any] = {}
        for candidate in candidates:
            stat = counts.get(candidate) or reviewed.get(candidate) or {}
            quote = board_quote(as_of, candidate) or reviewed.get(candidate) or {}
            if stat or quote:
                matched_name = candidate
                break
        if not stat and not quote:
            continue
        change = quote.get("change_pct")
        if change is None:
            change = quote.get("board_change")
        sector_rows[matched_name] = {
            "industry": matched_name,
            "board_change": change,
            "limit_up": stat.get("limit_up"),
            "broken": stat.get("broken"),
        }
    context["sectors"] = list(sector_rows.values())
    if sector_rows:
        parts: List[str] = []
        missing: List[str] = []
        for row in sector_rows.values():
            name = row["industry"]
            change = row.get("board_change")
            limit_up = row.get("limit_up")
            broken = row.get("broken")
            bits: List[str] = []
            if change is not None:
                bits.append(f"{change:+.2f}%")
            elif "板块涨幅" not in missing:
                missing.append("板块涨幅")
            if limit_up is not None or broken is not None:
                bits.append(
                    f"涨停 {limit_up if limit_up is not None else '—'} / "
                    f"炸板 {broken if broken is not None else '—'}"
                )
            elif "涨停/炸板计数" not in missing:
                missing.append("涨停/炸板计数")
            if bits:
                parts.append(f"{name} " + "，".join(bits))
        context["note"] = "同口径行业：" + "；".join(parts)
        context["note"] += "；" + ("缺 " + "、".join(missing) if missing else "字段完整")
    elif context["stocks"]:
        context["note"] = "有同日个股涨停/炸板记录；无同口径板块数据，不使用相近行业代替。"
    context["status"] = "observed" if context["stocks"] or context["sectors"] else "missing"
    return context


def _company_news_rows(as_of: str) -> List[dict]:
    """读当日个股快讯缓存；没有该目录或没有当日条目时返回空，不影响主卡。"""
    if not COMPANY_NEWS_DIR.is_dir():
        return []
    rows: List[dict] = []
    for path in sorted(COMPANY_NEWS_DIR.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(payload, dict):
            continue
        code = str(payload.get("code") or path.stem)
        for item in payload.get("items") or []:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            stamp = _timestamp(item.get("published_at"))
            item_date = str(item.get("date") or "")[:10]
            item_day = stamp.date().isoformat() if stamp else item_date
            if item_day != as_of:
                continue
            rows.append({
                "code": code,
                "title": title,
                "summary": str(item.get("summary") or ""),
                "published_at": stamp.isoformat(sep=" ") if stamp else str(item.get("published_at") or ""),
                "source_label": str(item.get("source") or "个股快讯"),
                "url": _url(item.get("url")),
            })
    return rows


def _is_market_recap(title: str) -> bool:
    """复盘、资金流向、板块涨跌幅这类盘面稿不是题材线索。"""
    if any(word in title for word in HOT_THEME_RECAP_WORDS):
        return True
    return bool(re.search(r"(概念|板块)(上涨|下跌|涨|跌)\s*[0-9]", title))


def _theme_identity(title: str) -> str:
    """把同一题材的不同标题（如「X概念早盘拉升」与「X冲刺万亿估值」）归到一起。"""
    text = str(title)
    if any(word in text for word in ("概念", "上市", "IPO", "估值", "融资", "涨停", "连板", "开源", "大模型", "官宣", "发布")):
        for token in re.findall(r"[A-Za-z][A-Za-z0-9+.\-]{2,24}", text):
            if token.upper() in _THEME_ASCII_STOP:
                continue
            if len(token) >= 4:
                return f"theme:{token}"
        match = re.search(r"([\u4e00-\u9fff]{2,10})(?:概念|板块|产业链|题材)", text)
        if match and match.group(1) not in _THEME_NAME_STOP:
            return f"theme:{match.group(1)}"
    return f"headline:{normalize_title(text)}"


def _hot_theme_groups(as_of: str) -> List[dict]:
    """按题材聚合当日个股快讯；至少覆盖 2 只股票，且必须有可核事件词。

    纯「急拉涨停 / 盘中走强 / 尾盘涨停 / 全线爆发」这类标题只是行情播报，
    不构成题材线索；避免把媒体标题直接当事件卡。
    """
    groups: Dict[str, dict] = {}
    for row in _company_news_rows(as_of):
        text = f"{row['title']} {row['summary']}"
        if _is_low_value_event(text) or any(word in text for word in _MAJOR_ROUTINE_WORDS):
            continue
        if _is_market_recap(row["title"]):
            continue
        if not any(word in text for word in HOT_THEME_EVENT_WORDS):
            continue
        hot = {word for word in HOT_THEME_WORDS if word in text}
        key = _theme_identity(row["title"])
        if not key.startswith("theme:"):
            continue
        group = groups.setdefault(key, {"key": key, "rows": [], "codes": set(), "hot": set()})
        group["rows"].append(row)
        group["codes"].add(row["code"])
        group["hot"].update(hot)
    ranked: List[dict] = []
    for group in groups.values():
        if len(group["codes"]) < 2:
            continue
        group["score"] = (
            len(group["codes"]) * 4 + len(group["hot"]) * 2
            + (3 if any(word in group["hot"] for word in HOT_THEME_STRONG_WORDS) else 0)
            + min(len(group["rows"]), 5)
        )
        ranked.append(group)
    ranked.sort(key=lambda group: (
        -group["score"], -len(group["codes"]),
        min(row["published_at"] for row in group["rows"]), group["key"],
    ))
    return ranked


def _hot_theme_card(group: dict, as_of: str, review: dict, watch_codes: Sequence[str]) -> dict:
    rows = sorted(group["rows"], key=lambda row: row["published_at"])
    primary = next(
        (row for row in rows if any(
            word in row["title"]
            for word in ("上市", "IPO", "估值", "融资", "借壳", "资产注入", "并购", "参股", "入股")
        )),
        rows[0],
    )
    theme = str(group["key"]).split(":", 1)[1]
    codes = sorted(group["codes"])
    try:
        from src.services.stock_name_index import name_of
    except Exception:  # noqa: BLE001 - 名称索引不可用不影响事件卡
        name_of = lambda code: ""  # type: ignore[assignment]
    clues = [{
        "code": code,
        "name": name_of(code) or code,
        "reason": "同日出现该题材快讯（热度线索，非受益确认）",
        "in_watchlist": code in watch_codes,
        "source_title": primary["title"],
        "source_url": primary["url"],
    } for code in codes]
    text = " ".join(f"{row['title']} {row['summary']}" for row in rows)
    sectors = [f"{theme}概念"]
    for tag in ("算力", "AI应用", "大模型", "华为昇腾", "芯片", "机器人", "量子科技", "存储", "PCB", "光模块", "消费电子"):
        if tag in text and tag not in sectors and tag not in theme:
            sectors.append(tag)
    direction = _direction_payload(
        "短线题材偏利好（待核）", sectors, [],
        f"同题材在 {len(codes)} 只个股快讯中出现，市场在炒「{theme}」；消息本身未必已证实，但可能被短线资金借题发挥。",
        "纯消息/传闻驱动，可能被证伪；不把题材映射当业绩或订单，高位追涨风险大。",
        "短期", "低",
    )
    sessions = [
        _session(_timestamp(row["published_at"]))
        for row in rows if _timestamp(row["published_at"])
    ]
    has_intraday = "交易时段" in sessions
    has_pre_market = "盘前发布" in sessions
    has_lunch_break = "午间休市" in sessions
    has_after_close = "盘后发布" in sessions
    after_close = has_after_close and not has_intraday and not has_pre_market and not has_lunch_break
    if has_intraday:
        observation = "盘中出现同题材集中报道，属于题材热度；不证明消息真实或个股受益，次日看分歧。"
    elif after_close:
        observation = "盘后出现同题材报道，不用于解释当天涨跌，等下一交易日验证。"
    else:
        observation = "仅作题材线索，等原文/公告确认。"
    sources: List[dict] = []
    seen = set()
    for row in rows:
        key = (row["title"], row["published_at"], row["source_label"])
        if key in seen:
            continue
        seen.add(key)
        stamp = _timestamp(row["published_at"])
        sources.append({
            "title": row["title"], "published_at": row["published_at"],
            "source_label": row["source_label"],
            "after_close": bool(stamp and stamp.time() >= MARKET_CLOSE),
            "session": _session(stamp) if stamp else None,
            "url": row["url"],
        })
    market_context = _market_context(review, as_of, clues, rows)
    return {
        "id": hashlib.sha256(f"{as_of}:{group['key']}".encode()).hexdigest()[:16],
        "title": primary["title"], "category": "题材",
        "first_published_at": rows[0]["published_at"],
        "last_published_at": rows[-1]["published_at"],
        "after_close": after_close,
        "has_pre_market": has_pre_market, "has_lunch_break": has_lunch_break,
        "has_intraday": has_intraday, "has_after_close": has_after_close,
        "fact": "；".join(dict.fromkeys(row["title"] for row in rows))[:300],
        "sources": sources[:8],
        "impact": (
            f"同题材在 {len(codes)} 只个股快讯中出现（{'、'.join(codes[:8])}），属于当日热度聚集；"
            "这类消息即使未最终证实，也可能被短线资金借题发挥；但只能按题材热度看，"
            "上市/估值/合作等关键事实仍需原文或公告确认，不能据此认定个股受益。"
        ),
        "checkpoints": [
            "核对原始报道与公司公告，确认上市/估值/合作等关键事实。",
            "区分题材映射与公司主营，避免把概念当业绩。",
        ],
        "risk": "纯消息/传闻驱动，兑现不确定；题材退潮时回撤快。",
        "direction": direction, "event_type": "hot_theme",
        "major_tier": 1, "major_score": group["score"],
        "fact_status": "reported", "fact_status_label": "题材传闻",
        "listing_status": None, "listing_status_label": "",
        "group_evidence": "", "listing_evidence": "",
        "stock_clues": clues, "market": market_context,
        "observation": observation, "theme": theme,
    }


def _build_hot_themes(
    as_of: str, review: dict, watch_codes: Sequence[str], *, limit: int = HOT_THEME_LIMIT,
) -> tuple[List[dict], str]:
    groups = _hot_theme_groups(as_of)
    if not groups:
        note = (
            "个股快讯缓存未覆盖，题材热点为空。"
            if not COMPANY_NEWS_DIR.is_dir()
            else "当日个股快讯里没有带可核事件词的同题材聚合（纯盘面异动/涨停标题不展示）。"
        )
        return [], note
    cards = [_hot_theme_card(group, as_of, review, watch_codes) for group in groups[:max(0, limit)]]
    return cards, "同题材个股快讯聚合，只收带上市/融资/政策/量产等事件词的报道；纯盘面异动不展示，消息/传闻只作炒作线索，不构成受益确认。"


def _archive_path(as_of: str) -> Path:
    return EVENT_ARCHIVE_DIR / f"events_{as_of.replace('-', '')}.json"


def _read_archived_events(as_of: str) -> List[dict]:
    """读当天已生成过的事件卡；用于快讯缓存轮换后仍保留早间重大事件。"""
    path = _archive_path(as_of)
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), dict):
        return []
    return [value for value in payload["events"].values() if isinstance(value, dict)]


def _merge_archived_items(items: List[dict], as_of: str, limit: int) -> List[dict]:
    """快讯文件有容量上限，早间政策可能被晚间快讯挤出；用当天归档补回，避免漏卡。"""
    if limit <= 0:
        return items
    seen_ids = {item.get("id") for item in items}
    seen_titles = {normalize_title(item.get("title", "")) for item in items}
    merged = list(items)
    for archived in _read_archived_events(as_of):
        if archived.get("major_tier", 0) < 2 or not archived.get("direction"):
            continue
        if _is_low_value_event(f"{archived.get('title') or ''} {archived.get('fact') or ''}"):
            continue
        title = normalize_title(archived.get("title", ""))
        identifier = archived.get("id")
        if identifier in seen_ids or title in seen_titles:
            continue
        merged.append(copy.deepcopy(archived))
        seen_ids.add(identifier)
        seen_titles.add(title)
    merged.sort(key=lambda item: (
        -int(item.get("major_tier") or 0),
        -int(item.get("major_score") or 0),
        str(item.get("first_published_at") or ""),
    ))
    return merged[:limit]


def _archive_events(as_of: str, items: List[dict], *, persist: bool) -> None:
    """保留首次可见时间与当时的映射依据；历史回放不补写新记录。"""
    path = _archive_path(as_of)
    previous: Dict[str, dict] = {}
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict) and isinstance(payload.get("events"), dict):
                previous = {
                    key: value for key, value in payload["events"].items()
                    if isinstance(value, dict)
                }
        except (OSError, ValueError, TypeError):
            previous = {}
    now = datetime.now().isoformat(timespec="seconds")
    current: Dict[str, dict] = {}
    for item in items:
        old = previous.get(item["id"]) or {}
        first_seen = old.get("first_seen_at")
        mapping = old.get("mapping_basis")
        if persist:
            first_seen = first_seen or now
            if not mapping:
                mapping = {
                    "impact": item["impact"],
                    "direction": copy.deepcopy(item.get("direction")),
                    "checkpoints": copy.deepcopy(item["checkpoints"]),
                    "risk": item["risk"],
                    "stock_clues": copy.deepcopy(item["stock_clues"]),
                    "sources": copy.deepcopy(item["sources"]),
                }
        # 历史回放没有留档时不能凭空填一个“首次”；只展示真正持久化过的首见时间。
        if first_seen:
            item["first_seen_at"] = first_seen
        if mapping:
            item["mapping_basis"] = mapping
        current[item["id"]] = copy.deepcopy(item)
    if not persist:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {"as_of": as_of, "updated_at": now, "events": {**previous, **current}},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        tmp.replace(path)
    except OSError:
        # 留存失败不影响复盘展示；下次重建会再尝试。
        return


def build_market_events(as_of: str, *, review: dict, watch_codes: Sequence[str] = (),
                        limit: int = DEFAULT_EVENT_LIMIT, persist: bool = False) -> dict:
    """同日快讯归并后的 Top 事件；新闻缺失不等于当天没有重大事件。"""
    flash, flash_coverage = _read_source(daily_path(as_of), as_of, "实时快讯")
    market, market_coverage = _read_source(cache_path(as_of), as_of, "晚间市场快讯")
    # 同标题跨源去重，优先保留实时评估，并保留其原文时间而非采集时间。
    unique: Dict[str, dict] = {}
    for row in flash + market:
        key = normalize_title(row["title"])
        if key not in unique or (not _evaluation(unique[key]) and _evaluation(row)):
            unique[key] = row
    groups: Dict[str, List[dict]] = {}
    kinds = {}
    major: Dict[str, dict] = {}
    for row in unique.values():
        tags = classify(row["title"], row.get("summary"))
        evaluation = _evaluation(row)
        text = f"{row['title']} {row.get('summary') or ''}"
        if _is_low_value_event(text):
            continue
        strong_event = any(word in text for word in EVENT_WORDS)
        if tags["category"] == "noise":
            continue
        # important=false 只代表模型不建议推送，不是「不是大事」；政策/产业/资金面
        # 命中事件词仍进入候选，避免漏掉未推送但确实影响交易的消息。
        if evaluation.get("important") is False and not (
            tags["category"] in ("policy", "industry", "market") and strong_event
        ):
            continue
        if not evaluation.get("important") and not (
            tags["category"] in CATEGORY_LABELS and strong_event
        ):
            continue
        key, kind = _identity(row, tags["category"])
        groups.setdefault(key, []).append({**row, "category": tags["category"]})
        kinds[key] = kind
        strength = max(_strength(item) for item in groups[key])
        tier = _major_tier(groups[key], kind, strength)
        major[key] = {
            "tier": tier,
            "strength": strength,
            "score": _major_score(groups[key], tier, strength),
        }
    # 只保留达到门槛的重大事件；不拿弱事件填满卡片。
    major = {key: value for key, value in major.items() if value["tier"] >= 2}
    ranked = sorted(major, key=lambda key: (
        -major[key]["tier"],
        -major[key]["score"],
        -major[key]["strength"],
        min(CATEGORY_ORDER.get(row["category"], len(CATEGORY_ORDER)) for row in groups[key]),
        min(row["published_at"] for row in groups[key]), key,
    ))
    selected = ranked[:max(0, limit)]
    items = []
    for key in selected:
        rows = sorted(groups[key], key=lambda row: _timestamp(row["published_at"]))
        primary = rows[0]
        impact, checkpoints, risk, fact_status = _impact(kinds[key], rows)
        # 部委及以上正式文件/公告不应停留在「待核」；组织类事实由上面的
        # _organization_facts 单独判断，不覆盖。
        official_text = _group_text(rows)
        if (
            fact_status == "unverified"
            and _official_level(official_text) >= 2
            and primary["category"] in ("policy", "industry")
        ):
            fact_status = "confirmed" if any(
                word in official_text
                for word in ("印发", "发布", "出台", "通知", "意见", "规划", "批复", "批准", "公告", "实施", "开展", "决定")
            ) else "announced"
        org_facts = _organization_facts(rows) if kinds[key] == "organization" else {}
        direction = _direction(kinds[key], rows, primary["category"])
        clues = _clues(rows, watch_codes)
        market_context = _market_context(review, as_of, clues, rows)
        sessions = [_session(_timestamp(row["published_at"])) for row in rows]
        has_pre_market = "盘前发布" in sessions
        has_lunch_break = "午间休市" in sessions
        has_intraday = "交易时段" in sessions
        has_after_close = "盘后发布" in sessions
        # after_close 只表示「全部来源都在收盘后」；混合来源只看首条会把盘后发布
        # 误标成盘中催化，也无法区分盘前。
        after_close = has_after_close and not has_intraday and not has_pre_market and not has_lunch_break
        if after_close:
            observation = "盘后发布：不用于解释当天涨跌，等待下一交易日验证。"
        elif has_intraday and has_after_close:
            observation = (
                "交易时段已有报道，盘后又有发布；盘后发布不构成新的盘中催化，"
                "同日行情不证明事件因果，也不判断是否已充分定价。"
            )
        elif has_pre_market and (has_intraday or has_after_close):
            observation = (
                "盘前已有发布，交易时段/盘后再补充；盘前信息不用于解释当天已发生的涨跌，"
                "仍需开盘后验证。"
            )
        elif has_lunch_break and (has_intraday or has_after_close):
            observation = (
                "午间休市有发布，交易时段/盘后再补充；午休不属于连续交易时段，"
                "不能单独当作盘中催化。"
            )
        elif has_lunch_break:
            observation = "午间休市发布：不属于连续交易时段，不能当作盘中催化，等下午开盘验证。"
        elif has_pre_market:
            observation = (
                "盘前发布；已补当日盘面反应，但同日上涨不等于事件因果。"
                if market_context.get("status") == "observed"
                else "盘前发布：当日无同口径盘面数据，等待后续验证。"
            )
        else:
            observation = "观察后续确认；同日行情不证明事件因果，也不判断是否已充分定价。"
        items.append({
            "id": hashlib.sha256(f"{as_of}:{key}".encode()).hexdigest()[:16],
            "title": primary["title"], "category": CATEGORY_LABELS.get(primary["category"], "事件"),
            "first_published_at": primary["published_at"],
            "last_published_at": rows[-1]["published_at"],
            "after_close": after_close, "has_pre_market": has_pre_market,
            "has_lunch_break": has_lunch_break,
            "has_intraday": has_intraday, "has_after_close": has_after_close,
            "fact": str(primary.get("summary") or primary["title"]),
            "sources": [{"title": row["title"], "published_at": row["published_at"],
                         "source_label": str(row.get("source_label") or row.get("source") or "快讯"),
                         "after_close": _timestamp(row["published_at"]).time() >= MARKET_CLOSE,
                         "session": _session(_timestamp(row["published_at"])),
                         "url": _url(row.get("url"))} for row in rows],
            "impact": impact, "checkpoints": checkpoints, "risk": risk,
            "direction": direction, "event_type": kinds[key],
            "major_tier": major[key]["tier"], "major_score": major[key]["score"],
            "fact_status": fact_status,
            "fact_status_label": FACT_STATUS_LABELS.get(fact_status, "待核"),
            "listing_status": org_facts.get("listing"),
            "listing_status_label": LISTING_STATUS_LABELS.get(org_facts.get("listing", ""), ""),
            "group_evidence": org_facts.get("group_evidence", ""),
            "listing_evidence": org_facts.get("listing_evidence", ""),
            "stock_clues": clues, "market": market_context,
            "observation": observation,
        })
    items = _merge_archived_items(items, as_of, limit)
    _archive_events(as_of, items, persist=persist)
    hot_themes, hot_theme_note = _build_hot_themes(as_of, review, watch_codes)
    major_titles = {normalize_title(item.get("title", "")) for item in items}
    hot_themes = [item for item in hot_themes if normalize_title(item["title"]) not in major_titles]
    coverage = [flash_coverage, market_coverage]
    available = any(source["status"] in ("ok", "limited") for source in coverage)
    status = "ok" if all(source["status"] == "ok" for source in coverage) else "limited" if available else "pending"
    reason = "；".join(f"{source['label']}：{source['reason']}" for source in coverage if source.get("reason"))
    return {
        "as_of": as_of, "status": status, "reason": reason or None, "coverage": coverage,
        "total": max(len(ranked), len(items)) + len(hot_themes), "items": items,
        "hot_themes": hot_themes, "hot_theme_note": hot_theme_note,
        "limitations": ["仅覆盖本机已采集的当日新闻，不代表全市场无遗漏。",
                        "影响链为核验路径，模型个股是待核线索；不提供历史胜率、评分或买卖结论。"],
    }
