import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import type { WorkbenchMarketEvents } from '../../api/workbench';
import { ImportantEvents } from './ImportantEvents';

afterEach(cleanup);

const sample: WorkbenchMarketEvents = {
  as_of: '2026-12-02',
  status: 'ok',
  total: 2,
  coverage: [
    { label: '实时快讯', status: 'ok', count: 266 },
    { label: '晚间市场快讯', status: 'ok', count: 60 },
  ],
  limitations: [],
  items: [
    {
      id: 'policy-1',
      title: '国务院国资委：组建中国特种化工集团有限公司',
      category: '政策',
      fact_status: 'announced',
      fact_status_label: '已发布',
      listing_status: 'unverified',
      listing_status_label: '上市关系未披露',
      direction: {
        verdict: '结构性偏利好',
        summary: '特种化工、央企重组：结构性偏利好',
        positive: ['特种化工', '央企重组'],
        negative: [],
        reason: '央企/国企专业化整合，提升行业集中度；不是需求扩张或产品涨价。',
        limits: '集团获批/组建不等于资产注入；具体上市公司关系未披露时不判断个股。',
        horizon: '中期',
        confidence: '中',
      },
      group_evidence: '国务院国资委：组建中国特种化工集团',
      first_published_at: '2026-12-02 15:05:08',
      last_published_at: '2026-12-02 16:18:48',
      after_close: true,
      has_pre_market: false,
      has_intraday: false,
      has_after_close: true,
      fact: '组建方案已确认。',
      sources: [
        { title: '组建中国特种化工集团有限公司', published_at: '2026-12-02 15:05:08', source_label: '东财快讯', after_close: true, url: 'https://example.org/policy' },
        { title: '央企名录更新', published_at: '2026-12-02 16:18:48', source_label: '东财快讯', after_close: true, url: null },
      ],
      impact: '组织设立 → 股权 / 资产归属披露 → 核验上市公司关系；不等同于已启动资产注入。',
      checkpoints: ['等待股权划转和上市公司公告。'],
      risk: '集团成立不能证明某家上市公司受益。',
      observation: '盘后发布：不用于解释当天涨跌，等待下一交易日验证。',
      stock_clues: [],
      market: { status: 'missing', stocks: [], sectors: [], note: '无同口径板块数据；不使用相近行业代替。' },
    },
    {
      id: 'industry-1',
      title: '电子布12月涨价落地，薄布涨幅远超厚布，产业链上市公司回应',
      category: '产业',
      fact_status: 'reported',
      fact_status_label: '市场报道',
      direction: {
        verdict: '上游偏利好',
        summary: '电子布、电子级玻纤偏利好；覆铜板、PCB偏利空',
        positive: ['电子布', '电子级玻纤'],
        negative: ['覆铜板', 'PCB'],
        reason: '电子布涨价，上游量价受益；覆铜板/PCB 成本上升。',
        limits: '涨价能否向下游传导仍待确认，不能认定整条链都受益。',
        horizon: '短期',
        confidence: '中',
      },
      first_published_at: '2026-12-02 13:04:00',
      last_published_at: '2026-12-02 19:31:18',
      after_close: false,
      has_pre_market: false,
      has_intraday: true,
      has_after_close: true,
      fact: '电子布价格上调，产业链公司回应。',
      sources: [
        { title: '电子布12月涨价落地', published_at: '2026-12-02 13:04:00', source_label: '同花顺直播', after_close: false, session: '交易时段', url: 'https://example.org/intraday' },
        { title: '覆铜板指数盘中大涨超6%', published_at: '2026-12-02 19:31:18', source_label: '东财快讯', after_close: true, session: '盘后发布', url: 'https://example.org/review' },
      ],
      impact: '电子布 / 铜箔 / 电子树脂 → 覆铜板（CCL）→ PCB；仅为产业结构，不代表全部受益。',
      checkpoints: ['核实具体产品、规格与生效日。'],
      risk: '原料涨价也可能压缩中下游利润。',
      observation: '交易时段已有报道，盘后又有发布；盘后发布不构成新的盘中催化，同日行情不证明事件因果，也不判断是否已充分定价。',
      stock_clues: [{ code: '600183', name: '生益科技', reason: '覆铜板', in_watchlist: true, source_title: '覆铜板指数', source_url: null }],
      market: {
        status: 'observed',
        stocks: [{ code: '603256', name: '宏和科技', kind: 'broken', change_pct: 6.06, first_seal: '13:35:01' }],
        sectors: [],
        note: '无同口径板块数据；不使用相近行业代替。',
      },
    },
  ],
};

