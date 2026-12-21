# -*- coding: utf-8 -*-
"""每日复盘初筛：用真实的候选合并、序号校验和磁盘缓存，只替换模型边界。"""

import json
from copy import deepcopy
from unittest.mock import Mock

import pytest

from src.services import review_shortlist_service as shortlist

DAY = '2026-12-11'


@pytest.fixture
def sections():
    def pool(*rows):
        return {'status': 'ok', 'as_of': DAY, 'rows': list(rows)}

    return {
        'focus_pool': pool(
            {'code': '000001', 'name': '样本甲', 'reasons': ['人气榜第 2'], 'change_pct': -3.8,
             'net_buy': -5e8, 'in_structure': False, 'structure_missing_ma20': True},
            {'code': '000002', 'name': '*ST样本', 'reasons': ['风险警示']},
            {'code': '000003', 'name': '样本退', 'reasons': ['已退市']},
        ),
        'strategy_picks': pool(
            {'code': '000001', 'name': '样本甲', 'strategies': ['新高'], 'quality_label': '偏弱', 'risks': ['孤证']},
            {'code': '000004', 'name': '样本乙', 'strategies': ['龙头']},
        ),
        'strong_watch': {**pool({'code': '000005', 'name': '样本丙', 'ret5': .15, 'stage': '起步'}),
                         'leader_rows': [{'code': '000006', 'ret5': .92}]},
        'hot_board': pool({'code': '000007', 'reasons': ['热榜原文']}),
        'review_ledger': pool({'code': '000008', 'reasons': ['后验收益']}),
    }


def test_selection_only_accepts_local_evidence_and_caches_by_input(tmp_path, sections, monkeypatch):
    before = deepcopy(sections)
    generate = Mock(return_value='```json\n[3,1]\n```')
    monkeypatch.setattr(shortlist, '_generate', generate)
    result = shortlist.build_review_shortlist(DAY, sections, tmp_path, generate=True)
    assert result['mode'] == 'ai' and result['candidate_count'] == 3
    third, first = result['rows']
    assert third['code'] == '000005' and third['evidence'] == ['近 5 日 +15.0%', '起步']
    assert first['sources'] == ['focus_pool', 'strategy_picks']
    assert first['evidence'] == ['人气榜第 2', '当日 -3.8%', '新高', '质检偏弱']
    assert first['risks'] == ['龙虎榜净卖', 'MA20 数据缺失', '孤证']
    assert sections == before
    prompt = generate.call_args.args[0]
    assert all(word not in prompt for word in ('样本', '000001', '热榜原文', '后验收益', '92.0%'))
    assert json.loads(prompt.split('\n')[-1])[1]['依据'] == ['龙头']
    assert shortlist.build_review_shortlist(DAY, sections, tmp_path) == result
    assert shortlist.build_review_shortlist(DAY, sections, tmp_path, generate=True) == result
    sections['strategy_picks']['rows'][0]['risks'].append('风险变化')
    assert shortlist.build_review_shortlist(DAY, sections, tmp_path)['mode'] == 'rules'
    generate.assert_called_once()


def test_stale_wrong_day_and_failed_sections_never_enter_prompt(tmp_path, sections, monkeypatch):
    generate = Mock()
    monkeypatch.setattr(shortlist, '_generate', generate)
    sections['strong_watch']['as_of'] = '2026-12-10'
    sections['strategy_picks']['status'] = 'error'
    sections['focus_pool']['stale'] = True
    result = shortlist.build_review_shortlist(DAY, sections, tmp_path, generate=True)
    assert result['rows'] == [] and result['candidate_count'] == 0 and result['mode'] == 'rules'
    generate.assert_not_called()


@pytest.mark.parametrize('answer', [None, '', '推测 [1]', '[0]', '[8]', '[true]', '[1.0]', '["2"]',
                                    '[1,1]', '[1,2,3,4]', '{"code":"000001"}', TimeoutError()])
def test_invalid_results_fall_back_to_rules_without_writing(tmp_path, sections, monkeypatch, answer):
    generate = Mock(side_effect=answer) if isinstance(answer, Exception) else Mock(return_value=answer)
    monkeypatch.setattr(shortlist, '_generate', generate)
    sections['focus_pool']['rows'] += [
        {'code': f'60000{i}', 'name': '样本', 'reasons': ['涨停'], 'change_pct': '未知', 'net_buy': '—'}
        for i in range(4)
    ]
    result = shortlist.build_review_shortlist(DAY, sections, tmp_path, generate=True)
    assert result['mode'] == 'rules'
    assert [row['code'] for row in result['rows']] == ['000001', '600000', '600001']
    assert not list(tmp_path.iterdir())


def test_focus_structure_risks_describe_the_actual_gap(tmp_path):
    day = '2026-12-11'
    sections = {
        'focus_pool': {
            'status': 'ok', 'as_of': day,
            'rows': [
                {'code': '000001', 'name': '样本甲', 'reasons': ['涨停'], 'in_structure': False,
                 'structure_state': 'below_ma20', 'excess20_pp': 12.53, 'dist_ma20': -0.012},
                {'code': '000002', 'name': '样本乙', 'reasons': ['涨停'], 'in_structure': False,
                 'structure_state': 'underperform', 'excess20_pp': -3.2, 'dist_ma20': 0.01},
                {'code': '000003', 'name': '样本丙', 'reasons': ['涨停'], 'in_structure': False,
                 'structure_state': 'missing'},
            ],
        },
    }
    result = shortlist.build_review_shortlist(day, sections, tmp_path)
    risks = {row['code']: row['risks'] for row in result['rows']}
    assert risks['000001'] == ['结构未确认：低于 MA20 1.2%']
    assert risks['000002'] == ['结构未确认：20 日超额 -3.2pp']
    assert risks['000003'] == ['结构数据缺失']


def test_abstention_is_not_a_failure_and_corrupt_cache_cannot_supply_ids(tmp_path, sections, monkeypatch):
    generate = Mock(return_value='[]')
    monkeypatch.setattr(shortlist, '_generate', generate)
    result = shortlist.build_review_shortlist(DAY, sections, tmp_path, generate=True)
    assert result['mode'] == 'ai' and not result['rows']
    assert shortlist.build_review_shortlist(DAY, sections, tmp_path) == result
    path = tmp_path / 'shortlist_20261211.json'
    saved = json.loads(path.read_text())
    for corrupt in (json.dumps({**saved, 'ids': [-1]}), '{'):
        path.write_text(corrupt)
        assert shortlist.build_review_shortlist(DAY, sections, tmp_path)['mode'] == 'rules'
    generate.assert_called_once()


def test_degraded_focus_pool_still_previews_rules(tmp_path):
    """聚焦池降级（缺龙虎榜/涨停/结构、status=degraded）时规则预览仍可用。"""
    day = '2026-12-21'
    sections = {
        'focus_pool': {
            'status': 'degraded', 'as_of': day, 'degraded': ['lhb', 'limit_up'],
            'rows': [{'code': '000001', 'name': '样本甲', 'reasons': ['人气榜第 1']}],
        },
    }
    result = shortlist.build_review_shortlist(day, sections, tmp_path)
    assert result['mode'] == 'rules'
    assert [row['code'] for row in result['rows']] == ['000001']
