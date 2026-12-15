"""复盘材料的采集、按日归档与关联。页面读档与夜间补采共用同一条证据准入路径。"""
from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from data_provider import catalyst_disclosures as disclosures
from src.services import stock_discovery_service as discovery
from src.services.event_identity import text_digest, text_similarity
from src.services.market_event_service import _is_low_value_event, _timestamp, _url
from src.services.news_quality import classify
from src.services.stock_name_index import name_map

HISTORY_DAYS = 45
EXTRA_SEARCH_LIMIT = 8
EXTRA_BUDGET_SECONDS = 120
TITLE_LIMIT = 180
SIMILARITY = 0.86
RISK = re.compile(
    '澄清|风险提示|异常波动|涨幅偏离|否认|未披露|不属实|未涉及|不涉及|尚未|不存在|未签|未中标|终止|取消|立案|'
    '预亏|亏损|亏了|下滑|下降|利润回落|减持|问询函|金额极小|占比(?:很小|较小|极低)|非公司|未取得|未开展|'
    '公司无|无.{0,18}(?:订单|合同|业务|合作)|无相关|暂无|没有|无订单|未获得|无合作|未达成|不构成|并非|未形成|无实质|不确定性'
)
TAPE = re.compile(
    '龙虎榜|资金流向|主力资金|融资余额|融资净|净流[出入]|换手率|成交额|涨停统计|涨停股?复盘|涨幅榜|大宗交易|'
    '均线|突破.{0,4}年线|盘中播报|收盘涨停|封单|个股一览|股价突破|评级|目标价|ETF|涨超|跌超|异动情报|'
    '全线爆发|集体爆发|盘中|收盘|早盘|午盘|尾盘'
)
RECAP = re.compile(
    '涨停|连板|涨幅|异动|拉升|领涨|大涨|复盘|股价|封板|涨停潮|全线爆发|集体爆发|附股|天\\d+板|创.{0,4}新高'
)
RUMOR = re.compile('网传|传闻|据传|传言|或将|有望|市场猜测|(?<!模)拟|计划')
ACTION = re.compile('中标|订单|签订|合同|并购|重组|业绩|扭亏|预增|获批|量产|投产|合作|上调|提价|涨价|收购|扩产|批准|供不应求|补贴|印发|发布|批复|突破|定点|交付|投运|供货|出口管制')