describe('今日重要事件', () => {
  it('事实、盘中/盘后、市场观察和模型线索分开显示', () => {
    render(<MemoryRouter><ImportantEvents events={sample} asOf="2026-12-02" /></MemoryRouter>);

    expect(screen.getByText('今日重要事件')).toBeInTheDocument();
    expect(screen.getAllByText(/中国特种化工集团/).length).toBeGreaterThan(0);
    expect(screen.getByText('已发布')).toBeInTheDocument();
    expect(screen.queryByText('上市关系待核')).not.toBeInTheDocument();
    expect(screen.getByText('市场报道')).toBeInTheDocument();
    expect(screen.getAllByText('盘后发布').length).toBeGreaterThan(0);
    expect(screen.getByText('盘中 + 盘后发布')).toBeInTheDocument();
    expect(screen.getByText(/特种化工、央企重组：结构性偏利好/)).toBeInTheDocument();
    expect(screen.getByText(/电子布、电子级玻纤偏利好；覆铜板、PCB偏利空/)).toBeInTheDocument();
    expect(screen.getByText(/盘后发布：不用于解释当天涨跌/)).toBeInTheDocument();
    expect(screen.getByText(/盘后发布不构成新的盘中催化/)).toBeInTheDocument();
    expect(screen.getByText(/待核标的 宏和科技（603256）：炸板未封住，\+6\.06%，首次封板 13:35:01/)).toBeInTheDocument();
    expect(screen.getAllByText(/暂无同口径板块数据/).length).toBeGreaterThan(0);
    expect(screen.getByText(/模型关联线索（1 只，非已确认受益股）/)).toBeInTheDocument();
  });

  it('题材热点单独展示，并明确是消息/传闻线索', () => {
    const hot = {
      ...sample.items[1],
      id: 'hot-theme-1',
      title: 'DeepSeek冲刺万亿估值、6只概念股涨停，成色几何？',
      category: '题材',
      fact_status: 'reported',
      fact_status_label: '题材传闻',
      direction: {
        ...sample.items[1].direction!,
        verdict: '短线题材偏利好（待核）',
        summary: 'DeepSeek概念、算力、大模型：短线题材偏利好（待核）；暂无直接利空',
      },
      impact: '同题材在 5 只个股快讯中出现，这类消息即使未最终证实，也可能被短线资金借题发挥。',
      stock_clues: [{
        code: '000818', name: '航锦科技', reason: '同日出现该题材快讯',
        in_watchlist: false, source_title: 'DeepSeek冲刺万亿估值', source_url: null,
      }],
      market: { status: 'missing', stocks: [], sectors: [], note: '暂无同口径板块数据' },
    };
    render(
      <MemoryRouter>
        <ImportantEvents
          events={{ ...sample, hot_themes: [hot], hot_theme_note: '同题材个股快讯聚合；只作炒作线索。' }}
          asOf="2026-12-02"
        />
      </MemoryRouter>,
    );

    expect(screen.getByText('题材热点（消息驱动，待核）')).toBeInTheDocument();
    expect(screen.getByText(/DeepSeek冲刺万亿估值/)).toBeInTheDocument();
    expect(screen.getByText('题材传闻')).toBeInTheDocument();
    expect(screen.getByText(/借题发挥/)).toBeInTheDocument();
    expect(screen.getByText(/航锦科技（000818）/)).toBeInTheDocument();
  });

  it('07:49 的盘前消息不会被标成盘中', () => {
    const pre = {
      ...sample.items[1],
      id: 'pre-market',
      first_published_at: '2026-12-03 07:49:00',
      after_close: false,
      has_pre_market: true,
      has_intraday: false,
      has_after_close: false,
      observation: '盘前发布：不用于解释当天已发生的涨跌，等待开盘后验证。',
      sources: [{ title: '盘前教育政策', published_at: '2026-12-03 07:49:00', source_label: '东财快讯', after_close: false, session: '盘前发布', url: null }],
    };
    render(<MemoryRouter><ImportantEvents events={{ ...sample, items: [pre] }} asOf="2026-12-03" /></MemoryRouter>);

    expect(screen.getAllByText('盘前发布').length).toBeGreaterThan(0);
    expect(screen.queryByText('交易时段')).not.toBeInTheDocument();
    expect(screen.getByText(/盘前信息不用于解释当天已发生的涨跌|盘前发布：不用于解释/)).toBeInTheDocument();
  });

  it('缺当日数据时写“未覆盖”，不写成“今日无大事”', () => {
    render(<MemoryRouter><ImportantEvents events={{ ...sample, status: 'pending', items: [], coverage: [] }} asOf="2026-12-02" /></MemoryRouter>);

    expect(screen.getByText(/当日事件数据未覆盖/)).toBeInTheDocument();
    expect(screen.queryByText(/今日无大事/)).not.toBeInTheDocument();
  });
});
