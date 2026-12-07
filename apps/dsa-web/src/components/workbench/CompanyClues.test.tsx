import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { WorkbenchCompanyClues } from '../../api/workbench';
import { CompanyClueFacts, CompanyClueMore, CompanyClues } from './CompanyClues';

afterEach(cleanup);

const sample: WorkbenchCompanyClues = {
  as_of: '2026-12-02', industry: '电子元件',
  business: { main_business: '覆铜板与线路板', overseas_ratio: 0.4, report_date: '2026-06-30' },
  earnings: { status: 'ok', source: 'yjbb_em', report_period: '2026-09-30', ann_date: '2026-10-30', data: { revenue_yoy: 18.1, profit_yoy: -7, ocf_ps: 0.5 } },
  customer_orders: { status: 'clues', reason: '待核验', items: [{ title: '样本电子：尚未向某客户供货', snippet: '公司表示在手订单充足，交付按计划推进', date: '2026-12-01', source: '公告快讯', url: 'https://example.org/notice' }] },
  recurrence: { since: '2026-11-03', until: '2026-12-02', hot_dates: ['2026-12-01', '2026-12-02'], limit_up_dates: [], hot_snapshot_days: 3, limit_up_snapshot_days: 1 },
};

describe('榜单公司线索', () => {
  it('主营与内外销直接可见，其余折叠在同页可展开（不是 tooltip / 弹窗）', () => {
    render(<CompanyClues clues={sample} />);
    // 默认可见：凭什么判断「做什么、卖给谁」
    expect(screen.getByText(/覆铜板与线路板/)).toBeInTheDocument();
    expect(screen.getByText(/境外 40.0%/)).toBeInTheDocument();
    // 其余内容仍在 DOM 里，只是收进 <details>，展开即可看到
    const details = document.querySelector('details');
    expect(details).not.toBeNull();
    expect(details?.querySelector('summary')?.textContent).toContain('客户线索');
    expect(details).not.toHaveAttribute('open');
    expect(screen.getByText(/营收同比 18.1% \/ 净利同比 -7.0%/)).toBeInTheDocument();
    expect(screen.getByText(/公告 2026-10-30/)).toBeInTheDocument();
    expect(screen.getByText(/热榜 2 日（有 3 日快照）/)).toBeInTheDocument();
    expect(screen.getByText(/涨停 0 日（有 1 日快照）/)).toBeInTheDocument();
    expect(screen.getByText(/近30自然日本地记录/)).toBeInTheDocument();
    const link = screen.getByRole('link', { name: '样本电子：尚未向某客户供货' });
    expect(screen.getByText(/在手订单充足，交付按计划推进/)).toBeInTheDocument();
    expect(link).toHaveAttribute('href', 'https://example.org/notice');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.getByText(/待核验，以下标题不代表关系或订单成立/)).toBeInTheDocument();
    // 未披露境内占比时不把余额自动当作境内收入。
    expect(screen.queryByText(/境内 60.0%/)).not.toBeInTheDocument();
  });

  it('热榜行内用一行式事实，不丢「更多」明细', () => {
    render(<><CompanyClueFacts clues={sample} /><CompanyClueMore clues={sample} /></>);
    expect(screen.getByText(/覆铜板与线路板/)).toBeInTheDocument();
    expect(screen.getByText(/境外 40.0%/)).toBeInTheDocument();
    const details = document.querySelector('details');
    expect(details).not.toBeNull();
    expect(details).not.toHaveAttribute('open');
    expect(screen.getByText(/营收同比 18.1% \/ 净利同比 -7.0%/)).toBeInTheDocument();
  });

  it('缺数据、未知公告日、坏链接都不冒充已验证资料', () => {
    const value: WorkbenchCompanyClues = {
      ...sample,
      business: { status: 'pending', reason: '截止日无可用业务快照' },
      earnings: { ...sample.earnings, ann_date: null },
      customer_orders: { ...sample.customer_orders, items: [{ ...sample.customer_orders.items[0], url: 'javascript:alert(1)' }] },
      recurrence: { ...sample.recurrence, hot_snapshot_days: 0, limit_up_snapshot_days: 0 },
    };
    const view = render(<CompanyClues clues={value} />);
    expect(screen.getByText(/公告日未知，按报告期\+90天估计可知/)).toBeInTheDocument();
    expect(screen.getByText(/热榜历史待积累/)).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    expect(screen.getByText(/来源未提供链接/)).toBeInTheDocument();
    view.rerender(<CompanyClues clues={{ ...value, earnings: { status: 'pending' }, customer_orders: { status: 'pending', reason: '未命中线索，不代表没有', items: [] } }} />);
    expect(screen.getByText(/截止复盘日无可用财报，待补采/)).toBeInTheDocument();
    expect(screen.getByText(/未命中线索，不代表没有/)).toBeInTheDocument();
  });

  it('保留已披露内外销以外的未归类余额，不把它算成境内客户', () => {
    render(<CompanyClues business={{ main_business: '原有主营', domestic_ratio: 0.5, overseas_ratio: 0.4 }} />);
    expect(screen.getByText(/境外 40.0% \/ 境内 50.0% \/ 其他\/未归类 10.0%/)).toBeInTheDocument();
  });

  it('主营可用但构成来源失败时仍显示缺口', () => {
    render(<CompanyClues business={{ main_business: '已取得主营', status: 'limited', reason: '主营构成来源暂不可用' }} />);
    expect(screen.getByText(/已取得主营/)).toBeInTheDocument();
    expect(screen.getByText('主营构成来源暂不可用')).toBeInTheDocument();
  });

  it('旧版本载荷仍显示业务，不会因新增字段缺失而崩溃', () => {
    render(<CompanyClues business={{ main_business: '原有主营' }} />);
    expect(screen.getByText(/原有主营/)).toBeInTheDocument();
    expect(screen.getByText(/待夜间生成/)).toBeInTheDocument();
  });
});
