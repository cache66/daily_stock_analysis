"""离线复盘：走真实文件、日线查询、时序判定和 AI 输出校验，只替换外部数据和模型。"""
import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
from sqlalchemy import create_engine, text

from data_provider import catalyst_disclosures as disclosures
from src.services import review_shortlist_service as shortlist
from src.services import stock_catalyst_evidence as evidence
from src.services import stock_catalyst_service as svc
from src.services import stock_discovery_service as discovery
from src.storage import DatabaseManager

DAY = '2026-12-11'
CODE = '600797'
NAME = '浙大网新'


class Today(date):
    @classmethod
    def today(cls):
        return cls.fromisoformat(DAY)


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setattr(discovery, 'CACHE_ROOT', tmp_path)
    monkeypatch.setattr(svc, 'date', Today)
    monkeypatch.setattr(evidence, 'date', Today)
    engine = create_engine('sqlite://')
    with engine.begin() as con:
        con.execute(text('create table stock_daily (date text, code text)'))
        days = [date.fromisoformat(DAY) - timedelta(days=n) for n in range(40)]
        con.execute(text('insert into stock_daily values (:day, :code)'), [
            {'day': day.isoformat(), 'code': code} for day in days if day.weekday() < 5
            for code in (CODE, '600002') if not (code == CODE and day.isoformat() == '2026-12-09')
        ])
    monkeypatch.setattr(DatabaseManager, 'get_instance', lambda: SimpleNamespace(session_scope=engine.begin))
    pool = {CODE: {'name': NAME, 'kind': 'limit_up', 'first_seal': 94913}}
    yield SimpleNamespace(folder=tmp_path / 'workbench', pool=pool, sections={
        'market_review': {'as_of': DAY, 'status': 'ok', 'pool_index': pool},
    })
    engine.dispose()


def news(*rows, code=CODE, seen=DAY):
    evidence.save(discovery._stock_news_path(code), {
        'fetched_at': f'{seen}T20:00:00', 'fetched_on': seen, 'status': 'ok', 'items': [
            {'source': '东财新闻', 'published_at': stamp, 'date': stamp[:10], 'title': title, **extra}
            for stamp, title, extra in rows
        ],
    })


def build(ctx, **kwargs):
    return svc.build_stock_catalysts(DAY, ctx.sections, ctx.folder, **kwargs)


def test_timing_risk_dedup_and_rolling_news_not_backdated(ctx):
    early = NAME + '中标电力设备采购项目'
    news((DAY + 'T01:40:00+00:00', early, {}), (DAY + ' 09:41:00', early, {}),
         (DAY + ' 09:49:13', NAME + '获得新订单', {}), (DAY, NAME + '新产品获批', {}),
         (DAY + ' 10:03:00', NAME + '签订合同', {}), (DAY, NAME + '突破五日均线', {}),
         (DAY + ' 08:40:00', NAME + '：公司无“56亿半导体订单”情况', {}),
         (DAY + ' 08:30:00', NAME + '：相关订单金额极小', {}),
         (DAY + ' 08:00:00', NAME + '拟收购资产', {}),
         (DAY + ' 07:50:00', '同行企业签订合同', {'summary': NAME + '也在关注'}),
         ('2026-12-10', NAME + '新产品投产', {'first_seen_at': '2026-12-12'}),
         ('2026-12-12', NAME + '并购重组', {}))
    row = build(ctx)['rows'][0]
    events = row['events']
    assert len(events) == 7
    assert len(row['counter_event_ids']) == 2
    assert sum(e['timing'] == 'uncertain' for e in events) == 2
    assert len(row['post_hoc_event_ids']) == 1
    assert any(e['fact_status'] == 'unverified' for e in events)
    assert not any(e['relation'] == 'mention' for e in events)
    primary = next(e for e in events if e['event_id'] == row['primary_event_id'])
    assert primary['title'] == early and primary['published_at'] == DAY + 'T09:40:00'
    assert row['pre_first_seal'] and row['windows'][0]['candidate_event_ids'] == [primary['event_id']]
    assert not ctx.folder.exists()


