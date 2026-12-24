import { useState } from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { TrackReviewTarget, WorkbenchHome, WorkbenchMethodDetail, WorkbenchTriggerItem } from '../../api/workbench';

const api = vi.hoisted(() => ({
  getHome: vi.fn(), refreshHotBoard: vi.fn(), refreshStockNews: vi.fn(), refreshStockEvents: vi.fn(), stockNewsAi: vi.fn(), reviewTrack: vi.fn(), undoTrackReview: vi.fn(),
  getMethods: vi.fn(), getMethod: vi.fn(), getProfile: vi.fn(), getKline: vi.fn(), getLongtermHypotheses: vi.fn(),
}));
const historyApiMock = vi.hoisted(() => ({ getList: vi.fn(), getDetail: vi.fn(), getMarkdown: vi.fn() }));
const analysisApiMock = vi.hoisted(() => ({ analyzeAsync: vi.fn(), getStatus: vi.fn() }));
const chartMock = vi.hoisted(() => ({ createChart: vi.fn() }));

vi.mock('../../api/workbench', () => ({ workbenchApi: api, REVIEW_DELAY_DAYS: 7 }));
vi.mock('../../api/history', () => ({ historyApi: historyApiMock }));
vi.mock('../../api/analysis', () => ({
  analysisApi: analysisApiMock,
  DuplicateTaskError: class DuplicateTaskError extends Error {
    stockCode: string;
    existingTaskId: string;
    constructor(stockCode: string, existingTaskId: string, message?: string) {
      super(message || '股票正在分析中');
      this.name = 'DuplicateTaskError';
      this.stockCode = stockCode;
      this.existingTaskId = existingTaskId;
    }
  },
}));
vi.mock('lightweight-charts', () => ({
  createChart: chartMock.createChart,
  CandlestickSeries: 'CandlestickSeries',
  HistogramSeries: 'HistogramSeries',
  LineSeries: 'LineSeries',
  ColorType: { Solid: 'solid' },
  CrosshairMode: { Normal: 0 },
  LineStyle: { Dashed: 2 },
}));

function mockChartApi() {
  const series = () => ({ setData: vi.fn(), priceScale: () => ({ applyOptions: vi.fn() }) });
  return {
    addSeries: vi.fn(series),
    panes: () => [{ setHeight: vi.fn() }],
    timeScale: () => ({ setVisibleLogicalRange: vi.fn() }),
    subscribeCrosshairMove: vi.fn(),
    unsubscribeCrosshairMove: vi.fn(),
    remove: vi.fn(),
  };
}

import WorkbenchPage from '../WorkbenchPage';
import WorkbenchResearchPage from '../WorkbenchResearchPage';
import ShortlinePage from '../ShortlinePage';
import StockProfilePage from '../StockProfilePage';
import { useTrackReviewActions } from '../../hooks/useTrackReviewActions';
import { TrackReviewActions, TrackReviewFeedback } from '../../components/workbench/TrackReviewActions';

const track: TrackReviewTarget = {
  track_id: 'orphan-1', hypothesis_key: 'earnings_improve', status: 'pending', revision: 3,
};

function home(): WorkbenchHome {
  return {
    as_of: '2026-11-27', review_as_of: '2026-11-30', market: { status: 'pending' },
    sections: {
      market_review: {
        as_of: '2026-11-30', status: 'pending', summary: {}, ladder: [], limit_up: [], broken: [],
        industry_limit_up: [], industry_broken: [], sectors: [], limitations: [],
      },
      stock_news: { status: 'pending', reason: '还没有快讯快照', items: [] },
      shortline: [], longterm_pool: { status: 'limited', rows: [] }, hundred_day_high: { status: 'limited', rows: [] }, todos: [],
    }, intersections: [], limitations: [],
  };
}

function Location() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname}{location.search}</output>;
}

function renderPage(element: React.ReactNode, url: string, path = '*') {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <Location />
      <Routes><Route path={path} element={element} /></Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.resetAllMocks();
  sessionStorage.clear();
  api.getHome.mockResolvedValue(home());
  api.getLongtermHypotheses.mockResolvedValue({ hypotheses: [], default_review_days: 90 });
  api.reviewTrack.mockResolvedValue({ ok: true, track_id: track.track_id, action_id: 'action-1', revision: 4 });
  api.undoTrackReview.mockResolvedValue({ ok: true, revision: 5 });
  historyApiMock.getList.mockResolvedValue({ total: 0, page: 1, limit: 1, items: [] });
  historyApiMock.getDetail.mockResolvedValue(null);
  analysisApiMock.analyzeAsync.mockResolvedValue({ taskId: 'task-1', status: 'pending' });
  analysisApiMock.getStatus.mockResolvedValue({ taskId: 'task-1', status: 'completed' });
});
afterEach(cleanup);

async function openSection(title: string) {
  const summary = (await screen.findByText(title)).closest('summary')!;
  if (!summary.closest('details')!.open) fireEvent.click(summary);
  await waitFor(() => expect(summary.nextElementSibling).toBeInTheDocument());
}

