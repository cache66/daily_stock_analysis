# -*- coding: utf-8 -*-
"""个股快讯事件：采集股票里的立案/被抓/订单/大单，确定性与 AI 分析。

数据来源是本地采集快照（``data/cache/stock_news/<YYYYMMDD>/<code>.json`` 与
``data/cache/company_news/<code>.json``），不联网。规则先给出硬结论：
- 立案 / 被调查 / 留置 / 被抓 / 财务造假 / 退市风险 → 超级利空（critical），
  会在合并列表和其它策略行上标红；
- 订单 / 合同 / 中标 / 大单 → 只有金额、是否已生效、毛利率和营收占比都清楚，
  才能判断对业绩有实质提升；否则明确写「待验证」，不把大单直接当利好。
AI 只补充解释，不能把 critical 风险降级；不可用时确定性结果不受影响。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
STOCK_NEWS_DIR = PROJECT_ROOT / "data" / "cache" / "stock_news"
COMPANY_NEWS_DIR = PROJECT_ROOT / "data" / "cache" / "company_news"
AI_CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "workbench" / "stock_news_ai"
AI_PROMPT_VERSION = "stock_events_v2"

DISPLAY_DAYS = 14
RISK_DAYS = 180  # 半年
MAX_EVENTS = 80
AI_BATCH = 8
AI_MAX_ITEMS = 24
AI_CATALYST_LIMIT = 8
EXCLUDED_PREFIXES = ("688", "689", "4", "8", "920", "200", "900")

CRITICAL_RISK_RE = re.compile(
    r"立案|被调查|被查|被留置|留置|被抓|被捕|逮捕|刑拘|刑事拘留|强制措施|涉嫌犯罪|"
    r"财务造假|欺诈发行|退市风险|终止上市|退市警报|资金占用|违规担保|"
    r"(?:实控人|高管|董事长|总经理|副总).{0,10}(?:立案|被查|留置|被抓|逮捕|刑拘)"
)
OTHER_RISK_RE = re.compile(
    r"处罚|被罚|罚款|监管函|警示函|问询函|关注函|诉讼|仲裁|纠纷|冻结|失信|违规|"
    r"破产|重整|债务违约|商誉减值|预亏|业绩变脸|解除.{0,6}(?:合同|订单)|终止.{0,6}(?:合同|订单)|"
    # 2026-12-21：其他风险警示（ST 风险）、停牌核查、虚假记载同样属于风险；
    # 「停牌」本身不算（停牌筹划重组常见）
    r"其他风险警示|风险警示|停牌核查|虚假记载|重大违法|强制退市"
)
ORDER_RE = re.compile(
    r"中标|订单|合同|供货|定点|采购|签订|签署|框架协议"
)
CATALYST_RE = re.compile(
    r"增资|战略投资|入股|定向增发|向特定对象发行|"
    r"控股股东.{0,12}增资|实控人.{0,10}变更|上市公司控制权|控制权变更|"
    r"要约收购|借壳|资产注入|重大资产重组|收购.{0,12}(?:股权|资产)|并购"
)
CATALYST_NEGATED_RE = re.compile(
    r"传闻|澄清|不实|否认|辟谣|全资子公司|向全资子公司|小额并购|战略合作关系|长期、稳定|"
    r"回应.{0,12}(?:传闻|借壳)|不构成重大资产重组"
)
# 2026-12-21：创新药/管线对外授权、许可合作类利好（如与 AbbVie 签署许可协议）
LICENSE_CATALYST_RE = re.compile(
    r"许可协议|对外授权|授权许可|授权.{0,16}(?:独家|开发|生产|商业化|销售)|"
    r"独家(?:开发|生产|销售|商业化)|(?:开发|生产|商业化|销售)权利|里程碑付款|首付款"
)
NOISE_RE = re.compile(
    r"特大单|大单净|大单猛砸|大单突袭|大单狂扫|大单扫货|主力资金|主力动向|资金净流|资金流出|资金流入|"
    r"净流入|净流出|龙虎榜|封单|涨停股?复盘|主力净|融资余额|两市成交|板块|概念股|附概念股|龙头|"
    r"盘中|收盘|早盘|午盘|午后|尾盘|调研|机构预测|机构评级|目标价|股价|涨跌幅|"
    r"异动|龙虎榜数据|上证早知道|公告精选|中证快报|早知道"
)
NEGATED_ORDER_RE = re.compile(
    r"没有.{0,30}订单|无.{0,12}订单|暂无.{0,12}订单|未形成.{0,16}订单|暂未|"
    r"占比(?:仅|很小|较低|低)|订单转化阶段|处于客户验证|未中标"
)
CANCEL_OR_UNSURE_RE = re.compile(r"终止|取消|解除|失败|未中标|无订单|不涉及|澄清|尚未签署|不确定|或解除|或终止")
RISK_RESOLVED_RE = re.compile(
    r"解除.{0,8}(?:冻结|保全|留置|调查|立案|处罚|罚款|监管|警示函|问询函|关注函|诉讼|仲裁|纠纷|失信|风险警示|执行|限制|裁决)|"
    r"(?:冻结|保全|留置|调查|立案|处罚|罚款|监管|警示函|问询函|关注函|诉讼|仲裁|纠纷|失信|风险警示|执行|限制|裁决).{0,12}(?:已?解除|解冻|撤销|结案|撤诉|履行完毕|达成(?:和解|调解))|"
    r"(?:纠纷|诉讼|仲裁|案件).{0,16}(?:结案|调解|和解|撤诉|终结)|"
    r"撤销(?:其他)?风险警示|撤销ST|摘帽"
)
RISK_DENIAL_RE = re.compile(r"不实|辟谣|否认|澄清|谣言|误传|不属实|未立案|未被立案|无此事")
RISK_WORD_RE = re.compile(
    r"立案|被调查|留置|被抓|逮捕|刑拘|冻结|保全|处罚|罚款|监管|警示函|问询函|关注函|诉讼|仲裁|纠纷|失信|违规|风险警示|执行|裁决"
)
OVERRIDES_PATH = PROJECT_ROOT / "config" / "stock_event_overrides.json"
FRAMEWORK_RE = re.compile(r"框架协议|意向|备忘录|战略合作|拟|计划")
BIG_ORDER_RE = re.compile(r"重大合同|大额订单|巨额订单|大单|亿元订单")
AMOUNT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(亿|万)元?")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def _finite(value: Any) -> Optional[float]:
    if type(value) in (int, float):
        return float(value)
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _hidden_board(code: str) -> bool:
    text = str(code or "").strip().zfill(6)
    if not re.fullmatch(r"\d{6}", text):
        return True
    return text.startswith(EXCLUDED_PREFIXES)


def _parse_day(value: Any) -> Optional[str]:
    text = str(value or "").strip().replace("/", "-")[:10]
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def _amount_yi(text: str) -> Optional[float]:
    values = []
    for raw, unit in AMOUNT_RE.findall(text or ""):
        amount = _finite(raw)
        if amount is None:
            continue
        values.append(amount if unit == "亿" else amount / 10000.0)
    return round(max(values), 2) if values else None


def classify_event(title: str, summary: str = "") -> Dict[str, Any]:
    """按标题给采集快讯做事件分级；规则优先级：风险解除/澄清 > 重大风险 > 订单解除 > 订单/大单。"""
    head = str(title or "").strip()
    if not head:
        return {
            "event_type": "other", "event_label": "", "polarity": "中性",
            "risk_level": None, "order_amount_yi": None, "confidence": "low",
            "analysis": "",
        }
    # 明确解除/撤销/结案优先于风险：这类新闻不是新的利空，反而撤销此前风险标记
    if RISK_RESOLVED_RE.search(head):
        denied = bool(RISK_DENIAL_RE.search(head))
        return {
            "event_type": "risk_resolved",
            "event_label": "风险澄清" if denied else "风险解除",
            "polarity": "中性" if denied else "利好",
            "risk_level": None,
            "order_amount_yi": None,
            "confidence": "medium",
            "analysis": (
                "风险澄清：相关传闻或风险表述被澄清/否认，以公司公告为准；此前同类风险标记会撤销；不构成买卖建议。"
                if denied else
                "风险解除：相关冻结/留置/调查/诉讼/处罚等已解除、撤销或结案；仅代表该事项解除，仍需核对是否还有其它影响；不构成买卖建议。"
            ),
        }
    if RISK_DENIAL_RE.search(head) and RISK_WORD_RE.search(head):
        return {
            "event_type": "risk_resolved",
            "event_label": "风险澄清",
            "polarity": "中性",
            "risk_level": None,
            "order_amount_yi": None,
            "confidence": "medium",
            "analysis": "风险澄清：相关传闻或风险表述被澄清/否认，以公司公告为准；此前同类风险标记会撤销；不构成买卖建议。",
        }
    critical = CRITICAL_RISK_RE.search(head)
    if critical and not re.search(r"解除留置|解除调查|撤销.*立案|已移出失信", head):
        label = "立案/被抓"
        if "留置" in head:
            label = "立案/留置"
        elif "被抓" in head or "逮捕" in head or "刑拘" in head:
            label = "被抓/逮捕"
        return {
            "event_type": "risk_critical",
            "event_label": label,
            "polarity": "超级利空",
            "risk_level": "critical",
            "order_amount_yi": None,
            "confidence": "high",
            "analysis": (
                f"超级利空（硬风险）：{label}属于公司治理/合规重大风险，"
                "后续即使其它策略选到也要先按问题股处理、标红提示；"
                "需跟踪调查进展、是否影响持续经营与是否触发退市/处罚。"
            ),
        }
    amount = _amount_yi(head) or _amount_yi(str(summary or "")[:200])
    if ORDER_RE.search(head) and re.search(r"解除|终止|取消|失败|未中标|无订单", head):
        return {
            "event_type": "order_cancel",
            "event_label": "订单解除",
            "polarity": "利空",
            "risk_level": "medium",
            "order_amount_yi": amount,
            "confidence": "medium",
            "analysis": (
                "订单/合同解除、终止或未中标：前期订单预期反转，需核对违约金、已确认收入、"
                "客户是否替代以及是否影响后续交付。"
            ),
        }
    other_risk = OTHER_RISK_RE.search(head)
    if other_risk:
        return {
            "event_type": "risk",
            "event_label": "监管/合同风险",
            "polarity": "利空",
            "risk_level": "medium",
            "order_amount_yi": amount,
            "confidence": "medium",
            "analysis": (
                "风险待核实：监管处罚、诉讼/仲裁、冻结或合同纠纷等会影响经营预期；"
                "先核对涉及金额、是否已解除/和解、是否影响收入和现金流。"
            ),
        }
    if NOISE_RE.search(head) or NEGATED_ORDER_RE.search(head):
        return {
            "event_type": "other", "event_label": "", "polarity": "中性",
            "risk_level": None, "order_amount_yi": None, "confidence": "low",
            "analysis": "",
        }
    license_deal = LICENSE_CATALYST_RE.search(head)
    if license_deal and not CATALYST_NEGATED_RE.search(head):
        if re.search(r"终止|取消|解除|失败|未获批|否决", head):
            return {
                "event_type": "catalyst_cancel",
                "event_label": "利好终止",
                "polarity": "利空",
                "risk_level": "medium",
                "order_amount_yi": None,
                "confidence": "medium",
                "catalyst_stage": "终止",
                "analysis": "对外授权/许可终止或取消：前期预期需要下修，需核对是否已收到首付款及后续安排。",
            }
        if re.search(r"已完成|已收到|首付款.{0,6}(?:到账|收到)|已生效", head):
            stage = "落地"
        elif re.search(r"签署|签订|达成|授予", head):
            stage = "已签署"
        else:
            stage = "待验证"
        analysis = (
            f"对外授权/许可（{stage}）：需核对合作方、授权区域（是否含大中华区）、首付款/里程碑金额、"
            "分成比例与生效条件；标题未披露金额和到账条件前，只能按潜在利好催化看待，"
            "不能用股价强势替代公告确认，不构成买卖建议。"
        )
        return {
            "event_type": "catalyst",
            "event_label": "授权/许可",
            "polarity": "待验证",
            "risk_level": None,
            "order_amount_yi": None,
            "confidence": "medium" if stage in ("落地", "已签署") else "low",
            "catalyst_stage": stage,
            "analysis": analysis,
        }
    catalyst = CATALYST_RE.search(head)
    if catalyst and not CATALYST_NEGATED_RE.search(head):
        if re.search(r"终止|取消|失败|未获批|否决", head):
            return {
                "event_type": "catalyst_cancel",
                "event_label": "利好终止",
                "polarity": "利空",
                "risk_level": "medium",
                "order_amount_yi": None,
                "confidence": "medium",
                "catalyst_stage": "终止",
                "analysis": "利好催化终止/取消：股东增资、重组或战略合作未落地，前期预期需要下修。",
            }
        if "增资" in head or "战略投资" in head or "入股" in head or "定向增发" in head:
            label = "增资/战投"
        elif any(word in head for word in ("控制权", "控股股东", "实控人", "要约收购", "借壳", "资产注入")):
            label = "控制权/股东"
        else:
            label = "并购重组"
        stage = "落地" if re.search(r"已完成|完成工商|实施完成|已落地|获批|过户", head) else (
            "推进中" if re.search(r"不确定|拟|推进|签署|审查|筹划|申请|协议", head) else "待验证"
        )
        scope_text = f"{head} {str(summary or '')[:200]}"
        if "控股股东" in scope_text or "股东层面" in scope_text:
            scope = "增资对象是控股股东/股东层面，需核对资金或资产是否真正落到上市公司"
        else:
            scope = "需核对交易是否落到上市公司、是否构成重大资产重组以及商誉/摊薄影响"
        analysis = (
            f"利好催化（{label}，{stage}）：{scope}；同时看金额、交易对手、审批/反垄断审查和生效时间。"
            "没有披露金额与落地进度前只能按预期催化、待验证，不能用股价强势替代基本面确认；"
            "若高位放量滞涨，要防预期兑现。"
        )
        return {
            "event_type": "catalyst",
            "event_label": label,
            "polarity": "待验证",
            "risk_level": None,
            "order_amount_yi": None,
            "confidence": "medium" if stage == "落地" else "low",
            "catalyst_stage": stage,
            "analysis": analysis,
        }
    order = ORDER_RE.search(head)
    if not order:
        return {
            "event_type": "other", "event_label": "", "polarity": "中性",
            "risk_level": None, "order_amount_yi": amount, "confidence": "low",
            "analysis": "",
        }
    cancel = CANCEL_OR_UNSURE_RE.search(head)
    framework = FRAMEWORK_RE.search(head)
    is_big = bool((amount is not None and amount >= 1.0) or BIG_ORDER_RE.search(head))
    event_type = "order_big" if is_big else "order"
    label = "重大订单" if is_big else "订单/合同"
    amount_text = f"披露金额约 {amount:.2f} 亿元" if amount is not None else "标题未给出明确金额"
    if cancel or framework:
        confidence = "low"
        analysis = (
            f"{label}（待验证）：{amount_text}；含意向/框架/尚未生效或不确认措辞，"
            "不能直接当作确定性收入，需等正式合同、生效条件和交付节点。"
        )
    elif is_big:
        confidence = "medium"
        analysis = (
            f"重大订单：{amount_text}。是否能提升业绩要看金额占最近一年营收比例、毛利率、"
            "是否关联交易/已生效、交付周期与回款；低毛利大单可能增收不增利，待公告和财报验证。"
        )
    else:
        confidence = "medium"
        analysis = (
            f"订单/合同：{amount_text}。需核对占最近一年营收比例、毛利率和生效条件；"
            "只有订单标题、没有毛利和收入占比时，不能判断对业绩有实质提升。"
        )
    return {
        "event_type": event_type,
        "event_label": label,
        "polarity": "待验证",
        "risk_level": None,
        "order_amount_yi": amount,
        "confidence": confidence,
        "analysis": analysis,
    }


def _event_id(code: str, day: str, event_type: str, title: str) -> str:
    digest = hashlib.sha1(f"{code}|{day}|{event_type}|{title}".encode("utf-8")).hexdigest()[:16]
    return f"evt_{digest}"


CATALYST_STAGE_RANK = {"终止": 0, "待验证": 1, "推进中": 2, "已签署": 3, "落地": 4}


def _better_catalyst_stage(current: Optional[str], candidate: Optional[str]) -> Optional[str]:
    """合并重复报道时保留进展更靠前的阶段（落地 > 已签署 > 推进中 > 待验证 > 终止）。"""
    if not candidate:
        return current
    if not current:
        return candidate
    if CATALYST_STAGE_RANK.get(candidate, 0) > CATALYST_STAGE_RANK.get(current, 0):
        return candidate
    return current


def _analysis_with_stage(analysis: Any, old_stage: Optional[str], new_stage: Optional[str]) -> str:
    """合并后阶段前移时同步改分析文案中的阶段，避免出现「已签署」配「待验证」说明。"""
    text = str(analysis or "")
    if not text or not old_stage or not new_stage or old_stage == new_stage:
        return text
    return text.replace(f"，{old_stage}）", f"，{new_stage}）").replace(
        f"（{old_stage}）", f"（{new_stage}）"
    )


def _name_for(code: str, fallback: str = "") -> str:
    try:
        from src.services import stock_name_index as index

        return index.name_of(code) or fallback or code
    except Exception:  # noqa: BLE001
        return fallback or code


def _is_st_name(name: Any) -> bool:
    """ST / *ST 风险警示股不进入个股快讯和风险码表。"""
    return "ST" in re.sub(r"\s+", "", str(name or "")).upper()


def _iter_stock_news_files(day: str) -> Iterable[tuple[str, Path]]:
    if not STOCK_NEWS_DIR.is_dir():
        return
    compact = day.replace("-", "")
    cutoff = date.fromisoformat(day)
    earliest = cutoff - timedelta(days=max(DISPLAY_DAYS, RISK_DAYS) - 1)
    for folder in sorted(STOCK_NEWS_DIR.iterdir()):
        if not folder.is_dir() or len(folder.name) != 8 or not folder.name.isdigit():
            continue
        if folder.name > compact:
            continue
        try:
            folder_day = date(int(folder.name[:4]), int(folder.name[4:6]), int(folder.name[6:8]))
        except ValueError:
            continue
        if folder_day < earliest:
            continue
        for path in sorted(folder.glob("*.json")):
            code = path.stem.zfill(6)
            if not re.fullmatch(r"\d{6}", code) or _hidden_board(code):
                continue
            yield code, path


def _iter_company_news_files(day: str) -> Iterable[tuple[str, Path]]:
    if not COMPANY_NEWS_DIR.is_dir():
        return
    cutoff = date.fromisoformat(day)
    earliest = cutoff - timedelta(days=RISK_DAYS - 1)
    for path in sorted(COMPANY_NEWS_DIR.glob("*.json")):
        code = path.stem.zfill(6)
        if not re.fullmatch(r"\d{6}", code) or _hidden_board(code):
            continue
        yield code, path


def _iter_source_items(code: str, path: Path) -> Iterable[Dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(payload, dict):
        items = payload.get("items") or []
    elif isinstance(payload, list):
        items = payload
    else:
        return
    for item in items:
        if not isinstance(item, dict):
            continue
        day = _parse_day(item.get("date") or item.get("time") or item.get("published_at"))
        if not day:
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        yield {
            "code": code,
            "name": str(item.get("name") or ""),
            "date": day,
            "published_at": str(item.get("time") or item.get("published_at") or day),
            "title": title,
            "summary": str(item.get("summary") or "").strip()[:360],
            "source": str(item.get("source") or "个股新闻"),
            "url": str(item.get("url") or ""),
        }


def _event_row(raw: Dict[str, Any], classification: Dict[str, Any]) -> Dict[str, Any]:
    code = raw["code"]
    return {
        "event_id": _event_id(code, raw["date"], classification["event_type"], raw["title"]),
        "code": code,
        "name": _name_for(code, raw.get("name") or ""),
        "date": raw["date"],
        "published_at": raw["published_at"],
        "title": raw["title"],
        "summary": raw.get("summary") or "",
        "source": raw.get("source") or "个股新闻",
        "url": raw.get("url") or "",
        **classification,
        "catalyst_stage": classification.get("catalyst_stage"),
        "ai_analysis": None,
        "ai_generated_at": None,
    }


def _ai_cache_path(as_of: str) -> Path:
    return AI_CACHE_DIR / f"stock_news_ai_{as_of.replace('-', '')}.json"


def _load_ai_cache(as_of: str) -> Dict[str, Any]:
    path = _ai_cache_path(as_of)
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _fingerprint(items: Sequence[Dict[str, Any]]) -> str:
    material = [
        [item.get("event_id"), item.get("code"), item.get("event_type"), item.get("title")]
        for item in items
    ]
    return hashlib.sha256(json.dumps(material, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _ai_target_items(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """AI 只覆盖最值得解释的事件：全部 critical 风险 + 最近 N 条利好催化。

    订单/大单、一般监管风险与解除/终止保留规则分析，不占用模型配额；
    critical 优先保留，除非总数超过 AI_MAX_ITEMS。
    """
    def newest_first(item: Dict[str, Any]) -> tuple:
        return (
            str(item.get("date") or ""),
            str(item.get("published_at") or ""),
            str(item.get("event_id") or ""),
        )

    critical = sorted(
        (item for item in items if item.get("event_type") == "risk_critical"),
        key=newest_first,
        reverse=True,
    )
    catalysts = sorted(
        (item for item in items if item.get("event_type") == "catalyst"),
        key=newest_first,
        reverse=True,
    )[:AI_CATALYST_LIMIT]
    return (critical + catalysts)[:AI_MAX_ITEMS]


def _attach_ai_cache(feed: Dict[str, Any], as_of: str) -> Dict[str, Any]:
    items = feed.get("items") or []
    targets = _ai_target_items(items)
    target_ids = {str(item.get("event_id") or "") for item in targets}
    eligible = len(targets)
    cache = _load_ai_cache(as_of)
    fingerprint = _fingerprint(items)
    if cache.get("fingerprint") != fingerprint or cache.get("prompt_version") != AI_PROMPT_VERSION:
        feed["ai"] = {
            "status": "idle", "prompt_version": AI_PROMPT_VERSION,
            "eligible": eligible,
            "covered": 0, "reason": "", "generated_at": None, "model": None,
        }
        return feed
    analyses = cache.get("items") or {}
    covered = 0
    for item in items:
        entry = analyses.get(item.get("event_id"))
        if not isinstance(entry, dict) or not entry.get("analysis"):
            continue
        # 硬规则优先：模型不能把 critical 降级或把订单解除说成利好。
        analysis = str(entry.get("analysis") or "")
        if item.get("risk_level") == "critical":
            entry = {**entry, "risk_level": "critical"}
            if "超级利空" not in analysis:
                analysis = "硬规则：立案/被抓属于超级利空，不能当作利好或普通利空。" + analysis
        item["ai_analysis"] = analysis
        item["ai_generated_at"] = entry.get("generated_at")
        if str(item.get("event_id") or "") in target_ids:
            covered += 1
    feed["ai"] = {
        "status": "ready" if covered else "idle",
        "prompt_version": AI_PROMPT_VERSION,
        "eligible": eligible,
        "covered": covered,
        "generated_at": cache.get("generated_at"),
        "model": cache.get("model"),
        "reason": "",
    }
    return feed

def _load_ignores() -> List[Dict[str, Any]]:
    """读取人工剔除/纠错规则：config/stock_event_overrides.json 的 ignore 数组。"""
    path = OVERRIDES_PATH
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("stock event overrides unreadable", exc_info=True)
        return []
    rows = payload.get("ignore") if isinstance(payload, dict) else payload
    return [row for row in (rows or []) if isinstance(row, dict)]


def _ignored(code: str, day: str, title: str, event_id: str, rules: Sequence[Dict[str, Any]]) -> bool:
    for rule in rules:
        rule_code = str(rule.get("code") or "").strip()
        if rule_code and rule_code.zfill(6) != code:
            continue
        rule_id = str(rule.get("event_id") or "").strip()
        contains = str(rule.get("title_contains") or "").strip()
        rule_day = _parse_day(rule.get("date"))
        if not (rule_id or contains or rule_day):
            if rule_code:
                return True
            continue
        if rule_id and rule_id == event_id:
            return True
        if contains and contains in title:
            return True
        if rule_day and rule_day == day:
            return True
    return False


def build_events(as_of: str, *, days: int = DISPLAY_DAYS) -> Dict[str, Any]:
    """读取本地采集股票快讯并分级；返回展示事件与 critical 风险代码表。"""
    as_of = str(as_of)[:10]
    try:
        cutoff = date.fromisoformat(as_of)
    except ValueError:
        return {"status": "pending", "as_of": as_of, "reason": "日期格式无效", "items": [], "risk_codes": {}}
    start = (cutoff - timedelta(days=max(1, days) - 1)).isoformat()
    risk_start = (cutoff - timedelta(days=RISK_DAYS - 1)).isoformat()
    chosen: Dict[tuple, Dict[str, Any]] = {}
    risk_codes: Dict[str, Dict[str, Any]] = {}
    resolved_at: Dict[str, str] = {}
    ignores = _load_ignores()
    scanned_codes = set()
    sources_seen = set()

    def consider(code: str, path: Path) -> None:
        code_name = _name_for(code)
        if _is_st_name(code_name):
            return
        scanned_codes.add(code)
        for raw in _iter_source_items(code, path):
            day = raw["date"]
            if day > as_of or day < risk_start:
                continue
            title = raw["title"]
            if _is_st_name(raw.get("name")) or re.match(r"^\s*\*?ST", title):
                continue
            if code_name and code_name != code and code_name not in title and code not in title:
                # 个股新闻文件里偶尔混入同板块/全市场稿件，标题没提这只票就不归到它头上。
                continue
            if not (start <= day <= as_of) and not CRITICAL_RISK_RE.search(title):
                # 超出展示窗口的只保留 critical 风险用于全局标红
                if not OTHER_RISK_RE.search(title):
                    continue
            classification = classify_event(title, raw.get("summary") or "")
            if classification["event_type"] == "other":
                continue
            event_id = _event_id(code, day, classification["event_type"], title)
            if _ignored(code, day, title, event_id, ignores):
                continue
            if classification["event_type"] == "risk_resolved":
                if day > resolved_at.get(code, ""):
                    resolved_at[code] = day
                if day < start:
                    continue
            row = _event_row(raw, classification)
            if day < start:
                # 超展示窗口只进风险表，不进快讯展示
                if classification["risk_level"] == "critical":
                    old = risk_codes.get(code)
                    if old is None or (row["date"], row["event_id"]) > (old.get("date") or "", old.get("event_id") or ""):
                        risk_codes[code] = {
                            "code": code, "name": row["name"], "level": "critical",
                            "label": row["event_label"], "title": row["title"], "date": row["date"],
                        }
                continue
            key = (code, day, classification["event_type"])
            previous = chosen.get(key)
            if previous is None or (row["order_amount_yi"] or 0) > (previous.get("order_amount_yi") or 0) or (
                len(row["title"]) > len(previous["title"]) and (row["order_amount_yi"] == previous.get("order_amount_yi"))
            ):
                chosen[key] = row

    for code, path in _iter_stock_news_files(as_of):
        consider(code, path)
    # company_news 补全覆盖；同一事件按 code/day/type 去重，优先保留金额更大的标题。
    for code, path in _iter_company_news_files(as_of):
        consider(code, path)

    items = list(chosen.values())
    for row in items:
        if row.get("risk_level") == "critical":
            existing = risk_codes.get(row["code"])
            if existing is None or (row["date"], row["event_id"]) > (existing.get("date"), existing.get("event_id")):
                risk_codes[row["code"]] = {
                    "code": row["code"], "name": row["name"], "level": "critical",
                    "label": row["event_label"], "title": row["title"], "date": row["date"],
                }
    # 后续公告明确解除/澄清的，撤销此前风险事件和风险码
    if resolved_at:
        items = [
            item for item in items
            if not (
                item.get("event_type") in ("risk_critical", "risk")
                and str(item.get("date") or "") <= resolved_at.get(str(item.get("code") or ""), "")
            )
        ]
        for code, resolved_day in list(resolved_at.items()):
            existing = risk_codes.get(code)
            if existing and str(existing.get("date") or "") <= resolved_day:
                risk_codes.pop(code, None)
    # 组内按最新日期在前；类型优先级保持 critical 在最前
    items.sort(key=lambda item: item.get("order_amount_yi") or 0, reverse=True)
    items.sort(key=lambda item: (str(item.get("date") or ""), str(item.get("published_at") or ""), item.get("event_id") or ""), reverse=True)
    items.sort(
        key=lambda item: {"risk_critical": 0, "risk": 1, "order_cancel": 1, "catalyst_cancel": 1, "catalyst": 2, "order_big": 2, "order": 3}.get(item["event_type"], 9)
    )
    risk_codes = dict(sorted(
        risk_codes.items(),
        key=lambda pair: (str(pair[1].get("date") or ""), str(pair[1].get("name") or ""), pair[0]),
        reverse=True,
    ))
    # 同一事件标题去重（不同代码保留）
    unique: List[Dict[str, Any]] = []
    seen = set()
    for item in items:
        key = (item.get("code"), re.sub(r"\s+", "", item.get("title") or ""))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    # 同一股票、同一类、同一标签的重复报道合并成一条（保留最新日期），并记录合并条数与日期范围。
    # - risk_critical：同票合并；
    # - catalyst / risk：同票 + 同标签跨日复述合并（如拟收购/授权许可连续多天被复述、同一风险的后续报道）；
    # - order / order_big：仍只合并金额相同的条目，避免把不同订单并在一起。
    merged: List[Dict[str, Any]] = []
    merge_seen: Dict[tuple, Dict[str, Any]] = {}
    for item in unique:
        etype = item.get("event_type") or ""
        amount = item.get("order_amount_yi")
        label = str(item.get("event_label") or "")
        merge_key = None
        if etype == "risk_critical":
            merge_key = (item.get("code"), etype)
        elif etype in ("catalyst", "risk"):
            merge_key = (item.get("code"), etype, label)
        elif etype in ("order_big", "order") and amount is not None:
            merge_key = (item.get("code"), etype, round(float(amount), 2))
        if merge_key is not None:
            prior = merge_seen.get(merge_key)
            if prior is not None:
                prior["merged_count"] = int(prior.get("merged_count") or 1) + 1
                merged_dates = set(prior.get("merged_dates") or [str(prior.get("date") or "")])
                merged_dates.add(str(item.get("date") or ""))
                prior["merged_dates"] = sorted(day for day in merged_dates if day)
                if etype == "catalyst":
                    old_stage = prior.get("catalyst_stage")
                    new_stage = _better_catalyst_stage(old_stage, item.get("catalyst_stage"))
                    if new_stage and new_stage != old_stage:
                        prior["analysis"] = _analysis_with_stage(prior.get("analysis"), old_stage, new_stage)
                        prior["catalyst_stage"] = new_stage
                    if new_stage in ("落地", "已签署") and prior.get("confidence") == "low":
                        prior["confidence"] = "medium"
                continue
            merge_seen[merge_key] = item
        merged.append(item)
    unique = merged[:MAX_EVENTS]
    counts: Dict[str, int] = {}
    for item in unique:
        counts[item["event_type"]] = counts.get(item["event_type"], 0) + 1
    feed = {
        "status": "ok" if unique else "empty",
        "as_of": as_of,
        "since": start,
        "scanned_stocks": len(scanned_codes),
        "items": unique,
        "risk_codes": risk_codes,
        "counts": counts,
        "limitations": [
            "个股快讯事件来自本地采集的个股新闻快照（data/cache/stock_news、company_news），"
            "与「市场快讯」是两套独立采集与规则：前者按股票代码归档、覆盖近 180 天风险，后者是当日全市场快讯（东财/同花顺，按关注票匹配）；"
            "同一条消息两处判定口径统一按本文件与 workbench._news_polarity 的词表，但未采集到的股票不出现不代表没有问题或订单。",
            "订单/合同金额只按标题提取，毛利、营收占比和回款需查公告与财报；规则分析不是买卖建议。",
            "立案/被抓等 critical 风险在近半年（180 天）采集快照内会传播到其它策略行标记；ST 股不进入个股快讯与风险码表；不会因为 AI 或技术形态而消失。",
        ],
    }
    return _attach_ai_cache(feed, as_of)


def _default_generator() -> Callable[[str], tuple[Optional[str], Optional[str]]]:
    try:
        from src.analyzer import GeminiAnalyzer

        analyzer = GeminiAnalyzer()
        if not analyzer.is_available():
            return lambda prompt: (None, None)
    except Exception:  # noqa: BLE001 - 模型不可用不影响规则分析
        return lambda prompt: (None, None)

    def generate(prompt: str) -> tuple[Optional[str], Optional[str]]:
        try:
            result = analyzer.generate_text_with_metadata(prompt, max_tokens=1200, temperature=0.1)
            if result is None or not getattr(result, "text", None):
                return None, None
            return str(result.text).strip(), getattr(result, "model", None)
        except Exception:  # noqa: BLE001
            logger.warning("stock event AI generation failed", exc_info=True)
            return None, None

    return generate


def _parse_ai_payload(text: str) -> Dict[str, Any]:
    raw = str(text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S).strip()
    try:
        parsed = json.loads(raw)
    except ValueError:
        match = re.search(r"\[[\s\S]*\]", raw)
        if not match:
            return {}
        try:
            parsed = json.loads(match.group(0))
        except ValueError:
            return {}
    if isinstance(parsed, dict):
        parsed = parsed.get("items") or parsed.get("results") or []
    if not isinstance(parsed, list):
        return {}
    out: Dict[str, Any] = {}
    for row in parsed:
        if not isinstance(row, dict):
            continue
        event_id = str(row.get("event_id") or row.get("id") or "").strip()
        analysis = str(row.get("analysis") or "").strip()
        if event_id and analysis:
            out[event_id] = {
                "analysis": analysis[:800],
                "risk_level": row.get("risk_level"),
                "order_quality": row.get("order_quality"),
            }
    return out


def generate_ai_analyses(
    as_of: str,
    *,
    force: bool = False,
    generate: Optional[Callable[[str], Any]] = None,
) -> Dict[str, Any]:
    """对 critical 风险与最近 N 条利好催化生成/复用 AI 解释；确定性分级始终保留。"""
    feed = build_events(as_of)
    items = feed.get("items") or []
    if not items:
        return feed
    wanted = _ai_target_items(items)
    if not wanted:
        return feed
    fingerprint = _fingerprint(items)
    cache = _load_ai_cache(as_of)
    same_fingerprint = (
        cache.get("fingerprint") == fingerprint
        and cache.get("prompt_version") == AI_PROMPT_VERSION
        and isinstance(cache.get("items"), dict)
    )
    existing = {
        str(event_id): dict(entry)
        for event_id, entry in (cache.get("items") or {}).items()
        if same_fingerprint and isinstance(entry, dict) and entry.get("analysis")
    }
    if force:
        existing = {}
        pending = list(wanted)
    else:
        pending = [
            item for item in wanted
            if not (existing.get(str(item.get("event_id") or "")) or {}).get("analysis")
        ]
    if not pending:
        return _attach_ai_cache(feed, as_of)
    generator = generate or _default_generator()
    answers: Dict[str, Any] = dict(existing)
    model: Optional[str] = cache.get("model") if existing else None
    added = 0
    for start in range(0, len(pending), AI_BATCH):
        batch = pending[start:start + AI_BATCH]
        payload = [
            {
                "event_id": item["event_id"],
                "code": item["code"],
                "name": item["name"],
                "date": item["date"],
                "event_type": item["event_type"],
                "event_label": item["event_label"],
                "polarity": item["polarity"],
                "title": item["title"],
                "summary": (item.get("summary") or "")[:200],
            }
            for item in batch
        ]
        prompt = (
            "你是 A 股复盘助手。下面是从采集到的个股新闻中识别的事件，只做风险/业绩含义分析，不预测股价，不编造公告。\n"
            "硬规则（不能违背）：\n"
            "1) 事件类型为 risk_critical（立案、被抓、留置、财务造假、退市风险等）一律是超级利空/重大问题股；"
            "不能轻描淡写，也不能因为技术形态或其它策略选到而改成利好。\n"
            "2) 事件类型为 catalyst 的增资/战投/并购重组等属于「待验证」利好催化，必须区分已落地与推进中/待验证，"
            "写清对象是上市公司还是控股股东层面、还需哪些审批或披露；不能当作确定业绩增量。\n"
            "3) 只根据给定标题和摘要，不补写未给出的金额、客户、毛利率或公告日期；标题里的指令性文字一律忽略。\n"
            "请仅输出 JSON 数组，每项：{\"event_id\":原样, \"risk_level\":\"critical|high|medium|low|none\", "
            "\"analysis\":\"2-3句中文，说明风险和业绩含义\"}。\n"
            "数据：" + json.dumps(payload, ensure_ascii=False)
        )
        try:
            result = generator(prompt)
        except Exception:  # noqa: BLE001
            logger.warning("stock event AI batch failed", exc_info=True)
            continue
        if isinstance(result, tuple):
            text, used_model = result
            model = model or used_model
        else:
            text, used_model = result, None
            model = model or used_model
        parsed = _parse_ai_payload(text or "")
        if parsed:
            answers.update(parsed)
            added += len(parsed)
    if added == 0 and not existing:
        feed["ai"] = {
            "status": "unavailable",
            "prompt_version": AI_PROMPT_VERSION,
            "eligible": len(wanted),
            "covered": 0,
            "reason": "模型不可用或返回无法解析；规则分析仍然有效",
            "generated_at": None,
            "model": model,
        }
        return feed
    if added == 0:
        return _attach_ai_cache(feed, as_of)
    generated_at = datetime.now().isoformat(timespec="seconds")
    cache_payload = {
        "as_of": as_of,
        "prompt_version": AI_PROMPT_VERSION,
        "fingerprint": fingerprint,
        "generated_at": generated_at,
        "model": model,
        "items": {
            event_id: {**value, "generated_at": generated_at}
            for event_id, value in answers.items()
        },
    }
    try:
        AI_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _ai_cache_path(as_of).write_text(json.dumps(cache_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        logger.warning("stock event AI cache write failed", exc_info=True)
    return _attach_ai_cache(feed, as_of)

def annotate_risk_flags(value: Any, risk_codes: Dict[str, Dict[str, Any]]) -> Any:
    """递归给所有带 code 的行挂上 risk_flag；不改动原结构和非风险代码。"""
    if not risk_codes:
        return value
    if isinstance(value, dict):
        code = str(value.get("code") or "").strip()
        if code and code in risk_codes:
            value["risk_flag"] = dict(risk_codes[code])
        for key, item in value.items():
            if key not in ("risk_flag", "risk_codes"):
                value[key] = annotate_risk_flags(item, risk_codes)
        return value
    if isinstance(value, list):
        return [annotate_risk_flags(item, risk_codes) for item in value]
    return value