def test_timeline_drops_recap_mention_and_generic_sector_noise(ctx):
    ctx.pool[CODE]['industry'] = '数据中心'
    news(
        (DAY + ' 09:00:00', NAME + '2连板！', {}),
        (DAY + ' 09:10:00', NAME + '数据中心项目投产', {}),
        (DAY + ' 09:20:00', NAME + '投资成立新公司', {}),
        (DAY + ' 09:30:00', '85股股东户数连续下降', {'summary': NAME + '在列'}),
        (DAY + ' 09:40:00', '工信部：规范互联网数据中心业务计费管理工作', {}),
        (DAY + ' 09:50:00', '某公司数据中心智能工厂投产', {}),
    )
    row = build(ctx)['rows'][0]
    titles = [event['title'] for event in row['events']]
    assert titles == [NAME + '数据中心项目投产', '某公司数据中心智能工厂投产']


def test_multiple_windows_use_stock_bars_not_market_calendar(ctx):
    ctx.sections['strong_watch'] = {'as_of': DAY, 'rows': [{'code': CODE, 'ret5': .18}]}
    ctx.sections['trigger_scan'] = {'as_of': DAY, 'items': {
        'slow_climb': [{'code': CODE, 'move': {'start_date': '2026-11-13', 'end_date': DAY, 'change_pct': 43.63}}],
    }}
    news(('2026-11-12', NAME + '产品获批', {}), ('2026-12-02', NAME + '订单落地', {}),
         (DAY + ' 09:45:00', NAME + '并购完成', {}))
    row = build(ctx)['rows'][0]
    assert [w['start'] for w in row['windows']] == [DAY, '2026-12-03', '2026-11-13']
    assert [w['change_pct'] for w in row['windows'][1:]] == [18, 43.63]
    assert all(w['history_limited'] for w in row['windows'][1:])
    assert row['events'][-1]['timings'] == ['before', 'during', 'during']
    assert [w['candidate_event_ids'] for w in row['windows']] == [[e['event_id']] for e in reversed(row['events'])]


def test_hot_only_rows_do_not_expand_the_catalyst_universe(ctx):
    ctx.pool.clear()
    ctx.sections['hot_board'] = {'as_of': DAY, 'quote_date': DAY, 'rows': [{
        'code': '600123', 'name': '热榜独票', 'change_pct': -4.2,
    }], 'up_rows': []}
    result = build(ctx)
    assert result['rows'] == []
    assert result['coverage']['total'] == 0


def test_slow_climb_without_move_falls_back_to_twenty_bars(ctx):
    ctx.pool.clear()
    ctx.sections['hot_board'] = {'as_of': DAY, 'quote_date': DAY, 'rows': [], 'up_rows': []}
    ctx.sections['trigger_scan'] = {'as_of': DAY, 'items': {
        'slow_climb': [{'code': '600002', 'name': '慢涨样本'}],
    }}
    row = build(ctx)['rows'][0]
    window = row['windows'][0]
    assert window['kind'] == 'slow_climb'
    assert window['start'] < DAY and window['end'] == DAY
    assert not row.get('window_missing')


def test_ai_budget_is_reported_instead_of_silently_dropping_rows(ctx, monkeypatch):
    codes = [f'60{i:04d}' for i in range(1, 82)]
    stocks = {code: {
        'code': code, 'name': f'样本{i}', 'tags': ['limit_up'], 'concepts': [], 'follow': [],
        'windows': [{'kind': 'limit_up', 'start': DAY, 'end': DAY, 'first_seal': '10:00:00'}],
    } for i, code in enumerate(codes, 1)}
    monkeypatch.setattr(svc, '_candidates', lambda *args, **kwargs: stocks)

    def collect(day, candidates, *, refresh):
        materials = {}
        for code in candidates:
            materials[code] = [{
                'event_id': f'evt_{code}', 'code': code, 'title': f'{code} 签订合同',
                'published_at': '2026-12-10', 'first_seen_at': '2026-12-10T20:00:00',
                'source': '测试', 'source_type': 'news', 'event_type': 'company', 'theme': '合同与订单',
                'counter': False, 'recap': False, 'actionable': True, 'relation': 'direct',
                'evidence_level': 'media', 'fact_status': 'reported', 'url': None,
                'risk_context': '', 'occurred_at': None,
            }]
        return materials, {'news_checked': len(candidates), 'news_codes': list(candidates),
                           'notice_days': [day], 'errors': []}

    monkeypatch.setattr(evidence, 'collect', collect)
    calls = []
    monkeypatch.setattr(svc, '_ai_choices', lambda rows: calls.append(len(rows)) or {})
    result = build(ctx, generate=True)
    assert calls == [svc.MAX_AI_ROWS]
    assert result['coverage']['total'] == 81
    assert result['coverage']['ai_skipped'] == 1
    assert any('剩余 1 只' in error for error in result['coverage']['errors'])


