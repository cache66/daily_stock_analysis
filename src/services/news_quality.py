# -*- coding: utf-8 -*-
"""快讯有用性打标（读层过滤，不改采集器）。

用户口径（2026-11-23）：「谁回购、谁减持、领导会晤」这类公告和时政没有价值，
真正要看的是政策、行业供需、公司经营（订单/业绩/并购/停复牌）这类能解释盘面的东西。

所以采集器继续存全量原文（审计与回溯需要），读层按下面的规则打标并排序：

- ``noise``：回购/增持/减持/权益变动/解禁/质押/人事/分红派息/会晤会见等，默认不展示；
- ``policy``：国务院/部委/央行/证监会/财政部等政策口径；
- ``industry``：行业供需、涨价、产能、招标、订单总量等；
- ``company``：单个公司的经营事件（中标、订单、业绩、并购、停复牌、立案调查等）；
- ``market``：指数、资金面、汇率、外资等；
- ``other``：其余。

纯函数、无 IO，便于测试。
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

CATEGORY_ORDER = {"policy": 0, "industry": 1, "market": 2, "company": 3, "other": 4, "noise": 5}

# 先判噪音：命中即 noise（除非同时命中政策/行业强词）
_NOISE_PATTERNS: Tuple[str, ...] = (
    "回购", "增持", "减持", "权益变动", "触及1%", "触及5%", "举牌", "限售", "解禁",
    "质押", "解除质押", "人事", "辞职", "聘任", "任命", "换届", "选举", "董事长辞",
    "分红", "派息", "权益分派", "股东大会", "董事会决议", "监事会",
    "会晤", "会见", "会谈", "致辞", "演讲", "出席", "调研", "考察", "座谈", "访问",
    "澄清", "风险提示", "问询函", "关注函", "年度报告摘要", "独立董事",
)

# 部委/监管这类「机构主体」比噪音词优先级高：它们发的回购规则、减持新规才值得看
_INSTITUTION_PATTERNS: Tuple[str, ...] = (
    "国务院", "发改委", "工信部", "财政部", "央行", "人民银行", "证监会", "交易所",
    "统计局", "能源局", "商务部", "科技部", "住建部", "交通部", "农业农村部", "网信办",
)

# 泛政策词：只有在**标题里**出现才算（摘要里的政策词会误伤，例如会晤通稿）
_POLICY_PATTERNS: Tuple[str, ...] = (
    "政策", "规划", "指导意见", "通知", "征求意见稿", "降准", "降息", "LPR", "专项债",
    "补贴", "试点", "办法", "条例", "纲要", "常务会议", "国常会", "新规",
)

_INDUSTRY_PATTERNS: Tuple[str, ...] = (
    "行业", "产业链", "供需", "涨价", "提价", "降价", "产能", "扩产", "投产", "开工",
    "需求", "库存", "出口", "进口", "关税", "招标", "中标总额", "集采", "竞价",
    "产能利用率", "价格指数", "减产", "限产", "反内卷",
)

_MARKET_PATTERNS: Tuple[str, ...] = (
    "北向", "外资", "融资余额", "两融", "成交额", "沪深300", "创业板指", "上证指数",
    "深证成指", "中证500", "科创50", "汇率", "人民币", "国债", "加息押注", "降息预期",
    "CPI", "PPI", "PMI", "社融", "美股", "港股",
)

# 境外央行的动作算资金面/外部环境，不算国内政策
_FOREIGN_CENTRAL_PATTERNS: Tuple[str, ...] = (
    "美联储", "欧洲央行", "日本央行", "英国央行", "欧洲中央银行",
)

# 噪音标题里带这些词说明是「规则/制度」层消息，仍然值得看
_NOISE_OVERRIDE_PATTERNS: Tuple[str, ...] = (
    "新规", "规定", "规范", "办法", "通知", "征求意见", "政策", "规划", "备案", "印发",
    "发布", "批复", "出台", "修订", "监管",
)

_COMPANY_PATTERNS: Tuple[str, ...] = (
    "中标", "订单", "签订", "合同", "收购", "并购", "重组", "增资", "投资", "投产",
    "业绩", "预增", "预亏", "扭亏", "净利润", "营收", "停牌", "复牌", "立案",
    "停产", "复产", "量产", "产能爬坡", "合作", "授权", "获批", "专利", "突破",
)

_STOCK_CODE_RE = re.compile(r"\b(\d{6})\b")


def _hit(text: str, patterns: Iterable[str]) -> Optional[str]:
    for pattern in patterns:
        if pattern in text:
            return pattern
    return None


def classify(title: Any, summary: Any = "") -> Dict[str, Any]:
    """给一条快讯打类别标签；返回 ``category`` / ``why`` / ``stocks``。

    只看**标题**（摘要里的政策词、公司名会把标题已经说明白的性质带偏），
    判定顺序：部委机构 > 噪音 > 泛政策 > 行业 > 资金面 > 公司经营 > 其他。
    """
    head = str(title or "").strip()
    text = f"{head} {summary or ''}".strip()
    stocks = sorted(set(_STOCK_CODE_RE.findall(text)))

    # 逆回购/公开市场操作是央行资金面动作，必须在噪音判定之前排除
    # （否则「逆回购」会被当成公司回购丢掉）
    for token in ("逆回购", "正回购", "公开市场操作", "MLF", "中期借贷便利"):
        if token in head:
            return {"category": "market", "why": token, "stocks": stocks}

    noise = _hit(head, _NOISE_PATTERNS)
    if noise and not _hit(head, _NOISE_OVERRIDE_PATTERNS):
        return {"category": "noise", "why": noise, "stocks": stocks}

    foreign = _hit(head, _FOREIGN_CENTRAL_PATTERNS)
    if foreign:
        return {"category": "market", "why": foreign, "stocks": stocks}

    institution = _hit(head, _INSTITUTION_PATTERNS)
    if institution:
        return {"category": "policy", "why": institution, "stocks": stocks}

    policy = _hit(head, _POLICY_PATTERNS)
    if policy:
        return {"category": "policy", "why": policy, "stocks": stocks}

    industry = _hit(head, _INDUSTRY_PATTERNS)
    if industry:
        return {"category": "industry", "why": industry, "stocks": stocks}

    market = _hit(head, _MARKET_PATTERNS)
    if market:
        return {"category": "market", "why": market, "stocks": stocks}

    company = _hit(head, _COMPANY_PATTERNS)
    if company:
        return {"category": "company", "why": company, "stocks": stocks}
    return {"category": "other", "why": None, "stocks": stocks}


def rank(items: Iterable[Dict[str, Any]], *, drop_noise: bool = True) -> List[Dict[str, Any]]:
    """给快讯打标并按「政策 > 行业 > 资金面 > 公司 > 其他」排序（同类保持原始时间序）。"""
    scored: List[Tuple[int, int, Dict[str, Any]]] = []
    for index, item in enumerate(items):
        tags = classify(item.get("title"), item.get("summary"))
        category = tags["category"]
        if drop_noise and category == "noise":
            continue
        enriched = dict(item)
        enriched.update(tags)
        scored.append((CATEGORY_ORDER.get(category, 9), index, enriched))
    scored.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in scored]


def summarize(items: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    """各类别条数（含 noise），供界面说明「过滤掉了多少」。"""
    counts: Dict[str, int] = {}
    for item in items:
        category = (classify(item.get("title"), item.get("summary")) or {}).get("category") or "other"
        counts[category] = counts.get(category, 0) + 1
    return counts
