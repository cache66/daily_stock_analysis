"""复盘披露源：公告按日批量，巨潮和深市互动易只针对缺口补采。"""
from __future__ import annotations

from typing import Any

from src.services.hot_board_service import normalize_code
from src.services.market_event_service import _timestamp, _url

LABELS = {'notice': '东财公告', 'contract': '重大合同', 'cninfo': '巨潮公告', 'reply': '互动易回复'}
BULK_TIMEOUT = 35
SINGLE_TIMEOUT = 8


def records(kind: str, frame, *, start: str, day: str, code: str = '') -> list[dict[str, Any]]:
    # 公告日不同于合同签署日。互动易只看已答复条目，不把提问时间或问题中的说法当事实。
    code_col = '股票代码' if kind in ('contract', 'reply') else '代码'
    time_col = {'cninfo': '公告时间', 'reply': '更新时间'}.get(kind, '公告日期')
    title_col = {'contract': '合同名称', 'reply': '回答内容'}.get(kind, '公告标题')
    if not frame.empty and not {code_col, time_col, title_col}.issubset(frame.columns):
        raise ValueError(f'{kind} 披露字段缺失')
    items = []
    for row in frame.fillna('').to_dict('records'):
        symbol = normalize_code(row.get(code_col))
        stamp = _timestamp(row.get(time_col))
        title = str(row.get(title_col) or '').strip()
        if not title or not stamp or not start <= stamp.date().isoformat() <= day:
            continue
        if len(symbol) != 6 or not symbol.isdigit() or (code and symbol != code):
            continue
        occurred = _timestamp(row.get('签署日期'))
        # 00:00 通常是数据源补的占位，不能误判成凌晨已公开。
        precise = kind in ('cninfo', 'reply') and bool(stamp.hour or stamp.minute or stamp.second)
        items.append({
            'code': symbol, 'source_type': kind, 'source': LABELS[kind],
            'title': ('签署重大合同：' if kind == 'contract' else '') + title,
            'url': _url(row.get('公告链接') or row.get('网址')),
            'published_at': stamp.isoformat() if precise else stamp.date().isoformat(),
            'occurred_at': occurred.date().isoformat() if occurred else None,
        })
    return items


def fetch(kind: str, *, start: str, day: str, code: str = '') -> list[dict[str, Any]]:
    import akshare as ak
    from data_provider.akshare_fetcher import akshare_call_with_timeout_retry

    dates = {'start_date': start.replace('-', ''), 'end_date': day.replace('-', '')}
    if kind == 'notice':
        func, params = ak.stock_notice_report, {'symbol': '全部', 'date': dates['end_date']}
    elif kind == 'contract':
        func, params = ak.stock_zdhtmx_em, dates
    elif kind == 'cninfo' and code:
        func, params = ak.stock_zh_a_disclosure_report_cninfo, {'symbol': code, **dates}
    elif kind == 'reply' and code.startswith(('0', '3')):
        func, params = ak.stock_irm_cninfo, {'symbol': code}
    else:
        raise ValueError('不支持的披露源或市场')
    frame = akshare_call_with_timeout_retry(
        func, timeout=SINGLE_TIMEOUT if code else BULK_TIMEOUT, attempts=1, call_name=func.__name__, **params,
    )
    if kind == 'notice' and frame.empty:
        raise ValueError('全市场公告返回为空')
    return records(kind, frame, start=start, day=day, code=code)