def save(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        json.dump(payload, out, ensure_ascii=False, allow_nan=False)
    temp.replace(path)


def _stamp(day: str) -> str:
    return day.replace('-', '')


def _source_path(day: str) -> Path:
    return discovery.CACHE_ROOT / 'stock_catalysts' / f'sources_{_stamp(day)}.json'


def _days(day: str):
    anchor = date.fromisoformat(day)
    for offset in range(HISTORY_DAYS):
        yield (anchor - timedelta(days=offset)).isoformat()


def _refresh(day: str, stocks: dict, errors: list[str]) -> None:
    """全池只补新闻，优先补涨停与跟进；第二关键词、巨潮及互动易共享有限缺口预算。"""
    def priority(code: str) -> int:
        tags = stocks[code]['tags']
        if 'follow' in tags:
            return 0
        if 'limit_up' in tags:
            return 1
        return 2 if 'strong' in tags or 'wave_up' in tags or 'slow_climb' in tags else 3

    ordered = sorted(stocks, key=priority)
    errors.extend(discovery.refresh_stock_news(ordered, day))
    path = _source_path(day)
    existing = discovery._read(path)
    sources = existing.get('sources', {}) if existing.get('as_of') == day else {}
    start = (date.fromisoformat(day) - timedelta(days=discovery.LOOKBACK_DAYS - 1)).isoformat()

    def collect(kind: str, code: str = '') -> None:
        key = f'{kind}:{code}' if code else kind
        if key in sources:
            return
        try:
            if kind == 'search':
                name = stocks[code]['name']
                keyword = '涨停原因' if 'limit_up' in stocks[code]['tags'] else '公告'
                items = discovery._stock_news_items(discovery._fetch_stock_news_frame(f'{name} {keyword}'))
            else:
                items = disclosures.fetch(kind, start=start, day=day, code=code)
        except Exception as exc:  # 每个接口独立降级；不记录可能带凭证的上游响应
            errors.append(f'{disclosures.LABELS.get(kind, "补充检索")} {code}：{type(exc).__name__}')
            return
        sources[key] = {'fetched_at': datetime.now().isoformat(timespec='seconds'), 'items': items}

    for kind in ('notice', 'contract'):
        collect(kind)
    deadline = time.monotonic() + EXTRA_BUDGET_SECONDS
    gaps = []
    for code in ordered:
        stock = stocks[code]
        # 个股文件仅滚动保留 30 天 / 120 条。每天另存首次见到的新闻，供后续波段跨日回看。
        payload = discovery._read(discovery._stock_news_path(code))
        items = payload.get('items') or []
        if payload.get('fetched_on') == day and payload.get('status') in ('ok', 'empty'):
            seen = payload.get('fetched_at') or day
            sources[f'news:{code}'] = {
                'fetched_at': seen,
                'items': [row for row in items if discovery._date(row.get('first_seen_at') or seen) == day],
            }
        if not stock['name'] or not (stock['windows'] or stock['follow']):
            continue
        if not any(row.get('date') == day and stock['name'] in row.get('title', '')
                   and ACTION.search(row['title']) and not RECAP.search(row['title']) and not RISK.search(row['title'])
                   for row in items):
            gaps.append(code)
    # 限额用于补查，不限制主新闻和批量披露。不同名单轮流取，避免某一类占满配额。
    queues = [[code for code in gaps if priority(code) == rank] for rank in range(4)]
    selected = []
    while any(queues) and len(selected) < EXTRA_SEARCH_LIMIT:
        for queue in queues:
            if queue and len(selected) < EXTRA_SEARCH_LIMIT:
                selected.append(queue.pop(0))
    if len(gaps) > len(selected):
        errors.append(f'补充检索限额 {len(selected)} 只，另有 {len(gaps) - len(selected)} 只未补查')
    for code in selected:
        for kind in ('search', 'cninfo', 'reply'):
            if kind == 'reply' and not code.startswith(('0', '3')):
                continue
            if time.monotonic() >= deadline:
                errors.append('补充检索已达时间预算，未覆盖全部缺口')
                break
            collect(kind, code)
        if time.monotonic() >= deadline:
            break
    save(path, {'as_of': day, 'sources': sources, 'errors': errors})


def _event(row: dict, seen: str, day: str, start: str) -> dict | None:
    """保留发布精度。只有披露源可声明公告已发布；媒体提及不升级为公司确认。"""
    title = str(row.get('title') or '').strip()
    published = str(row.get('published_at') or row.get('date') or '')
    stamp = _timestamp(published)
    observed_at = row.get('first_seen_at') or row.get('pushed_at') or seen
    observed = _timestamp(observed_at)
    if not title or not stamp or not observed or observed.date().isoformat() > day:
        return None
    when = stamp.date().isoformat()
    if not start <= when <= day:
        return None
    kind = row.get('source_type', 'media')
    category = classify(title)['category']
    summary = str(row.get('summary') or '').strip()[:TITLE_LIMIT]
    title_risk = RISK.search(title)
    risk_context = summary if not title_risk and ACTION.search(title) and RISK.search(summary) else None
    risk = bool(title_risk or risk_context)
    if TAPE.search(title) or (not risk and (category in ('noise', 'market') or _is_low_value_event(title))):
        return None
    if not (risk or ACTION.search(title) or RECAP.search(title) or category in ('company', 'policy', 'industry')):
        return None
    level = {'reply': 'reply', 'contract': 'official', 'cninfo': 'official', 'notice': 'official'}.get(kind, 'media')
    fact = {'reply': 'replied', 'official': 'announced', 'media': 'reported'}[level]
    if RUMOR.search(title) and level == 'media':
        fact = 'unverified'
    digest = text_digest(title)
    return {
        'title': title[:TITLE_LIMIT], 'source': row.get('source_label') or row.get('source') or '媒体',
        'source_type': kind, 'url': _url(row.get('url')), 'content_hash': digest,
        'published_at': stamp.isoformat() if len(published) > 10 and stamp.time() != datetime.min.time() else when,
        'first_seen_at': observed.isoformat() if len(str(observed_at)) > 10 else observed.date().isoformat(),
        'occurred_at': row.get('occurred_at'), 'evidence_level': level, 'fact_status': fact,
        'event_type': category if level == 'media' and category in ('industry', 'policy') else 'company',
        'counter': risk, 'risk_context': risk_context, 'recap': bool(RECAP.search(title)),
        'actionable': bool(ACTION.search(title)) and not RUMOR.search(title),
    }


def _dedupe(events: list[dict]) -> list[dict]:
    # 同日同层优先保留有时分秒的最早记录。仅有日期的公告不应抢在精确披露前面。
    unique = []
    for event in sorted(events, key=lambda item: (not item['counter'], item['relation'] == 'mention',
                                                 len(item['published_at']) == 10, item['published_at'],
                                                 item['first_seen_at'])):
        if any(old['event_id'] == event['event_id'] or (
            old['published_at'][:10] == event['published_at'][:10]
            and old['evidence_level'] == event['evidence_level'] and old['counter'] == event['counter']
            and (text_similarity(old['title'], event['title']) or 0) >= SIMILARITY
        ) for old in unique):
            continue
        unique.append(event)
    return sorted(unique, key=lambda item: item['published_at'])


def collect(day: str, stocks: dict, *, refresh: bool) -> tuple[dict, dict]:
    errors: list[str] = []
    if refresh and day == date.today().isoformat() and stocks:
        try:
            _refresh(day, stocks, errors)
        except OSError as exc:
            errors.append(f'披露归档失败：{type(exc).__name__}')
    root = discovery.CACHE_ROOT
    dates = list(_days(day))
    indexed = defaultdict(list)
    # 只用完整公司名/独立代码建立直连。分词检索返回的其他股票不算本票证据。
    names = {s['name']: code for code, s in stocks.items() if len(s['name']) >= 2}
    tokens = {**names, **{code: code for code in stocks}}
    issuers = set(name_map().values())
    terms = defaultdict(set)
    for code, stock in stocks.items():
        for term in stock['concepts']:
            if len(term) >= 3:
                terms[term].add(code)
    matcher = re.compile('|'.join(re.escape(t) if not t.isdigit() else rf'(?<!\d){t}(?!\d)'
                                  for t in sorted(tokens, key=len, reverse=True)) or '(?!)')

    def add(row: dict[str, Any], seen: str, target: str = '') -> None:
        symbol = row.get('code') if row.get('source_type') in disclosures.LABELS else None
        if symbol and symbol not in stocks:
            return
        title = str(row.get('title') or '')
        direct = {symbol} if symbol else {tokens[t] for t in matcher.findall(title)}
        if not direct and target and discovery._named(title + ' ' + str(row.get('summary') or ''),
                                                     [stocks[target]['name']] if stocks[target]['name'] else [], target):
            # 只在摘要中出现：提及本身不能证明是这家公司的订单或公告。
            direct = {target}
            row = {**row, 'mention_only': True}
        indirect = {c: term for term, codes in terms.items() if term in title for c in codes} if not direct else {}
        if not direct and not indirect:
            return
        # 非候选公司的单票披露也会命中行业词，例如“乙公司：半导体生产线投产”。
        if indirect and (re.split(r'[：:（(]', title, maxsplit=1)[0].strip() in issuers
                         or re.search(r'(?<!\d)\d{6}(?!\d)', title)):
            return
        event = _event(row, seen, day, dates[-1])
        if not event:
            return
        for code in direct or indirect:
            if target and target != code:
                continue
            relation = 'mention' if row.get('mention_only') or len(direct) > 1 else 'direct'
            if code in indirect:
                if event['event_type'] not in ('industry', 'policy') or event['counter']:
                    continue
                relation = 'sector'
            identity = (code, event['published_at'][:10], event['evidence_level'], event['content_hash'])
            indexed[code].append({**event, 'event_id': 'evt_' + text_digest('|'.join(identity)),
                                  'code': code, 'relation': relation, 'theme': indirect.get(code)})

    covered = []
    news_codes = set()
    for current in dates:
        sources = discovery._read(_source_path(current))
        batches = sources.get('sources', {}) if sources.get('as_of') == current else {}
        if 'notice' in batches:
            covered.append(current)
        if current == day:
            if not errors:
                errors.extend(sources.get('errors') or [])
            if 'notice' not in batches or 'contract' not in batches:
                errors.append('当日公告或合同归档不完整')
        for key, batch in batches.items():
            source, _, target = key.partition(':')
            if current == day and source == 'news' and target in stocks:
                news_codes.add(target)
            if not target or target in stocks:
                for row in batch.get('items') or []:
                    add(row, batch.get('fetched_at'), target)
        for folder, prefix in (('market_news', 'news'), ('news_flash', 'flash')):
            payload = discovery._read(root / folder / f'{prefix}_{_stamp(current)}.json')
            if payload.get('date', payload.get('as_of')) != current:
                if current == day:
                    errors.append(f'当日{"市场快讯" if prefix == "news" else "产业快讯"}未归档')
                continue
            for row in payload.get('items') or []:
                add(row, payload.get('generated_at') or payload.get('updated_at'))
    for code in stocks:
        payload = discovery._read(discovery._stock_news_path(code))
        seen = payload.get('fetched_at') or payload.get('fetched_on')
        if payload.get('fetched_on') == day and payload.get('status') in ('ok', 'empty'):
            news_codes.add(code)
        for row in payload.get('items') or []:
            add(row, seen, code)
    return {code: _dedupe(items) for code, items in indexed.items()}, {
        'news_checked': len(news_codes), 'news_codes': sorted(news_codes), 'notice_days': covered,
        'errors': list(dict.fromkeys(errors)),
    }
