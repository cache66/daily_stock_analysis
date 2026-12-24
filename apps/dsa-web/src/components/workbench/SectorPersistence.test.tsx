import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import type { WorkbenchSectorDetail, WorkbenchSectorPersistence } from '../../api/workbench';
import { SectorPersistence } from './SectorPersistence';

const { getSectorDetail } = vi.hoisted(() => ({ getSectorDetail: vi.fn() }));

vi.mock('../../api/workbench', () => ({
  workbenchApi: { getSectorDetail },
}));

afterEach(cleanup);

const section: WorkbenchSectorPersistence = {
  status: 'ok',
  as_of: '2026-12-24',
  window_days: [3, 5, 10, 20],
  industries: [
    {
      name: '自动化设备',
      status: '持续强',
      persistence_score: 90,
      windows: {},
      latest: { leader: '雷赛智能' },
      stock_count: 4,
    },
  ],
  concepts: [
    {
      name: '机器人概念',
      status: '持续活跃',
      persistence_score: 107.3,
      windows: {},
      latest: { date: '2026-12-24', heat: 11 },
      stocks: [{ code: '000795', name: '英洛华', days: 2, ret5: 32.09 }],
      stock_count: 14,
      catalysts: ['机器人量产链'],
    },
  ],
  limitations: [],
};

const bars: Array<[number, number, number, number]> = Array.from({ length: 30 }, (_, index) => [
  10 + index * 0.1,
  10.5 + index * 0.1,
  9.8 + index * 0.1,
  10.2 + index * 0.1,
]);

const conceptDetail: WorkbenchSectorDetail = {
  status: 'ok',
  kind: 'concept',
  name: '机器人概念',
  as_of: '2026-12-24',
  board: {
    name: '机器人概念',
    status: '持续活跃',
    persistence_score: 107.3,
    windows: { '10': { strong_days: 10, days: 10 } },
    catalysts: ['机器人量产链'],
  },
  candidate_count: 38,
  stock_count: 1,
  stocks: [
    {
      code: '000795',
      name: '英洛华',
      days: 2,
      hot_days: 2,
      best_rank: 6,
      change_pct: 5.25,
      ret3: 27.34,
      ret5: 32.09,
      ret10: 36.15,
      ret20: 46.28,
      strength_score: 45.32,
      latest_date: '2026-12-24',
      close: 12.34,
      tags: ['走强', '业绩强', '热榜'],
      earnings: {
        report_date: '2026-09-30',
        revenue_yoy: 35.2,
        profit_yoy: 44.7,
        roe: 9.9,
        tag: '业绩强',
      },
      kline: bars,
    },
  ],
  limitations: ['概念候选来自近 20 个交易日热榜热门股的概念标签'],
};

beforeEach(() => {
  getSectorDetail.mockReset();
  getSectorDetail.mockResolvedValue(conceptDetail);
});

describe('持续强板块 · 点击板块进入个股详情', () => {
  it('概念表不再内联展示代表股，点击后展示更多信息与 30 日 K 线', async () => {
    render(
      <MemoryRouter>
        <SectorPersistence section={section} asOf="2026-12-24" />
      </MemoryRouter>,
    );

    expect(screen.queryByText('英洛华')).toBeNull();
    const button = screen.getByRole('button', { name: /查看 14 只/ });
    fireEvent.click(button);

    const detail = await screen.findByRole('region', { name: '概念板块详情' });
    expect(detail).toBeTruthy();
    expect(getSectorDetail).toHaveBeenCalledWith('concept', '机器人概念', '2026-12-24');
    expect(screen.getByText('英洛华')).toBeTruthy();
    expect(screen.getByText(/近 30 日 K（30 根）/)).toBeTruthy();
    expect(screen.getAllByTestId('sector-stock-kline')).toHaveLength(1);
    expect(screen.getByText(/营收同比 \+35.2%/)).toBeTruthy();
    expect(screen.getByText(/热榜 2 天 · 最高 #6/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /返回板块列表/ }));
    expect(await screen.findByText('热榜概念 · 多日活跃')).toBeTruthy();
    expect(screen.queryByRole('region', { name: '概念板块详情' })).toBeNull();
  });

  it('行业行点击进入行业详情', async () => {
    getSectorDetail.mockResolvedValue({
      ...conceptDetail,
      kind: 'industry',
      name: '自动化设备',
      stocks: [
        {
          code: '002979',
          name: '雷赛智能',
          days: 3,
          limit_up_days: 3,
          boards: 2,
          change_pct: 3.2,
          ret3: 7.02,
          ret5: 9.75,
          strength_score: 26.1,
          tags: ['走强', '业绩强'],
          kline: bars,
        },
      ],
    });
    render(
      <MemoryRouter>
        <SectorPersistence section={section} asOf="2026-12-24" />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole('button', { name: '查看个股 →' }));
    expect(await screen.findByRole('region', { name: '行业板块详情' })).toBeTruthy();
    expect(getSectorDetail).toHaveBeenCalledWith('industry', '自动化设备', '2026-12-24');
    expect(await screen.findByText('雷赛智能')).toBeTruthy();
    expect(screen.getByText(/近 20 日涨停 3 天/)).toBeTruthy();
  });
});
