import { useState } from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { TrackReviewTarget, WorkbenchHome, WorkbenchMethodDetail } from '../../api/workbench';

const api = vi.hoisted(() => ({
  getHome: vi.fn(), refreshHotBoard: vi.fn(), refreshStockNews: vi.fn(), reviewTrack: vi.fn(), undoTrackReview: vi.fn(),
  getMethods: vi.fn(), getMethod: vi.fn(), getProfile: vi.fn(), getKline: vi.fn(), getLongtermHypotheses: vi.fn(),
}));
vi.mock('../../api/workbench', () => ({ workbenchApi: api, REVIEW_DELAY_DAYS: 7 }));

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
      shortline: [], longterm_changes: { status: 'limited', rows: [] }, todos: [],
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
});
afterEach(cleanup);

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
    api.refreshStockNews.mockResolvedValueOnce({ ok: false, reason: '上游超时' }).mockResolvedValueOnce({ ok: true });
    renderPage(<WorkbenchPage />, '/workbench?date=2026-11-30');
    fireEvent.click(await screen.findByRole('button', { name: '刷新快讯' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('快讯刷新失败：上游超时');
    expect(api.getHome).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: '重算' }));
    await waitFor(() => expect(api.getHome).toHaveBeenCalledTimes(2));
    expect(screen.getByRole('alert')).toHaveTextContent('上游超时');
    fireEvent.click(screen.getByRole('button', { name: '刷新快讯' }));
    await waitFor(() => expect(api.getHome).toHaveBeenCalledTimes(3));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(api.refreshStockNews).toHaveBeenCalledWith('2026-11-30');
  });

  it('已有空快讯快照也能刷新；无关注对象时明确说明而不是反复重试', async () => {
    const payload = home();
    payload.sections.stock_news = { status: 'ok', items: [], market_total: 100 };
    api.getHome.mockResolvedValueOnce(payload);
    const view = renderPage(<WorkbenchPage />, '/workbench');
    expect(await screen.findByRole('button', { name: '刷新快讯' })).toBeEnabled();
    view.unmount();
    payload.sections.stock_news = { status: 'no_watchlist', items: [] };
    api.getHome.mockResolvedValueOnce(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    expect(await screen.findByRole('button', { name: '刷新快讯' })).toBeDisabled();
    expect(screen.getByText(/当前没有关注对象/)).toBeInTheDocument();
  });

  it('⑦显示无case的人工确认入口，个股链接保留横截面及复盘两个日期', async () => {
    const payload = home();
    payload.sections.longterm_changes = { status: 'ok', tracking_count: 1, rows: [{
      code: '600519', hypothesis_key: 'earnings_improve', hypothesis: '净利润改善',
      status: 'pending', tracked: true, review_tracks: [track],
    }] };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    fireEvent.click(await screen.findByRole('button', { name: '确认跟踪' }));
    await waitFor(() => expect(api.reviewTrack).toHaveBeenCalledWith(track, 'continue', undefined, undefined));
    expect(screen.getByRole('link', { name: '600519' })).toHaveAttribute(
      'href', '/workbench/stock/600519?as_of=2026-11-27&date=2026-11-30',
    );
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
    fireEvent.click(await screen.findByRole('button', { name: '刷新热榜' }));
    const button = await screen.findByRole('button', { name: /刷新中/ });
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(api.refreshHotBoard).toHaveBeenCalledTimes(1);
    resolve({ ok: true });
    await waitFor(() => expect(screen.getByRole('button', { name: '刷新热榜' })).toBeEnabled());
  });
});

describe('⑦披露状态不把缺数当没有公告', () => {
  it.each(['limited', 'error'])('%s状态显示待更新和原因，而非无新披露', async (status) => {
    const payload = home();
    payload.sections.longterm_changes = { status: 'ok', rows: [{
      code: '600519', hypothesis_key: 'earnings_improve', hypothesis: '净利润改善', disclosure: {
        status, has_new_disclosure: false, fingerprint_at: '2026-11-29T18:00:00',
        description: '业绩报告期 2026-09-30', reason: '机构报告期缺失，待更新',
      },
    }] };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    expect(await screen.findByText('数据待更新')).toBeInTheDocument();
    expect(screen.getByText(/业绩报告期 2026-09-30；机构报告期缺失，待更新/)).toBeInTheDocument();
    expect(screen.queryByText(/无新披露/)).not.toBeInTheDocument();
  });

  it('正常基线只说明本地记录未变化，不宣称核实没有公告', async () => {
    const payload = home();
    payload.sections.longterm_changes = { status: 'ok', rows: [{
      code: '600519', hypothesis_key: 'earnings_improve', hypothesis: '净利润改善', disclosure: {
        status: 'ok', has_new_disclosure: false, last_checked_at: '2026-11-29T18:00:00',
      },
    }] };
    api.getHome.mockResolvedValue(payload);
    renderPage(<WorkbenchPage />, '/workbench');
    expect(await screen.findByText('最近核验 2026-11-29 · 本地披露记录未变化')).toBeInTheDocument();
    expect(screen.queryByText(/无新披露/)).not.toBeInTheDocument();
  });
});

describe('研究页使用全量统计与独立跟踪入口', () => {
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