describe('每日复盘优先核查', () => {
  const focus = {
    status: 'ok', as_of: '2026-11-30',
    rows: Array.from({ length: 4 }, (_, i) => ({ code: `60000${i}`, name: `聚焦样本${i}`, score: 50, reasons: ['涨停'] })),
  };

  it('只显示 AI 选中的原始依据和风险，保留双日期；聚焦池和百日新高可按需打开', async () => {
    const payload = home();
    payload.sections.focus_pool = focus;
    payload.sections.hundred_day_high = {
      status: 'ok', as_of: focus.as_of, window: 80,
      rows: [{ code: '300787', name: '海能实业', close: 14.88, day_pct: 2.1 }],
    };
    payload.sections.review_shortlist = {
      as_of: focus.as_of, mode: 'ai', candidate_count: 5,
      rows: [{ code: '000012', name: '策略样本', sources: ['strategy_picks'], evidence: ['新高'], risks: ['单策略孤证'] }],
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    expect(await screen.findByText(/AI 初筛 · 同日候选去重后 5 只，保留 1 只/)).toBeVisible();
    expect(screen.getByRole('link', { name: /策略样本/ })).toHaveAttribute('href', '/workbench/stock/000012?as_of=2026-11-27&date=2026-11-30');
    expect(screen.getByText('新高')).toBeVisible();
    expect(screen.getByText('留意：单策略孤证')).toBeVisible();
    expect(screen.queryByText(/聚焦样本/)).not.toBeInTheDocument();
    expect(screen.queryByText('海能实业')).not.toBeInTheDocument();
    await openSection('百日新高');
    expect(screen.getByText('海能实业')).toBeInTheDocument();
    expect(screen.getByText(/当日快照，不是历史验证样本/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('link', { name: /查看聚焦池/ }));
    expect(await screen.findByRole('link', { name: '聚焦样本3' })).toBeVisible();
    expect(api.getHome).toHaveBeenCalledTimes(1);
  });

  it('百日新高展示当日快照而不是历史验证样本', async () => {
    const payload = home();
    payload.sections.hundred_day_high = {
      status: 'ok', as_of: '2026-11-30', window: 80,
      rows: [{
        code: '300787', name: '海能实业', industry: '消费电子', theme: '', close: 14.88, day_pct: 2.1,
        window_high: 15.28, new_high_window: 80, market_cap_yi: 36.6, breakout_quality_score: 4,
        chart_pattern_summary: '健康慢涨型', breakout_volume_ratio: 0.85, distance_to_new_high_pct: 2.6,
        previous_hit_count: 8, latest_previous_hit_date: '2026-11-27', reason: '海能实业 创出 80 日新高',
      }],
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('百日新高');
    expect(screen.getByText('海能实业')).toBeInTheDocument();
    expect(screen.getByText('健康慢涨型')).toBeInTheDocument();
    expect(screen.getByText(/当日快照，不是历史验证样本/)).toBeInTheDocument();
    expect(screen.getByText(/此前 8 次/)).toBeInTheDocument();
    expect(screen.queryByText(/补录回溯/)).not.toBeInTheDocument();
  });

  it('AI 明确弃选时不拿规则名单补位', async () => {
    const payload = home();
    payload.sections.focus_pool = focus;
    payload.sections.review_shortlist = { as_of: focus.as_of, mode: 'ai', candidate_count: 4, rows: [] };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    expect(await screen.findByText(/本次没有需要优先核查/)).toBeVisible();
    expect(screen.queryByText(/聚焦样本/)).not.toBeInTheDocument();
  });

  it.each([false, true])('旧接口最多预览同日聚焦池前三只，过期时不沿用（stale=%s）', async (stale) => {
    const payload = home();
    payload.sections.focus_pool = { ...focus, stale };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    expect(await screen.findByText(/规则预览/)).toBeVisible();
    expect(screen.queryAllByRole('link', { name: /聚焦样本/ })).toHaveLength(stale ? 0 : 3);
  });

  it('规则预览说明选择规则，并把结构缺口写具体', async () => {
    const payload = home();
    payload.sections.focus_pool = {
      status: 'ok', as_of: '2026-11-30',
      rows: [{
        code: '600103', name: '青山纸业', score: 54.3, reasons: ['涨停'],
        in_structure: false, structure_state: 'below_ma20', excess20_pp: 12.53, dist_ma20: -0.012,
      }],
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    expect(await screen.findByText(/AI 初筛未生成时，按同日聚焦池原顺序取前 3 只/)).toBeVisible();
    expect(screen.getByText(/结构未确认：低于 MA20 1.2%/)).toBeVisible();
    await openSection('⑥ 聚焦池');
    expect(screen.getAllByText(/低于MA20 1.2%/).length).toBeGreaterThan(0);
  });

  it('聚焦池降级时仍展示名单并提示缺失维度', async () => {
    const payload = home();
    payload.sections.focus_pool = {
      status: 'degraded', as_of: '2026-11-30', degraded: ['lhb', 'limit_up'],
      rows: [{ code: '600007', name: '降级样本', score: 20.5, reasons: ['人气榜第 1'] }],
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('⑥ 聚焦池');
    expect(screen.getAllByText('降级样本').length).toBeGreaterThan(0);
    expect(screen.getByText(/缺 龙虎榜、涨停池/)).toBeVisible();
  });
});

describe('③ 炸板', () => {
  it('展示封板成交额、全天占比和封板大单买，不把炸板回落成交当主值', async () => {
    const payload = home();
    payload.sections.market_review = {
      as_of: '2026-12-16', status: 'ok', summary: { limit_up: 32, broken: 1 },
      ladder: [], limit_up: [], industry_limit_up: [], industry_broken: [], sectors: [], limitations: [],
      broken: [{
        code: '600280', name: '中央商场', change_pct: 6.62, price: 3.38, limit_price: 3.49,
        amount: 757623072, turnover: 19.66, float_mv: 3.81e9, break_count: 2, first_seal: '09:31:35',
        industry: '一般零售',
        break_window: {
          status: 'ok', method: 'tick_tx', break_time: '09:35:05',
          moment_amount: 24019395, moment_ratio: 0.0317,
          open_amount: 312826919, open_ratio: 0.4127,
          seal_trade_amount: 295828626, seal_trade_ratio: 0.3902,
          seal_buy_amount: 45340000, seal_sell_amount: 250488626,
          seal_big_buy_amount: 45340000, seal_big_sell_amount: 243370000,
        },
      }],
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('③ 炸板');
    expect(await screen.findByText('封板成交额')).toBeVisible();
    expect(screen.getByText('封板大单买')).toBeVisible();
    const row = screen.getByRole('link', { name: '600280' }).closest('tr')!;
    expect(row).toHaveTextContent('2.96亿');
    expect(row).toHaveTextContent('39.0%');
    expect(row).toHaveTextContent('4534万');
    expect(row).not.toHaveTextContent('3.13亿');
    expect(row.querySelector('[title*="封板成交额 2.96亿"]')).toBeTruthy();
  });

  it('炸板后跟踪摘要与入口并入 ③ 炸板，不再单独占分区', async () => {
    const payload = home();
    payload.sections.market_review!.status = 'ok';
    payload.sections.broken_followup_brief = {
      status: 'ok', as_of: '2026-11-30', window_days: 5,
      summary: { events: 12, watching: 3, triggered: 4, expired: 5 },
    };
    payload.sections.recent_breaks = {
      status: 'ok', as_of: '2026-11-30', window_days: 10, limit_up_total: 20,
      matched: 2, ratio_pct: 10,
      rows: [{ code: '600280', name: '中央商场', break_date: '2026-11-28', break_count: 1, days_since_break: 1, ret_from_break_pct: 3.2 }],
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    expect(await screen.findByText(/跟踪观察中 3 只/)).toBeVisible();
    expect(screen.queryByText('⑤ 炸板后跟踪')).not.toBeInTheDocument();
    await openSection('③ 炸板');
    expect(await screen.findByText('炸板后跟踪')).toBeVisible();
    expect(screen.getByText(/炸板事件/)).toHaveTextContent('12');
    expect(screen.getByText(/中央商场/)).toBeVisible();
    expect(screen.getByRole('link', { name: /打开炸板后跟踪/ })).toHaveAttribute(
      'href', '/workbench/broken-followup?date=2026-11-30',
    );
  });
});

describe('② 板块已移除与 ④ 行业涨停家数', () => {
  it('④ 行业家数用完整行业计数，不再渲染 ② 板块卡', async () => {
    const payload = home();
    payload.sections.market_review = {
      ...payload.sections.market_review!,
      status: 'ok',
      as_of: '2026-11-30',
      industry_limit_up: [{ industry: '汽车零部', count: 2, share: 1 }],
      sector_counts: {
        汽车零部: { limit_up: 2, broken: 0 },
        电子化学: { limit_up: 1, broken: 0 },
        专用设备: { limit_up: 0, broken: 2 },
      },
      limit_up: [{ code: '002584', name: '西陇科学', industry: '电子化学' }],
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench?date=2026-11-30');
    expect(await screen.findByText(/① 2026-11-30 市场怎么走/)).toBeVisible();
    expect(screen.queryByText('② 板块')).not.toBeInTheDocument();
    await openSection('④ 涨停');
    const row = screen.getByRole('link', { name: '002584' }).closest('tr')!;
    expect(row).toHaveTextContent('电子化学');
    expect(row).toHaveTextContent('· 1 家涨停');
  });
});

describe('名单重叠票标签', () => {
  it('在四张名单行内标出其它名单，不重复铺开完整信息', async () => {
    const payload = home();
    const code = '600519';
    payload.sections.focus_pool = {
      status: 'ok', as_of: '2026-11-30',
      rows: [{ code, name: '重叠样本', score: 80, reasons: ['涨停'], change_pct: 2 }],
    };
    payload.sections.strong_watch = {
      status: 'ok', as_of: '2026-11-30',
      rows: [{ code, name: '重叠样本', ret5: 12 }],
      leader_rows: [],
    };
    payload.sections.slow_climb = {
      status: 'ok', as_of: '2026-11-30', counts: { total: 1 },
      rows: [{ code, name: '重叠样本', grade: 'A', grade_label: '业绩增长', is_slow_climb: true }],
    };
    payload.sections.hundred_day_high = {
      status: 'ok', as_of: '2026-11-30', window: 80,
      rows: [{ code, name: '重叠样本', day_pct: 2.1 }],
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');

    await openSection('百日新高');
    const hundred = document.getElementById('hundred-day-high')!;
    expect(within(hundred).getByText('也在聚焦池')).toBeVisible();
    expect(within(hundred).getByText('也在强势观察')).toBeVisible();
    expect(within(hundred).getByText('也在小涨池')).toBeVisible();

    await openSection('⑥ 聚焦池');
    const focus = document.getElementById('focus-pool')!;
    expect(within(focus).getAllByText('也在强势观察').length).toBeGreaterThan(0);
    expect(within(focus).getAllByText('也在小涨池').length).toBeGreaterThan(0);
    expect(within(focus).getAllByText('也在百日新高').length).toBeGreaterThan(0);

    await openSection('⑧ 强势观察');
    const strong = document.getElementById('strong-watch')!;
    expect(within(strong).getByText('也在聚焦池')).toBeVisible();
    expect(within(strong).getByText('也在小涨池')).toBeVisible();
    expect(within(strong).getByText('也在百日新高')).toBeVisible();

    await openSection('小涨连绵 · 逆势慢牛');
    const slow = document.getElementById('slow-climb')!;
    expect(within(slow).getByText('也在聚焦池')).toBeVisible();
    expect(within(slow).getByText('也在强势观察')).toBeVisible();
    expect(within(slow).getByText('也在百日新高')).toBeVisible();
  });
});

describe('⑩ 今日触发扫描', () => {
  it('显示同段跌幅、交易日、跌速和首尾，前五只沿用扫描顺序，展开可读完整理由', async () => {
    const payload = home();
    const move = { start_date: '2026-11-23', end_date: '2026-11-25', trading_days: 2, change_pct: -22, pct_per_day: -11 };
    const rows: WorkbenchTriggerItem[] = Array.from({ length: 6 }, (_, i) => ({
      code: String(600106 - i), board: 'main', move, drop_pct: -18, why: `触发证据 ${i + 1}`,
    }));
    rows[0] = {
      ...rows[0],
      peak_date: '2026-11-23',
      peak_age_days: 2,
      today_pct: -3.5,
      why: '触发证据 1 · 反弹失败：12-09 低点 → 12-10 反弹 +10.01% 后，次一交易日 -7.67%',
      rebound_flags: ['failed_rebound', 'small_yang_repair'],
      rebound_note: '反弹失败：12-09 低点 → 12-10 反弹 +10.01% 后，次一交易日 -7.67%；小阳修复：连续 3 日收红',
      spark_bars: [[10, 11, 9.5, 10.5], [10.5, 12, 10.2, 11.5], [11.5, 11.8, 10.1, 10.4]],
    };
    payload.sections.trigger_scan = { status: 'ok', as_of: '2026-11-27', counts: { sharp_drop: 12 }, items: { sharp_drop: rows } };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('⑩ 今日触发扫描');
    expect(await screen.findByText(/短期急跌榜 · 当前平均日跌幅多的靠前/)).toBeInTheDocument();
    const row = screen.getByRole('link', { name: '600106' }).closest('li')!;
    const summary = row.querySelector('summary')!;
    expect(row).toHaveTextContent('反弹失败');
    expect(row).toHaveTextContent('小阳修复');
    expect(screen.getByTestId('candle-spark')).toBeInTheDocument();
    expect(summary).toHaveTextContent('-18.00% / 2 个交易日 · 平均日跌幅 9.00%/日');
    expect(summary).toHaveTextContent('今日 -3.50%');
    expect(summary).toHaveTextContent('局部高点 → 扫描日：2026-11-23 至 2026-11-27');
    expect(row.querySelector('details')).not.toHaveAttribute('open');
    fireEvent.click(summary);
    expect(row.querySelector('details')).toHaveAttribute('open');
    expect(screen.getByText(/触发证据 1/)).toBeVisible();
    expect(screen.getByText(/反弹失败：12-09/)).toBeVisible();
    expect(screen.queryByRole('link', { name: '600101' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    expect(screen.getByRole('link', { name: '600101' })).toBeVisible();
    expect(screen.getByText(/有效 6 只 · 扫描命中 12 只/)).toBeVisible();
  });

  it('横盘区分净涨跌、振幅和命中总数；小涨连绵已移出触发扫描', async () => {
    const payload = home();
    payload.sections.trigger_scan = { status: 'ok', counts: { stall: 30, slow_climb: 1 }, items: {
      stall: [{ code: '600111', board: 'main', range_pct: 4, move: {
        start_date: '2026-11-16', end_date: '2026-11-27', trading_days: 9, change_pct: 1, pct_per_day: 0.11,
      } }],
      slow_climb: [{ code: '600112', board: 'main', why: '旧版观察理由', stage: 'mid', grade: 'B' }],
    } };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('⑩ 今日触发扫描');
    const stall = await screen.findByText(/横盘跌不动 · 当日涨停、异动优先 · 命中 30 只，名单保留 1 只/);
    expect(stall.closest('details')).not.toHaveAttribute('open');
    const link = screen.getByRole('link', { name: '横盘跌不动 30' });
    expect(link).toHaveAttribute('href', '#trigger-stall');
    fireEvent.click(link);
    expect(stall.closest('details')).toHaveAttribute('open');
    expect(screen.getByRole('link', { name: '600111' }).closest('li')).toHaveTextContent('+1.00% / 9 个交易日 · 振幅 4.00%');
    expect(screen.queryByText('小涨连绵 · 按历史快照原序')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: '600112' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /小涨连绵/ })).not.toBeInTheDocument();
  });

  it('分类导航只显示当日有命中的分组', async () => {
    const payload = home();
    payload.sections.trigger_scan = {
      status: 'ok', as_of: '2026-11-30', counts: { sharp_drop: 2, slide_stall: 0 },
      items: {
        sharp_drop: [{ code: '600106', board: 'main', move: {
          start_date: '2026-11-23', end_date: '2026-11-25', trading_days: 2, change_pct: -22, pct_per_day: -11,
        }, drop_pct: -18 }],
        slide_stall: [],
      },
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('⑩ 今日触发扫描');
    const nav = await screen.findByRole('navigation', { name: '跳到触发分类' });
    expect(within(nav).getByRole('link', { name: '短期急跌榜 2' })).toBeInTheDocument();
    expect(within(nav).queryByText(/深跌后跌不动/)).not.toBeInTheDocument();
    expect(within(nav).queryByText(/横盘跌不动/)).not.toBeInTheDocument();
    expect(within(nav).queryByText(/走强待确认/)).not.toBeInTheDocument();
  });
});

describe('小涨连绵 · 逆势慢牛合并', () => {
  function mergedPayload(): WorkbenchHome {
    const payload = home();
    payload.sections.slow_climb = {
      status: 'ok',
      as_of: '2026-11-30',
      counts: {
        total: 3, slow_climb: 3, moat: 1, both: 1, qualified: 2,
        grade_a: 2, grade_b: 0, grade_c: 0, grade_d: 1,
      },
      market: { label: '偏弱', hs300_ret20_pct: -0.66 },
      rows: [
        {
          code: '600201', name: '无业绩样本', industry: '专用设备',
          sources: ['slow_climb'], is_slow_climb: true, is_moat: false,
          grade: 'D', grade_label: '不进入主榜', grade_tone: 'muted',
          business: { qualified: false, reasons: ['最新报告期净利润为负'] },
          financial: { report_period: '2026Q3', revenue_yoy_pct: -5, net_profit_yoy_pct: -20, roe_pct: 3 },
          price: { day_chg_pct: -1.5, win_rate_pct: 55, down_days: 33, win_days: 18, max_dd60_pct: -20, vol60_pct: 40 },
          slow: {
            chg20_pct: 12, up_day_ratio: 0.6, max_pullback_pct: -5, recovery_days: 2,
            stage: 'mid', slow_grade: 'A', nmc_yi: 80, why: '无业绩样本 20 日 12%',
            move: { start_date: '2026-11-03', end_date: '2026-11-30', trading_days: 20, change_pct: 12, pct_per_day: 0.6 },
          },
        },
        {
          code: '600202', name: '有业绩样本', industry: '专用设备',
          sources: ['slow_climb'], is_slow_climb: true, is_moat: false,
          grade: 'A', grade_label: '业绩增长', grade_tone: 'success',
          business: { qualified: true, reasons: [] },
          financial: { report_period: '2026Q3', revenue_yoy_pct: 20, net_profit_yoy_pct: 50, roe_pct: 15 },
          price: { day_chg_pct: 2.4, win_rate_pct: 80, down_days: 33, win_days: 26, max_dd60_pct: -6, vol60_pct: 28 },
          slow: {
            chg20_pct: 10, up_day_ratio: 0.65, max_pullback_pct: -4, recovery_days: 1,
            stage: 'early', slow_grade: 'A', nmc_yi: 90, why: '有业绩样本 20 日 10%',
          },
        },
        {
          code: '600203', name: '双重重合样本', industry: '医药商业',
          sources: ['slow_climb', 'moat'], is_slow_climb: true, is_moat: true,
          moat_main: true, moat_status: '持续入选', moat_streak: 5,
          grade: 'A', grade_label: '业绩增长', grade_tone: 'success',
          business: { qualified: true, reasons: [] },
          financial: { report_period: '2026Q3', revenue_yoy_pct: 5, net_profit_yoy_pct: 15, roe_pct: 10 },
          price: { day_chg_pct: 5, win_rate_pct: 85, down_days: 33, win_days: 28, max_dd60_pct: -6, vol60_pct: 25 },
          slow: { chg20_pct: 40, stage: 'extended', slow_grade: 'B', why: '双重重合样本 20 日 40%' },
        },
      ],
      limitations: [],
    };
    return payload;
  }

  function rowCodes(): string[] {
    return screen.getAllByRole('link', { name: /^60020[123]$/ }).map((item) => item.textContent || '');
  }

  it('合并两个来源、默认业绩合格在前，并展示业绩与防守指标', async () => {
    api.getHome.mockResolvedValue(mergedPayload());
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('小涨连绵 · 逆势慢牛');
    expect(screen.getByText(/合并 3 只/)).toBeVisible();
    expect(screen.getByText(/双重重合 1/)).toBeVisible();
    expect(screen.getByText(/有业绩 2/)).toBeVisible();
    expect(rowCodes()).toEqual(['600202', '600203', '600201']);
    const bothRow = screen.getByRole('link', { name: '600203' }).closest('li')!;
    expect(within(bothRow).getByText('双重重合')).toBeInTheDocument();
    expect(within(bothRow).getByText('持续入选')).toBeInTheDocument();
    expect(within(bothRow).getAllByText('高位').length).toBeGreaterThan(0);
    expect(screen.getAllByText(/业绩 A · 业绩增长/).length).toBeGreaterThanOrEqual(2);
    const growthRow = screen.getByRole('link', { name: '600202' }).closest('li')!;
    expect(growthRow).toHaveTextContent('净利同比 +50.00%');
    expect(growthRow).toHaveTextContent('ROE 15.00%');
    expect(growthRow).toHaveTextContent('抗跌率');
    expect(growthRow).toHaveTextContent('80.0%');
    expect(within(growthRow).getByText('+50.00%')).not.toHaveClass('text-rose-600');
    expect(screen.queryByText('详情与口径')).not.toBeInTheDocument();
    expect(screen.queryByText(/财报公告日/)).not.toBeInTheDocument();
    expect(screen.queryByText('弱市防守 · 逆势慢牛')).not.toBeInTheDocument();
  });

  it('支持按业绩指标、涨幅、回撤排序与只看有业绩/双重重合', async () => {
    api.getHome.mockResolvedValue(mergedPayload());
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('小涨连绵 · 逆势慢牛');
    fireEvent.change(screen.getByLabelText('排序方式'), { target: { value: 'day_chg' } });
    await waitFor(() => expect(rowCodes()).toEqual(['600203', '600202', '600201']));
    expect(screen.getByRole('link', { name: '600202' }).closest('li')!).toHaveTextContent('今日 +2.40%');
    fireEvent.change(screen.getByLabelText('排序方式'), { target: { value: 'win_rate' } });
    await waitFor(() => expect(rowCodes()).toEqual(['600203', '600202', '600201']));
    fireEvent.change(screen.getByLabelText('排序方式'), { target: { value: 'drawdown' } });
    await waitFor(() => expect(rowCodes()).toEqual(['600202', '600203', '600201']));
    fireEvent.change(screen.getByLabelText('排序方式'), { target: { value: 'chg20' } });
    await waitFor(() => expect(rowCodes()).toEqual(['600203', '600201', '600202']));
    fireEvent.change(screen.getByLabelText('排序方式'), { target: { value: 'profit_yoy' } });
    await waitFor(() => expect(rowCodes()).toEqual(['600202', '600203', '600201']));
    fireEvent.change(screen.getByLabelText('筛选范围'), { target: { value: 'qualified' } });
    await waitFor(() => expect(rowCodes()).toEqual(['600202', '600203']));
    expect(screen.queryByRole('link', { name: '600201' })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('筛选范围'), { target: { value: 'both' } });
    await waitFor(() => expect(rowCodes()).toEqual(['600203']));
    fireEvent.change(screen.getByLabelText('筛选范围'), { target: { value: 'all' } });
    const noEarningsRow = screen.getByRole('link', { name: '600201' }).closest('li')!;
    expect(await within(noEarningsRow).findByText(/业绩未通过：最新报告期净利润为负/)).toBeVisible();
  });

  it('长名单用分页而不是展开整页', async () => {
    const payload = mergedPayload();
    const base = payload.sections.slow_climb!.rows[1];
    payload.sections.slow_climb = {
      ...payload.sections.slow_climb!,
      counts: { ...payload.sections.slow_climb!.counts, total: 21, qualified: 21 },
      rows: Array.from({ length: 21 }, (_, index) => ({
        ...base,
        code: `6003${String(index).padStart(2, '0')}`,
        name: `分页样本${index + 1}`,
      })),
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('小涨连绵 · 逆势慢牛');
    expect(screen.getByText('第 1 / 2 页 · 共 21 只')).toBeVisible();
    expect(screen.getByRole('link', { name: '600300' })).toBeVisible();
    expect(screen.queryByRole('link', { name: '600320' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    expect(screen.getByText('第 2 / 2 页 · 共 21 只')).toBeVisible();
    expect(screen.getByRole('link', { name: '600320' })).toBeVisible();
  });
});

describe('个股快讯采集事件与风险传播', () => {
  function eventPayload(): WorkbenchHome {
    const payload = home();
    payload.sections.stock_news = {
      status: 'ok', items: [], market_total: 100, matched: 0,
      collected_scanned: 808, collected_status: 'ok',
      collected_counts: { risk_critical: 1, order_big: 1, catalyst: 1 },
      risk_codes: {
        '603578': { code: '603578', name: '三星新材', level: 'critical', label: '立案/被抓', title: '603578，被证监会立案调查！', date: '2026-11-03' },
      },
      collected_events: [
        {
          event_id: 'evt-risk', code: '603578', name: '三星新材', date: '2026-12-18',
          title: '603578，被证监会立案调查！', source: '证券时报',
          event_type: 'risk_critical', event_label: '立案/被抓', polarity: '超级利空',
          risk_level: 'critical', confidence: 'high',
          analysis: '超级利空（硬风险）：立案/被抓属于公司治理/合规重大风险，后续即使其它策略选到也要先按问题股处理、标红提示。',
        },
        {
          event_id: 'evt-catalyst', code: '002364', name: '中恒电气', date: '2026-12-15',
          title: '中恒电气：宁德时代拟增资控股股东，需完成反垄断审查，推进中尚存不确定性', source: '同花顺直播',
          event_type: 'catalyst', event_label: '增资/战投', polarity: '待验证',
          catalyst_stage: '推进中', confidence: 'low',
          analysis: '利好催化（增资/战投，推进中）：增资对象是控股股东/股东层面，需核对资金或资产是否真正落到上市公司；同时看金额、交易对手、审批/反垄断审查和生效时间。',
        },
        {
          event_id: 'evt-order', code: '000810', name: '创维数字', date: '2026-12-16',
          title: '创维数字：子公司签订2.04亿元产业园代建合同', source: '财联社',
          event_type: 'order_big', event_label: '重大订单', polarity: '利好',
          order_amount_yi: 2.04, confidence: 'medium',
          analysis: '重大订单：披露金额约 2.04 亿元。是否能提升业绩要看金额占最近一年营收比例、毛利率、是否关联交易/已生效、交付周期与回款。',
        },
      ],
      event_ai: { status: 'idle', eligible: 2, covered: 0 },
      collected_limitations: ['个股快讯事件来自本地采集的个股新闻快照'],
    };
    payload.sections.slow_climb = {
      status: 'ok', as_of: '2026-11-30', counts: { total: 1, slow_climb: 1, moat: 0, both: 0, qualified: 1 },
      rows: [{
        code: '603578', name: '三星新材', grade: 'A', grade_label: '业绩增长',
        business: { qualified: true, reasons: [] }, financial: { report_period: '2026Q3', net_profit_yoy_pct: 10, roe_pct: 12 },
        is_slow_climb: true, is_moat: false, sources: ['slow_climb'],
        slow: { chg20_pct: 8, stage: 'early', slow_grade: 'A', up_day_ratio: 0.6 },
      }],
    };
    return payload;
  }

  it('展示采集到的立案/订单事件，并把 critical 风险传播到其它策略列表', async () => {
    api.getHome.mockResolvedValue(eventPayload());
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('个股快讯');
    expect(screen.getByText('采集股票事件')).toBeVisible();
    expect(screen.getByText(/采集 808 只 · 事件 3 条/)).toBeVisible();
    expect(screen.queryByText(/重大风险票/)).not.toBeInTheDocument();
    expect(screen.getByText('立案/被抓')).toBeVisible();
    expect(screen.getByText(/规则：超级利空（硬风险）/)).toBeVisible();
    expect(screen.getByText(/规则：重大订单：披露金额约 2\.04 亿元/)).toBeVisible();
    expect(screen.getByText('增资/战投')).toBeVisible();
    expect(screen.getByText('推进中')).toBeVisible();
    expect(screen.getByText(/增资对象是控股股东/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '利好催化 1' }));
    expect(screen.queryByText('603578，被证监会立案调查！')).not.toBeInTheDocument();
    expect(screen.queryByText('创维数字：子公司签订2.04亿元产业园代建合同')).not.toBeInTheDocument();
    expect(screen.getByText('中恒电气：宁德时代拟增资控股股东，需完成反垄断审查，推进中尚存不确定性')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '订单大单 1' }));
    expect(screen.getByText('创维数字：子公司签订2.04亿元产业园代建合同')).toBeVisible();
    expect(screen.queryByText('中恒电气：宁德时代拟增资控股股东，需完成反垄断审查，推进中尚存不确定性')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '重大风险 1' }));
    expect(screen.getByText('603578，被证监会立案调查！')).toBeVisible();
    await openSection('小涨连绵 · 逆势慢牛');
    const riskyRow = screen.getByRole('link', { name: '603578' }).closest('li')!;
    expect(within(riskyRow).getByText('风险：立案/被抓')).toBeVisible();
  });

  it('不再单列重大风险票摘要，事件列表剔除 ST', async () => {
    const payload = eventPayload();
    const stockNews = payload.sections.stock_news!;
    stockNews.risk_codes = {
      '603578': { code: '603578', name: '三星新材', level: 'critical', label: '立案/被抓', title: '三星新材被立案', date: '2026-11-03' },
      '300027': { code: '300027', name: 'ST华谊', level: 'critical', label: '立案/被抓', title: 'ST华谊被立案', date: '2026-12-17' },
    };
    stockNews.collected_events = [
      ...(stockNews.collected_events ?? []),
      {
        event_id: 'evt-st', code: '300027', name: 'ST华谊', date: '2026-12-17',
        title: 'ST华谊：被证监会立案调查', event_type: 'risk_critical',
        event_label: '立案/被抓', polarity: '超级利空',
      },
    ];
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('个股快讯');
    expect(await screen.findByText('采集股票事件')).toBeVisible();
    expect(screen.queryByText(/重大风险票/)).not.toBeInTheDocument();
    expect(screen.queryByText(/ST华谊/)).not.toBeInTheDocument();
    expect(screen.getByText('603578，被证监会立案调查！')).toBeVisible();
  });

  it('展示风险解除、合并条数和同票多空并存提示', async () => {
    const payload = eventPayload();
    const stockNews = payload.sections.stock_news!;
    stockNews.collected_events = [
      ...(stockNews.collected_events ?? []).map((event) => (
        event.event_id === 'evt-order' ? { ...event, merged_count: 2, merged_dates: ['2026-12-14', '2026-12-16'] } : event
      )),
      {
        event_id: 'evt-resolved', code: '002369', name: '卓翼科技', date: '2026-12-15',
        title: '卓翼科技子公司288万元被冻结资金已解除', source: '财中社',
        event_type: 'risk_resolved', event_label: '风险解除', polarity: '利好',
        analysis: '风险解除：相关冻结资金已解除。',
      },
      {
        event_id: 'evt-conflict-risk', code: '600001', name: '冲突样本', date: '2026-12-15',
        title: '冲突样本被立案调查', source: '媒体',
        event_type: 'risk_critical', event_label: '立案/被抓', polarity: '超级利空',
      },
      {
        event_id: 'evt-conflict-order', code: '600001', name: '冲突样本', date: '2026-12-16',
        title: '冲突样本签署2亿元订单', source: '媒体',
        event_type: 'order_big', event_label: '重大订单', polarity: '待验证', order_amount_yi: 2,
      },
    ];
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('个股快讯');
    expect(await screen.findByText('卓翼科技子公司288万元被冻结资金已解除')).toBeVisible();
    expect(screen.getByText('风险解除')).toBeVisible();
    expect(screen.getByText('合并 2 条（12-14~12-16）')).toBeVisible();
    expect(screen.getByText(/系统不会自动改成「已验证」/)).toBeVisible();
    expect(screen.getAllByText('多空并存').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('button', { name: '解除/终止 1' }));
    expect(screen.getByText('卓翼科技子公司288万元被冻结资金已解除')).toBeVisible();
    expect(screen.queryByText('冲突样本被立案调查')).not.toBeInTheDocument();
  });

  it('个股快讯可手动刷新并替换事件列表', async () => {
    const payload = eventPayload();
    api.getHome.mockResolvedValue(payload);
    const refreshed = eventPayload().sections.stock_news!;
    refreshed.collected_events = [
      {
        event_id: 'evt-license', code: '002317', name: '众生药业', date: '2026-11-30',
        title: '众生药业：控股子公司与AbbVie就RAY1225项目签署许可协议', source: '证券时报网',
        event_type: 'catalyst', event_label: '授权/许可', polarity: '待验证',
        catalyst_stage: '已签署', confidence: 'medium',
        analysis: '对外授权/许可（已签署）：需核对合作方、授权区域、首付款/里程碑金额。',
      },
      ...(refreshed.collected_events ?? []),
    ];
    api.refreshStockEvents.mockResolvedValue({
      ok: true, as_of: '2026-11-30', requested: 2, refreshed: 2, errors: [], remaining: 0,
      stock_news: refreshed,
    });
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('个股快讯');
    fireEvent.click(await screen.findByRole('button', { name: '刷新个股快讯' }));
    await waitFor(() => expect(api.refreshStockEvents).toHaveBeenCalledWith('2026-11-30'));
    expect(await screen.findByText('众生药业：控股子公司与AbbVie就RAY1225项目签署许可协议')).toBeVisible();
    expect(screen.getByText('授权/许可')).toBeVisible();
    expect(screen.getByText('已签署')).toBeVisible();
  });

  it('同一股票同一天的市场快讯并入采集事件，展示合并条数与引用原文', async () => {
    const payload = eventPayload();
    const stockNews = payload.sections.stock_news!;
    stockNews.matched = 2;
    stockNews.merged_into_events = 1;
    stockNews.merged_note = '1 条市场快讯与同股同日采集事件重复，已并入事件条目';
    stockNews.items = [{
      title: '别的票市场快讯', polarity: '中性', codes: ['600519'], names: ['贵州茅台'],
      published_at: '2026-12-18 10:00:00',
    }];
    stockNews.collected_events = (stockNews.collected_events ?? []).map((event) => (
      event.event_id === 'evt-risk'
        ? {
            ...event,
            merged_market_count: 1,
            market_refs: [{
              title: '10天5板百傲化学：12月23日起实施其他风险警示',
              published_at: '2026-12-18 18:42:56',
              polarity: '利空',
              url: 'https://example.com/a',
            }],
          }
        : event
    ));
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('个股快讯');
    expect(await screen.findByText('含市场快讯 1 条')).toBeVisible();
    expect(screen.getByText('10天5板百傲化学：12月23日起实施其他风险警示')).toBeVisible();
    fireEvent.click(screen.getByText(/补充：市场新闻里提到关注票的消息/));
    expect(await screen.findByText(/1 条与同股同日采集事件重复已并入事件/)).toBeVisible();
  });

  it('点击 AI 分析事件后展示补充结果', async () => {
    const payload = eventPayload();
    const updated = eventPayload().sections.stock_news!;
    updated.collected_events = updated.collected_events!.map((item) => (
      item.event_id === 'evt-catalyst'
        ? { ...item, ai_analysis: 'AI：增资对象在控股股东层面，需核对是否落到上市公司。' }
        : item
    ));
    updated.event_ai = { status: 'ready', eligible: 2, covered: 2, model: 'fake-model', generated_at: '2026-11-30T20:00:00' };
    api.stockNewsAi.mockResolvedValue({ ok: true, stock_news: updated });
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('个股快讯');
    fireEvent.click(screen.getByRole('button', { name: /AI 分析事件/ }));
    await waitFor(() => expect(api.stockNewsAi).toHaveBeenCalledWith({ date: '2026-11-30' }));
    expect(await screen.findByText(/AI：增资对象在控股股东层面/)).toBeVisible();
    expect(screen.getByText(/AI 已分析 2\/2/)).toBeVisible();
    expect(screen.queryByRole('button', { name: /AI 分析事件/ })).not.toBeInTheDocument();
  });

  it('顶部摘要展示重大风险与利好催化代表票，点击可打开个股快讯且市场快讯默认折叠', async () => {
    const payload = eventPayload();
    const stockNews = payload.sections.stock_news!;
    stockNews.matched = 1;
    stockNews.items = [{
      title: '市场快讯样本', polarity: '利好', codes: ['002364'], names: ['中恒电气'],
      published_at: '2026-11-30 10:00:00',
    }];
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    const summary = await screen.findByRole('region', { name: '风险与催化摘要' });
    expect(within(summary).getByText('重大风险 1 只')).toBeVisible();
    expect(within(summary).getByText('利好催化 1 只')).toBeVisible();
    expect(within(summary).getByRole('link', { name: '三星新材' })).toHaveAttribute(
      'href', '/workbench/stock/603578?as_of=2026-11-27&date=2026-11-30',
    );
    expect(within(summary).getByRole('link', { name: '中恒电气' })).toBeVisible();
    fireEvent.click(within(summary).getByRole('button', { name: '查看事件明细' }));
    await waitFor(() => expect(document.getElementById('stock-news')).toHaveAttribute('open'));
    expect(screen.getByText('采集股票事件')).toBeVisible();
    const marketSummary = screen.getByText(/补充：市场新闻里提到关注票的消息/);
    const marketDetails = marketSummary.closest('summary')!.closest('details')!;
    expect(marketDetails.open).toBe(false);
    fireEvent.click(marketSummary.closest('summary')!);
    expect(await screen.findByText('市场快讯样本')).toBeVisible();
  });

  it('长名单默认收起，首屏只保留优先核查和风险催化摘要', async () => {
    renderPage(<WorkbenchPage />, '/workbench');
    await screen.findByText('③ 炸板');
    for (const id of ['broken', 'limit-up', 'hot-board', 'slow-climb', 'stock-news']) {
      expect(document.getElementById(id)?.hasAttribute('open')).toBe(false);
    }
  });
});

describe('策略矩阵观察已从每日复盘隐藏', () => {
  it('即使载荷仍带 strategy_picks，页面也不展示该区块', async () => {
    const payload = home();
    payload.sections.strategy_picks = {
      status: 'ok', as_of: '2026-11-30', stale: false, total: 2,
      by_strategy: [{ id: 'hundred_day_high', label: '新高', count: 2 }],
      quality_summary: { bands: { 偏弱: 2 }, top_flags: [{ flag: '图形质检未通过', count: 2 }] },
      rows: [{ code: '600001', name: '矩阵样本', strategies: ['新高'], quality_label: '偏弱' }],
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    expect(await screen.findByText('⑩ 今日触发扫描')).toBeInTheDocument();
    expect(screen.queryByText('策略矩阵观察')).not.toBeInTheDocument();
    expect(screen.queryByText('矩阵样本')).not.toBeInTheDocument();
  });
});

describe('每日复盘日期与快讯', () => {
  it('最新视图回填复盘日但不自动固定URL；手动日期写入URL并保留其它参数', async () => {
    renderPage(<WorkbenchPage />, '/workbench?source=test');
    const input = screen.getByLabelText('切换交易日');
    await waitFor(() => expect(input).toHaveValue('2026-11-30'));
    expect(api.getHome).toHaveBeenCalledTimes(1);
    expect(api.getHome).toHaveBeenCalledWith(undefined, false);
    expect(screen.getByTestId('location')).toHaveTextContent('/workbench?source=test');
    fireEvent.change(input, { target: { value: '2026-11-26' } });
    await waitFor(() => expect(api.getHome).toHaveBeenLastCalledWith('2026-11-26', false));
    expect(screen.getByTestId('location')).toHaveTextContent('date=2026-11-26');
    expect(screen.getByTestId('location')).toHaveTextContent('source=test');
    fireEvent.click(screen.getByRole('button', { name: '最新' }));
    await waitFor(() => expect(api.getHome).toHaveBeenLastCalledWith(undefined, false));
    expect(screen.getByTestId('location')).toHaveTextContent('/workbench?source=test');
  });

  it('pending空状态可刷新，失败原因不被加载清掉，重试成功才消除', async () => {
    api.refreshStockNews.mockResolvedValueOnce({ ok: false, reason: '上游超时' }).mockResolvedValueOnce({
      ok: true, as_of: '2026-11-30',
      stock_news: {
        status: 'ok', watched: 1, market_total: 1, matched: 1,
        items: [{ title: '刷新后的快讯', source: '测试', polarity: '中性' }],
      },
    });
    renderPage(<WorkbenchPage />, '/workbench?date=2026-11-30');
    await openSection('个股快讯');
    fireEvent.click(await screen.findByRole('button', { name: '刷新快讯' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('快讯刷新失败：上游超时');
    expect(api.getHome).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: '重算' }));
    await waitFor(() => expect(api.getHome).toHaveBeenCalledTimes(2));
    expect(screen.getByRole('alert')).toHaveTextContent('上游超时');
    fireEvent.click(screen.getByRole('button', { name: '刷新快讯' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(api.getHome).toHaveBeenCalledTimes(2);
    expect(await screen.findByText('刷新后的快讯')).toBeInTheDocument();
    expect(api.refreshStockNews).toHaveBeenCalledWith('2026-11-30');
  });

  it('缓存键变化时先显示 stale 旧结果并静默轮询到新结果', async () => {
    const stale = {
      ...home(),
      stale: true,
      rebuilding: true,
      stale_reason: '已先显示上一份首页缓存，后台正在重算',
    };
    api.getHome.mockResolvedValueOnce(stale).mockResolvedValueOnce(home());
    renderPage(<WorkbenchPage />, '/workbench');
    expect(await screen.findByText(/已先显示上一份首页缓存/)).toBeVisible();
    expect(screen.getByText('③ 炸板')).toBeInTheDocument();
    expect(screen.queryByText('正在生成')).not.toBeInTheDocument();
    await waitFor(() => expect(api.getHome).toHaveBeenCalledTimes(2), { timeout: 4500 });
    await waitFor(() => expect(screen.queryByText(/已先显示上一份首页缓存/)).not.toBeInTheDocument());
  });

  it('已有空快讯快照也能刷新；无关注对象时明确说明而不是反复重试', async () => {
    const payload = home();
    payload.sections.stock_news = { status: 'empty', items: [], market_total: 100, watched: 1 };
    api.getHome.mockResolvedValueOnce(payload);
    const view = renderPage(<WorkbenchPage />, '/workbench');
    await openSection('个股快讯');
    expect(await screen.findByText(/没有提到我在看的票/)).toBeInTheDocument();
    expect(screen.queryByText('当日快讯未抓取')).not.toBeInTheDocument();
    expect(await screen.findByRole('button', { name: '刷新快讯' })).toBeEnabled();
    view.unmount();
    payload.sections.stock_news = { status: 'no_watchlist', items: [] };
    api.getHome.mockResolvedValueOnce(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('个股快讯');
    expect(await screen.findByRole('button', { name: '刷新快讯' })).toBeDisabled();
    expect(screen.getByText(/当前没有关注对象/)).toBeInTheDocument();
  });

  it('⑦ 长线观察展示月度池、入选理由和稳定状态', async () => {
    const payload = home();
    payload.sections.longterm_pool = {
      status: 'ok', as_of: '2026-11-30', snapshot_as_of: '2026-11-30', rule_version: 'longterm-pool-v1',
      pool_size: 12, qualified_count: 28, next_review_month: '2026-12',
      rule_texts: ['业绩：近3期净利同比连续为正', '筹码：股东户数下降'],
      rows: [{
        code: '002648', name: '卫星化学', industry: '化工原料', score: 75.6, rank: 1,
        status: 'new', first_selected: '2026-11-30', last_selected: '2026-11-30',
        months_in_pool: 1, days_in_pool: 1, tags: ['小涨连绵'],
        thesis: '2026-09-30 净利 90.6 亿、同比 +141.2%',
        metrics: {
          net_profit_yoy: 141.2, revenue_yoy: 33.5, roe: 24.4, holder_change_pct: -44.8,
          return_12m_pct: 50.7, max_drawdown_250d_pct: -27, institution_change_pct: 44.7,
          institution_holder_count: 4,
        },
        live: { date: '2026-11-30', close: 18.6, day_pct: 1.23 },
      }],
      exits: [{ code: '600000', name: '旧样本', reason: '股东户数未下降' }],
      alternatives: [{ code: '600001', name: '备选样本', industry: '电子', score: 60 }],
      limitations: ['不构成买卖建议'],
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('⑦ 长线观察');
    expect(await screen.findByText('卫星化学')).toBeInTheDocument();
    expect(screen.getByText('本次新入池')).toBeInTheDocument();
    expect(screen.getByText('小涨连绵')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '002648' })).toHaveAttribute(
      'href', '/workbench/stock/002648?as_of=2026-11-27&date=2026-11-30',
    );
    expect(screen.getByText(/合格候选 28 只/)).toBeInTheDocument();
    expect(screen.getByText(/本次退出 1 只/)).toBeInTheDocument();
    expect(screen.getByText(/备选 1 只/)).toBeInTheDocument();
    expect(screen.getByText(/首次入选 2026-11-30/)).toBeInTheDocument();
  });

  it('⑦ 长线观察支持分页并展示 30 根迷你日 K', async () => {
    const payload = home();
    const bars: Array<[number, number, number, number]> = Array.from({ length: 30 }, (_, i) => [
      10 + i * 0.1, 10.2 + i * 0.1, 9.9 + i * 0.1, 10.05 + i * 0.1,
    ]);
    payload.sections.longterm_pool = {
      status: 'ok', as_of: '2026-11-30', snapshot_as_of: '2026-11-30', pool_size: 20,
      qualified_count: 28, rule_texts: [],
      rows: Array.from({ length: 12 }, (_, i) => ({
        code: String(600200 + i), name: `长线样本${i + 1}`, industry: '综合', score: 60 - i,
        rank: i + 1, status: i === 0 ? 'new' : 'held', months_in_pool: i === 0 ? 1 : 2,
        tags: [], thesis: '示例', metrics: { net_profit_yoy: 20, revenue_yoy: 10, roe: 12 },
        live: { close: 10.5, day_pct: 1.2 }, spark_bars: bars,
      })),
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('⑦ 长线观察');
    expect(await screen.findByText('长线样本1')).toBeInTheDocument();
    expect(screen.getByText('第 1 / 2 页 · 共 12 只')).toBeInTheDocument();
    const spark = screen.getAllByTestId('longterm-pool-candle-spark')[0];
    expect(spark.getAttribute('width')).toBe('168');
    expect(spark.getElementsByTagName('g')).toHaveLength(30);
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    expect(await screen.findByText('长线样本11')).toBeInTheDocument();
  });

  it('⑦ 长线池没有快照时说明原因和生成脚本，不显示旧长线列表', async () => {
    const payload = home();
    payload.sections.longterm_pool = {
      status: 'pending', rows: [],
      reason: '还没有长线池快照：运行 scripts/build_longterm_pool.py',
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('⑦ 长线观察');
    expect(await screen.findByText(/还没有长线池快照/)).toBeInTheDocument();
    expect(screen.getByText(/池子固定20只/)).toBeInTheDocument();
    expect(screen.queryByText('⑦ 长线变化')).not.toBeInTheDocument();
  });
});

describe('热榜刷新反馈', () => {
  function hotHome(): WorkbenchHome {
    const payload = home();
    payload.sections.hot_board = {
      status: 'ok', as_of: '2026-12-02', quote_date: '2026-12-01',
      rows: [{ code: '600001', name: '保留的热榜', rank: 1 }], up_rows: [],
    };
    return payload;
  }

  it.each([
    { result: { ok: false, reason: '所选日期是历史快照', failures: ['不应覆盖原因'] }, message: '所选日期是历史快照' },
    { result: { ok: false, failures: ['人气榜: upstream timeout', '飙升榜: connection closed'] }, message: '人气榜: upstream timeout；飙升榜: connection closed' },
    { result: { ok: false, failures: [] }, message: '上游未返回热榜数据，请稍后重试' },
  ])('刷新失败显示 $message，保留原榜单且不重新加载', async ({ result, message }) => {
    api.getHome.mockResolvedValue(hotHome());
    api.refreshHotBoard.mockResolvedValue(result);
    renderPage(<WorkbenchPage />, '/workbench?date=2026-12-01');
    await openSection('今日热榜');
    fireEvent.click(await screen.findByRole('button', { name: '刷新热榜' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(`热榜刷新失败：${message}`);
    expect(screen.getByText('保留的热榜')).toBeInTheDocument();
    expect(api.getHome).toHaveBeenCalledTimes(1);
    expect(api.refreshHotBoard).toHaveBeenCalledWith('2026-12-01', true);
    expect(screen.getByRole('button', { name: '刷新热榜' })).toBeEnabled();
  });

  it('请求异常也显示原因，成功重试才消除错误并更新榜单', async () => {
    const refreshed = hotHome();
    refreshed.sections.hot_board!.rows![0].name = '刷新后的热榜';
    api.getHome.mockResolvedValueOnce(hotHome()).mockResolvedValueOnce(refreshed);
    api.refreshHotBoard.mockRejectedValueOnce(new Error('连接超时')).mockResolvedValueOnce({ ok: true });
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('今日热榜');
    fireEvent.click(await screen.findByRole('button', { name: '刷新热榜' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('热榜刷新失败：连接超时');
    expect(api.getHome).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: '刷新热榜' }));
    expect(await screen.findByText('刷新后的热榜')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(api.refreshHotBoard).toHaveBeenLastCalledWith(undefined, true);
    expect(api.getHome).toHaveBeenLastCalledWith(undefined, true);
  });

  it('刷新期间禁用按钮，防止重复请求', async () => {
    let resolve!: (value: { ok: boolean }) => void;
    api.getHome.mockResolvedValue(hotHome());
    api.refreshHotBoard.mockImplementationOnce(() => new Promise((done) => { resolve = done; }));
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('今日热榜');
    fireEvent.click(await screen.findByRole('button', { name: '刷新热榜' }));
    const button = await screen.findByRole('button', { name: /刷新中/ });
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(api.refreshHotBoard).toHaveBeenCalledTimes(1);
    resolve({ ok: true });
    await waitFor(() => expect(screen.getByRole('button', { name: '刷新热榜' })).toBeEnabled());
  });
});

describe('⑦ 长线观察月度复核', () => {
  it('到新月复核窗口时提示更新，不静默换股', async () => {
    const payload = home();
    payload.sections.longterm_pool = {
      status: 'ok', as_of: '2026-11-30', needs_review: true, pool_size: 12, rows: [], rule_texts: [],
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    await openSection('⑦ 长线观察');
    expect(await screen.findByText(/已到新的月度复核窗口/)).toBeInTheDocument();
  });
});

describe('研究页使用全量统计与独立跟踪入口', () => {
  it('每日复盘不再显示研究跟踪入口', async () => {
    renderPage(<WorkbenchPage />, '/workbench');
    expect(await screen.findByText('⑩ 今日触发扫描')).toBeInTheDocument();
    expect(screen.queryByText('⑨ 研究跟踪')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /研究跟踪/ })).not.toBeInTheDocument();
  });

  it('全量数字与变化明细来自后端，不在前20行重新筛选', async () => {
    const payload = home();
    payload.sections.research_observe = {
      status: 'ok', as_of: '2026-11-30', previous_as_of: '2026-11-27',
      total: 83, changed: 27, matured: 40,
      rows: Array.from({ length: 20 }, (_, idx) => ({ code: String(600100 + idx), event_date: '2026-11-20', delta_ret5_pct: 0 })),
      changed_rows: [{ code: '600519', event_date: '2026-10-30', delta_ret5_pct: 0, delta_ret20_pct: 0.1 }],
    };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchResearchPage />, '/workbench/research');
    expect(await screen.findByText(/本轮观察覆盖 83 条样本/)).toHaveTextContent('较上轮有变化 27 条');
    expect(screen.getByText(/变化明细展示 1 \/ 27 条/)).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '观察明细（展示 20 / 83 条）' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: '较上轮（百分点）' })).toBeInTheDocument();
    expect(screen.queryByText('0.00%')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: '600519' })).toBeInTheDocument();
    expect(screen.queryByText(/没有收益变化/)).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: '返回每日复盘' })).toHaveAttribute('href', '/workbench?date=2026-11-30');
  });

  it('没有观察产物也显示待复核与未到期的孤立跟踪，不必等待90天才可确认', async () => {
    const payload = home();
    payload.sections.research_observe = { status: 'pending', waiting: [{
      code: '600519', track_id: track.track_id, hypothesis_key: track.hypothesis_key,
      review_tracks: [track], due: '2027-02-28',
    }] };
    payload.sections.todos = [{ type: 'review_due', code: '000001', status: 'pending',
      hypothesis_key: 'short:hotspot', review_tracks: [{ ...track, track_id: 'short-1' }],
    }];
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchResearchPage />, '/workbench/research?date=2026-11-30');
    expect(await screen.findByRole('heading', { name: '还没有观察产物' })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: '确认跟踪' })).toHaveLength(2);
    fireEvent.click(screen.getAllByRole('button', { name: '延后 7 天' })[1]);
    await waitFor(() => expect(api.reviewTrack).toHaveBeenCalledWith(track, 'extend', 7, undefined));
  });
});

describe('单条动作反馈', () => {
  function Harness() {
    const [visible, setVisible] = useState(true);
    const actions = useTrackReviewActions(async () => { setVisible(false); });
    return <><TrackReviewFeedback actions={actions} />{visible && <TrackReviewActions track={track} actions={actions} />}</>;
  }

  it('停止必须输入原因；行消失后仍能撤销，并携带新revision避免覆盖新决定', async () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: '停止' }));
    expect(screen.getByRole('button', { name: '确认停止' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('停止 earnings_improve 的原因'), { target: { value: '  季报证伪  ' } });
    fireEvent.click(screen.getByRole('button', { name: '确认停止' }));
    await waitFor(() => expect(api.reviewTrack).toHaveBeenCalledWith(track, 'close', undefined, '季报证伪'));
    expect(await screen.findByRole('button', { name: '撤销' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '停止' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '撤销' }));
    await waitFor(() => expect(api.undoTrackReview).toHaveBeenCalledWith('orphan-1', 'action-1', 4));
  });

  it('并发冲突显示服务端原因，不能假报成功', async () => {
    api.reviewTrack.mockRejectedValue({ response: { status: 409, data: { detail: '跟踪已更新，请刷新后再操作' } } });
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: '确认跟踪' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('跟踪已更新，请刷新后再操作');
    expect(screen.queryByRole('button', { name: '撤销' })).not.toBeInTheDocument();
  });
});

describe('子页面保留日期上下文', () => {
  it('切方法、全部方法不丢日期；子页输入框回填已解析的日期', async () => {
    const method = (id: string) => ({ id, name: id, enabled: true, default_daily: true, count: 0, new_today: 0, tracking: 0, confirming: 0, invalid: 0, codes: [] });
    api.getMethods.mockResolvedValue({ as_of: '2026-11-27', methods: [method('hotspot'), method('holders')], intersections: [] });
    const detail: WorkbenchMethodDetail = {
      as_of: '2026-11-27', method: { id: 'hotspot', name: '热度', question: '', horizon: '', confirm_rule: '', invalid_rule: '' },
      excluded_industries: [], count: 0, new_today: 0, tracking: 0, confirming: [], invalid: [], candidates: [],
    };
    api.getMethod.mockResolvedValue(detail);
    renderPage(<ShortlinePage />, '/workbench/shortline?method=hotspot&date=2026-11-26');
    await screen.findByRole('button', { name: /holders/ });
    fireEvent.click(screen.getByRole('button', { name: /holders/ }));
    expect(screen.getByTestId('location')).toHaveTextContent('date=2026-11-26');
    await waitFor(() => expect(api.getMethod).toHaveBeenLastCalledWith('holders', '2026-11-26'));
    fireEvent.click(screen.getByRole('button', { name: /全部方法/ }));
    expect(screen.getByTestId('location')).toHaveTextContent('/workbench/shortline?date=2026-11-26');
    expect(screen.getByRole('link', { name: /返回工作台/ })).toHaveAttribute('href', '/workbench?date=2026-11-26');
  });

  it.each([
    ['?as_of=2026-11-27&date=2026-11-30', '2026-11-30'],
    ['?as_of=2026-11-27', '2026-11-27'],
  ])('个股返回优先保留复盘日期，兼容只有as_of的旧链接 %s', async (query, expected) => {
    api.getProfile.mockRejectedValue(new Error('无行情测试'));
    api.getKline.mockResolvedValue({ bars: [] });
    renderPage(<StockProfilePage />, `/workbench/stock/600519${query}`, '/workbench/stock/:code');
    await screen.findByText('无行情测试');
    expect(screen.getByRole('link', { name: /返回工作台/ })).toHaveAttribute('href', `/workbench?date=${expected}`);
  });
});

describe('个股页行情与 AI 分析', () => {
  it('展示 K 线工具栏和最近 AI 报告，切换周期重新取 K 线', async () => {
    chartMock.createChart.mockReturnValue(mockChartApi());
    api.getProfile.mockResolvedValue({
      code: '600519',
      as_of: '2026-12-15',
      sections: {
        basic: { status: 'ok', data: { name: '贵州茅台', industry: '白酒' } },
        valuation: { status: 'ok', data: { market_cap: 20000, pe_ttm: 25.5 } },
      },
      limitations: [],
      tracks: [],
    });
    api.getKline.mockResolvedValue({
      code: '600519',
      period: 'daily',
      as_of: '2026-12-15',
      adjusted: 'qfq',
      limitation: '前复权',
      bars: [
        { date: '2026-12-14', open: 1500, high: 1520, low: 1490, close: 1505, volume: 10000 },
        { date: '2026-12-15', open: 1505, high: 1530, low: 1500, close: 1525, volume: 12000 },
      ],
    });
    historyApiMock.getList.mockResolvedValue({
      total: 1,
      page: 1,
      limit: 1,
      items: [{ id: 88, stockCode: '600519', createdAt: '2026-12-15T10:00:00Z' }],
    });
    historyApiMock.getDetail.mockResolvedValue({
      meta: {
        id: 88,
        queryId: 'q-88',
        stockCode: '600519',
        stockName: '贵州茅台',
        reportType: 'detailed',
        createdAt: '2026-12-15T10:00:00Z',
        modelUsed: 'test-model',
      },
      summary: {
        analysisSummary: '核心结论样本',
        operationAdvice: '持有观察',
        actionLabel: '持有',
        trendPrediction: '震荡偏强',
        sentimentScore: 68,
        sentimentLabel: '乐观',
      },
      strategy: { idealBuy: '1480', stopLoss: '1420' },
    });

    renderPage(<StockProfilePage />, '/workbench/stock/600519?as_of=2026-12-15', '/workbench/stock/:code');

    expect(await screen.findByRole('heading', { name: 'K 线走势' })).toBeInTheDocument();
    expect(await screen.findByText('持有观察')).toBeInTheDocument();
    expect(screen.getByText('乐观')).toBeInTheDocument();
    expect(screen.getAllByText(/\+1\.33%/).length).toBeGreaterThan(0);
    expect(api.getKline).toHaveBeenCalledWith('600519', 'daily', 250, '2026-12-15');

    fireEvent.click(screen.getByRole('button', { name: '周线' }));
    await waitFor(() => expect(api.getKline).toHaveBeenLastCalledWith('600519', 'weekly', 250, '2026-12-15'));
  });

  it('生成 AI 分析后轮询任务并展示报告摘要', async () => {
    api.getProfile.mockResolvedValue({
      code: '600519',
      as_of: '2026-12-15',
      sections: { basic: { status: 'ok', data: { name: '贵州茅台' } } },
      limitations: [],
      tracks: [],
    });
    api.getKline.mockResolvedValue({
      code: '600519',
      period: 'daily',
      as_of: '2026-12-15',
      adjusted: 'qfq',
      limitation: '',
      bars: [],
    });
    analysisApiMock.analyzeAsync.mockResolvedValue({ taskId: 'task-9', status: 'pending' });
    analysisApiMock.getStatus.mockResolvedValue({
      taskId: 'task-9',
      status: 'completed',
      result: {
        report: {
          meta: {
            id: 99,
            queryId: 'q-99',
            stockCode: '600519',
            stockName: '贵州茅台',
            reportType: 'detailed',
            createdAt: '2026-12-15T11:00:00Z',
          },
          summary: {
            analysisSummary: '新结论',
            operationAdvice: 'AI 新建议',
            trendPrediction: '偏强',
            sentimentScore: 55,
            sentimentLabel: '中性',
          },
        },
      },
    });

    renderPage(<StockProfilePage />, '/workbench/stock/600519?as_of=2026-12-15', '/workbench/stock/:code');
    expect(await screen.findByText('还没有 AI 分析报告')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '生成分析' }));
    await waitFor(() => expect(analysisApiMock.analyzeAsync).toHaveBeenCalledWith(expect.objectContaining({
      stockCode: '600519',
      reportType: 'detailed',
      forceRefresh: true,
    })));
    expect(await screen.findByText('AI 新建议', {}, { timeout: 4000 })).toBeInTheDocument();
    expect(screen.getByText('中性')).toBeInTheDocument();
  });
});

describe('热榜与涨停共用公司线索', () => {
  it('在原榜单展示同票资料，原文能打开且个股链接保留日期，不新增评分或名单', async () => {
    const payload = home();
    const clues = {
      as_of: '2026-11-30', business: { main_business: '线路板与覆铜板' },
      earnings: { status: 'ok', report_period: '2026-09-30', ann_date: '2026-10-30', data: { revenue_yoy: 18.1, profit_yoy: 26.2 } },
      customer_orders: { status: 'clues', reason: '待核验', items: [{ title: '样本电子：尚未向某客户供货', date: '2026-11-30', source: '公告快讯', url: 'https://example.org/notice' }] },
      recurrence: { since: '2026-11-01', until: '2026-11-30', hot_dates: ['2026-11-30'], limit_up_dates: ['2026-11-30'], hot_snapshot_days: 2, limit_up_snapshot_days: 2 },
    };
    const row = { code: '000823', name: '样本电子', company_clues: clues };
    payload.sections.market_review!.status = 'ok';
    payload.sections.market_review!.limit_up = [row];
    payload.sections.hot_board = { status: 'ok', as_of: '2026-11-30', rows: [{ ...row, rank: 1 }], up_rows: [{ ...row, rank_jump: 100 }], hot_concepts: [] };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench?date=2026-11-30');
    await openSection('④ 涨停');
    await openSection('今日热榜');
    expect(await screen.findAllByText(/线路板与覆铜板/)).toHaveLength(2); // ④ 涨停 + 人气榜；飙升榜只留排名/涨幅/跃迁
    expect(screen.getAllByRole('link', { name: '样本电子：尚未向某客户供货' })).toHaveLength(2);
    expect(screen.getAllByText(/营收同比 18.1% \/ 净利同比 26.2%/)).toHaveLength(2);
    expect(screen.getByRole('link', { name: '000823' })).toHaveAttribute('href', '/workbench/stock/000823?as_of=2026-11-30&date=2026-11-30');
    expect(api.getHome).toHaveBeenCalledTimes(1);
  });
});

describe('从独立页面返回时恢复滚动位置', () => {
  it('POP 返回时按 history entry 恢复 scrollY', async () => {
    const originalScrollTo = window.scrollTo;
    const originalRaf = window.requestAnimationFrame;
    const scrollTo = vi.fn();
    Object.defineProperty(window, 'scrollTo', { value: scrollTo, configurable: true, writable: true });
    Object.defineProperty(window, 'requestAnimationFrame', {
      value: (cb: FrameRequestCallback) => { cb(0); return 1; },
      configurable: true,
      writable: true,
    });
    sessionStorage.setItem('workbench-scroll:default', '1200');
    renderPage(<WorkbenchPage />, '/workbench');
    await waitFor(() => expect(scrollTo).toHaveBeenCalledWith({ top: 1200 }));
    Object.defineProperty(window, 'scrollTo', { value: originalScrollTo, configurable: true, writable: true });
    Object.defineProperty(window, 'requestAnimationFrame', { value: originalRaf, configurable: true, writable: true });
  });

  it('离开页面时把当前 scrollY 写进 sessionStorage，供返回时使用', async () => {
    Object.defineProperty(window, 'scrollY', { value: 880, configurable: true });
    const view = renderPage(<WorkbenchPage />, '/workbench');
    await waitFor(() => expect(api.getHome).toHaveBeenCalled());
    view.unmount();
    expect(sessionStorage.getItem('workbench-scroll:default')).toBe('880');
    Object.defineProperty(window, 'scrollY', { value: 0, configurable: true });
  });
});