def test_only_followup_is_not_a_trigger_and_weekend_hot_board_is_ignored(ctx):
    ctx.sections['hot_board'] = {'as_of': '2026-12-13', 'quote_date': DAY, 'rows': [{'code': '600123'}]}
    ctx.pool[CODE]['industry'] = '信息服务'
    ctx.pool['600002'] = {'name': '另一公司', 'kind': 'limit_up', 'industry': '信息服务'}
    ctx.pool['600003'] = {'name': '独立公司', 'kind': 'broken', 'industry': '信息服务'}
    ctx.pool['920001'] = {'kind': 'limit_up'}
    news((DAY + ' 10:03:00', NAME + '签订后续合同', {}))
    result = build(ctx)
    assert result['coverage']['only_later'] == 1 and result['coverage']['without_evidence'] == 2
    assert result['coverage']['limit_up'] == 2
    assert [r['driver_type'] for r in result['rows']] == ['sector', 'sector', 'unknown']
    assert not any(r['primary_event_id'] or r['pre_first_seal'] for r in result['rows'])
    assert result['rows'][-1]['unknown_reason'] == '未找到明确催化'


def test_disclosure_columns_dates_links_and_answers():
    options = dict(start='2026-12-01', day=DAY)
    contract = disclosures.records('contract', pd.DataFrame([{
        '股票代码': '000001', '合同名称': '设备采购', '签署日期': date(2026, 11, 1), '公告日期': DAY,
    }]), **options)[0]
    assert contract['published_at'] == DAY and contract['occurred_at'] == '2026-11-01'
    reply = disclosures.records('reply', pd.DataFrame([
        {'股票代码': '000001', '提问内容': '签订百亿合同？', '回答内容': '未签合同', '更新时间': DAY + ' 11:30:00'},
        {'股票代码': '000001', '提问内容': '签订百亿合同？', '回答内容': '', '更新时间': DAY},
        {'股票代码': '000002', '回答内容': '串票', '更新时间': DAY},
    ]), code='000001', **options)
    assert len(reply) == 1 and reply[0]['title'] == '未签合同' and '11:30:00' in reply[0]['published_at']
    notices = disclosures.records('cninfo', pd.DataFrame([{
        '代码': CODE, '公告标题': '新合同公告', '公告时间': DAY + ' 00:00:00', '公告链接': 'javascript:alert(1)',
    }]), **options)
    assert notices[0]['url'] is None and notices[0]['published_at'] == DAY
    with pytest.raises(ValueError, match='字段缺失'):
        disclosures.records('notice', pd.DataFrame([{'标题': '未知格式'}]), **options)


def test_one_source_failure_preserves_disclosure_and_read_never_fetches(ctx, monkeypatch):
    # 采用系统日期，让真实的本机采集时间也参与截止日判断。
    today = date.today().isoformat()
    monkeypatch.setattr(svc, 'date', date)
    monkeypatch.setattr(evidence, 'date', date)
    ctx.sections['market_review']['as_of'] = today
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    news((today + ' 08:00:00', NAME + '签订合作协议', {}), seen=today)
    def fetch(kind, **kw):
        if kind == 'notice':
            raise TimeoutError('private-url')
        return disclosures.records('contract', pd.DataFrame([{
            '股票代码': CODE, '合同名称': '供应商协议', '签署日期': yesterday, '公告日期': yesterday,
        }]), **kw)
    remote = Mock(side_effect=fetch)
    monkeypatch.setattr(disclosures, 'fetch', remote)
    first = svc.build_stock_catalysts(today, ctx.sections, ctx.folder, refresh=True)
    again = svc.build_stock_catalysts(today, ctx.sections, ctx.folder)
    assert remote.call_count == 2
    assert first == again and first['coverage']['news_checked'] == 1
    assert 'TimeoutError' in str(first['coverage']['errors']) and 'private-url' not in str(first)
    row = first['rows'][0]
    assert row['events'][0]['evidence_level'] == 'official'
    assert row['primary_event_id'] == row['events'][0]['event_id']


