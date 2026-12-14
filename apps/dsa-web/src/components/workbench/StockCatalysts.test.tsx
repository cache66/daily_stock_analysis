import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import type { CatalystStock, StockCatalystReview } from '../../api/workbench';
import { StockCatalysts } from './StockCatalysts';

afterEach(cleanup);
const day = '2026-12-11';
const sample: CatalystStock = {
  code: '600797', name: '浙大网新', tags: ['limit_up', 'strong'], group: '未找到明确催化',
  mode: 'rules', driver_type: 'unknown', unknown_reason: '仅有后续材料',
  primary_event_id: null, secondary_event_ids: [], counter_event_ids: ['b'], post_hoc_event_ids: ['a', 'b'],
  follow: [{ day: '2026-12-10', offset: 1, event_ids: ['a', 'b'] }],
  windows: [
    { kind: 'limit_up', start: day, end: day, first_seal: '09:49:13', history_limited: false, candidate_event_ids: [] },
    { kind: 'strong', start: '2026-12-04', end: day, change_pct: 22, history_limited: true, candidate_event_ids: [] },
  ],
  events: [
    {
      event_id: 'a', title: '板块早盘拉升', published_at: `${day}T10:03:00`, first_seen_at: `${day}T18:00:00`,
      source: '东财新闻', relation: 'direct', fact_status: 'reported', evidence_level: 'media', counter: false,
      timings: ['after', 'during'], url: 'https://example.org/news',
    },
    {
      event_id: 'b', title: '关于异常波动的公告', published_at: `${day}T17:55:00`, first_seen_at: `${day}T18:00:00`,
      source: '巨潮公告', relation: 'direct', fact_status: 'announced', evidence_level: 'official', counter: true,
      timings: ['after', 'during'], url: 'javascript:alert(1)',
    },
  ],
};
const review: StockCatalystReview = {
  as_of: day,
  coverage: { total: 4, limit_up: 4, ai_total: 0, ai_matched: 0, ai_skipped: 0, with_primary: 0, with_official: 0, only_later: 1, without_evidence: 3, news_checked: 1, errors: ['缺少公告'] },
  rows: [sample, ...['电力', '旅游', '半导体'].map((group, index): CatalystStock => ({
    ...sample, code: `60000${index}`, name: `${group}企业`, group: `${group}联动`, driver_type: 'sector',
    events: [], post_hoc_event_ids: [], counter_event_ids: [], follow: [],
  }))],
};
function show(asOf = day) {
  render(<MemoryRouter><StockCatalysts review={review} asOf={asOf} contextDate={day} /></MemoryRouter>);
}

describe('每日复盘上涨线索', () => {
  it('默认只显示三组，搜索可直达未明股并核对各窗口和风险，不接受不安全的来源链接', () => {
    show();
    expect(screen.queryByText('未找到明确催化')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '查看全部 4 组' }));
    expect(screen.getByText('未找到明确催化')).toBeTruthy();
    expect(screen.queryByText('仅有后续材料')).toBeNull();
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: '600797' } });
    expect(screen.getByText('仅有后续材料')).toBeTruthy();
    expect(screen.getByText(/首封 09:49:13/)).toBeTruthy();
    expect(screen.getByText(/历史覆盖不足/)).toBeTruthy();
    expect(screen.getByText(/第 1 个交易日核验/)).toBeTruthy();
    expect(screen.getByText(/风险或反证：/)).toBeTruthy();
    expect(screen.getByRole('link', { name: '浙大网新 600797' }).getAttribute('href')).toBe(`/workbench/stock/600797?as_of=${day}&date=${day}`);
    fireEvent.click(screen.getByText(/核对时间线/));
    expect(screen.getAllByText(/涨停：首封后 · 近 5 日：区间内/)).toHaveLength(2);
    expect(screen.getAllByRole('link', { name: '板块早盘拉升' })[0].getAttribute('href')).toBe('https://example.org/news');
    expect(screen.queryByRole('link', { name: '关于异常波动的公告' })).toBeNull();
  });

  it('筛选反证和后续，组合查询无结果时说明原因', () => {
    show();
    const range = screen.getByRole('combobox');
    fireEvent.change(range, { target: { value: 'risk' } });
    expect(screen.queryByText('电力联动')).toBeNull();
    expect(screen.getByText('未找到明确催化')).toBeTruthy();
    fireEvent.change(range, { target: { value: 'follow' } });
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: '电力' } });
    expect(screen.getByText(/没有匹配的股票/)).toBeTruthy();
  });

  it('可以搜后续消息标题，AI 已核查但弃选的股票不会混入已选结果', () => {
    const chosen: CatalystStock = {
      ...sample, mode: 'ai', primary_event_id: 'a', group: '合同与订单', driver_type: 'company',
      events: [{ ...sample.events[0], title: '签订合同', timings: ['before', 'during'] }],
      post_hoc_event_ids: [], counter_event_ids: [],
    };
    const rows: CatalystStock[] = [chosen, { ...sample, mode: 'ai', code: '600001', name: '弃选样本' },
      { ...chosen, mode: 'rules', code: '600002', name: '规则样本' }];
    render(<MemoryRouter><StockCatalysts review={{ ...review, rows }} asOf={day} contextDate={day} /></MemoryRouter>);
    const search = screen.getByRole('searchbox');
    fireEvent.change(search, { target: { value: '早盘拉升' } });
    expect(screen.getByText(/找到 1 只，搜索范围包含后续材料/)).toBeTruthy();
    expect(screen.getByText('弃选样本 600001')).toBeTruthy();
    fireEvent.change(search, { target: { value: '' } });
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'primary' } });
    expect(screen.getByText('找到 2 只')).toBeTruthy();
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'ai' } });
    expect(screen.getByText('找到 1 只')).toBeTruthy();
    expect(screen.queryByText(/规则样本|弃选样本/)).toBeNull();
  });

  it('不同日快照不显示', () => {
    show('2026-12-10');
    expect(screen.queryByRole('region', { name: '上涨线索' })).toBeNull();
  });

  it('炸板窗口显示炸板而不是首封', () => {
    const broken: CatalystStock = {
      ...sample, code: '600010', name: '炸板样本', tags: ['broken'], group: '未找到明确催化',
      primary_event_id: null, secondary_event_ids: [], counter_event_ids: [], post_hoc_event_ids: [],
      follow: [], events: [],
      windows: [{ kind: 'broken', start: day, end: day, first_seal: '10:00:00', history_limited: false, candidate_event_ids: [] }],
    };
    render(<MemoryRouter><StockCatalysts review={{ ...review, rows: [broken] }} asOf={day} contextDate={day} /></MemoryRouter>);
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: '600010' } });
    expect(screen.getByText(/炸板 10:00:00/)).toBeTruthy();
    expect(screen.queryByText(/首封 10:00:00/)).toBeNull();
  });
});