def test_ai_only_accepts_own_candidates_abstention_cache_and_changed_inputs(ctx, monkeypatch):
    from src import analyzer
    ctx.pool['600002'] = {'name': '二号公司', 'kind': 'limit_up', 'first_seal': 100000}
    ctx.pool['600003'] = {'name': '三号公司', 'kind': 'limit_up', 'first_seal': 101000}
    news(('2026-12-10', NAME + '签订大额合同', {}), (DAY + ' 15:00:00', NAME + '宣布重组', {}))
    news(('2026-12-10', '二号公司获得订单', {}), code='600002')
    news(('2026-12-10', '三号公司投产', {}), code='600003')
    batches = []
    def generate(prompt, **kwargs):
        assert '宣布重组' not in prompt
        candidates = json.loads(prompt.split('\n')[-1])
        batches.append([item['code'] for item in candidates])
        event = candidates[0]['events'][0]['event_id']
        return json.dumps({CODE: [event], '600002': [], '600003': [event]})
    monkeypatch.setattr(analyzer, 'GeminiAnalyzer', lambda: SimpleNamespace(is_available=lambda: True, generate_text=generate))
    first = build(ctx, generate=True)
    assert first['coverage']['ai_matched'] == 2 and first['coverage']['ai_total'] == 3
    assert first['rows'][1]['primary_event_id'] is None
    assert first['rows'][2]['mode'] == 'rules'
    assert first == build(ctx) and len(batches) == 1
    news(('2026-12-10', NAME + '签订另一份订单', {}))
    assert build(ctx)['rows'][0]['mode'] == 'rules'
    build(ctx, generate=True)
    assert batches[-1] == [CODE, '600003']


def test_frozen_history_survives_news_rotation_and_cannot_call_ai(ctx, monkeypatch):
    news(('2026-12-10', NAME + '发布新订单', {}))
    monkeypatch.setattr(svc, '_ai_choices', lambda rows: {CODE: []})
    first = build(ctx, generate=True)
    path = svc._path(ctx.folder, DAY)
    before = path.read_bytes()
    discovery._stock_news_path(CODE).unlink()
    monkeypatch.setattr(svc, 'date', type('NextDay', (date,), {'today': lambda: date(2026, 12, 12)}))
    monkeypatch.setattr(svc, '_ai_choices', lambda rows: pytest.fail('历史不得请求 AI'))
    monkeypatch.setattr(evidence, '_refresh', lambda *args: pytest.fail('历史不得补采'))
    assert build(ctx, refresh=True, generate=True) == first
    assert path.read_bytes() == before


def test_follow_uses_trade_dates_and_does_not_backfill(ctx):
    ctx.pool.clear()
    previous = ['2026-12-10', '2026-12-08']
    for day in previous:
        evidence.save(svc._path(ctx.folder, day), {'schema': svc.ARCHIVE_SCHEMA, 'as_of': day,
                      'unresolved': [{'code': CODE, 'name': NAME}]})
    news(('2026-12-09', NAME + '签订大额合同', {}), (DAY, NAME + '澄清订单传闻', {}))
    row = build(ctx)['rows'][0]
    assert row['tags'] == ['follow'] and row['primary_event_id'] is None
    assert [f['offset'] for f in row['follow']] == [1, 3]
    assert [len(f['event_ids']) for f in row['follow']] == [1, 2]
    assert row['follow'][0]['event_ids'] == row['counter_event_ids']


def test_shortlist_receives_classification_not_raw_titles(ctx, monkeypatch):
    news(('2026-12-10', NAME + '签订保密合同', {}), (DAY, NAME + '股价异常波动', {}))
    ctx.sections['focus_pool'] = {'status': 'ok', 'as_of': DAY, 'rows': [
        {'code': CODE, 'name': NAME, 'reasons': ['结构确认']},
    ]}
    ctx.sections['stock_catalysts'] = build(ctx)
    writer = Mock(return_value='[1]')
    monkeypatch.setattr(shortlist, '_generate', writer)
    shortlist.build_review_shortlist(DAY, ctx.sections, ctx.folder, generate=True)
    prompt = writer.call_args.args[0]
    assert '前置公司线索（媒体报道）' in prompt and '有澄清或风险信息' in prompt
    assert all(word not in prompt for word in (CODE, NAME, '保密合同', 'evt_'))


def test_daily_company_archive_outlives_rolling_news_for_later_wave(ctx, monkeypatch):
    start = '2026-11-06'
    news((start + ' 10:00:00', NAME + '签订采购合同', {}), seen=start)
    monkeypatch.setattr(disclosures, 'fetch', lambda *a, **kw: [])
    stocks = {CODE: {'name': NAME, 'tags': ['limit_up'], 'windows': [{'start': start}], 'follow': []}}
    evidence._refresh(start, stocks, [])
    discovery._stock_news_path(CODE).unlink()
    ctx.pool.clear()
    ctx.sections['trigger_scan'] = {'as_of': DAY, 'items': {'slow_climb': [{
        'code': CODE, 'name': NAME, 'move': {'start_date': '2026-11-09', 'end_date': DAY},
    }]}}
    result = build(ctx)
    row = result['rows'][0]
    assert row['primary_event_id'] == row['events'][0]['event_id']
    assert row['events'][0]['first_seen_at'] == start + 'T20:00:00'
    assert not result['coverage']['news_checked']


def test_summary_denial_and_late_collection_cannot_be_silently_promoted(ctx):
    denial = '公司回复：目前尚未签订合同。'
    news(('2026-12-10', NAME + '披露合同进展', {'summary': denial}))
    evidence.save(discovery.CACHE_ROOT / 'news_flash/flash_20261211.json', {
        'date': DAY, 'updated_at': '2026-12-12',
        'items': [{'published_at': '2026-12-10', 'title': NAME + '产品获批'}],
    })
    row = build(ctx)['rows'][0]
    assert len(row['events']) == 1 and not row['primary_event_id']
    assert row['events'][0]['risk_context'] == denial
    assert row['events'][0]['event_id'] in row['counter_event_ids']


def test_incomplete_archive_is_reported_and_does_not_break_review(ctx):
    evidence.save(svc._path(ctx.folder, DAY), {'schema': svc.ARCHIVE_SCHEMA, 'as_of': DAY, 'events': {}})
    result = build(ctx)
    assert '证据快照不完整' in result['coverage']['errors'][0]
    assert result['rows'][0]['primary_event_id'] is None


def test_same_notice_keeps_precise_disclosure_not_date_placeholder(ctx):
    title = '关于收到中标通知书的公告'
    batches = {}
    for kind, stamp in [('notice', DAY), ('cninfo', DAY + 'T10:12:00')]:
        batches[kind] = {'fetched_at': DAY + 'T19:00:00', 'items': [
            {'source_type': kind, 'code': CODE, 'title': title, 'published_at': stamp},
        ]}
    evidence.save(evidence._source_path(DAY), {'as_of': DAY, 'sources': batches})
    row = build(ctx)['rows'][0]
    assert len(row['events']) == 1 and row['events'][0]['event_type'] == 'company'
    assert not row['primary_event_id'] and row['post_hoc_event_ids'] == [row['events'][0]['event_id']]


def test_unrelated_issuer_cannot_supply_sector_trigger(ctx, monkeypatch):
    ctx.pool[CODE]['industry'] = '半导体'
    monkeypatch.setattr(evidence, 'name_map', lambda: {'600002': '二号公司'})
    evidence.save(discovery.CACHE_ROOT / 'market_news/news_20261211.json', {
        'as_of': DAY, 'generated_at': DAY + 'T20:00:00', 'items': [
            {'published_at': DAY + 'T09:30:00', 'title': '二号公司：半导体新生产线投产'},
            {'published_at': DAY + 'T09:35:00', 'title': '工信部发布半导体行业新规'},
        ],
    })
    row = build(ctx)['rows'][0]
    assert [item['title'] for item in row['events']] == ['工信部发布半导体行业新规']
    assert row['driver_type'] == 'policy' and row['events'][0]['relation'] == 'sector'
