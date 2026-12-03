import type { WorkbenchCompanyBusiness, WorkbenchCompanyClues } from '../../api/workbench';

function percentage(value?: number | null): string {
  return value == null || !Number.isFinite(value) ? '未披露' : `${value.toFixed(1)}%`;
}

function sourceLink(value?: string): string | undefined {
  try {
    const url = new URL(value ?? '');
    return ['https:', 'http:'].includes(url.protocol) ? url.href : undefined;
  } catch {
    return undefined;
  }
}

/** 榜单共用公司资料；不藏在 tooltip 里，不把注意力/价格事实改成选股评分。 */
export function CompanyClues({ clues, business, className = 'max-w-lg' }: {
  clues?: WorkbenchCompanyClues;
  business?: WorkbenchCompanyBusiness;
  className?: string;
}) {
  const biz = clues?.business ?? business;
  const mainCaptured = biz?.main_updated_at || biz?.updated_at;
  const earnings = clues?.earnings;
  const financials = earnings?.data;
  const recurrence = clues?.recurrence;
  const regions = [
    biz?.overseas_ratio != null ? `境外 ${percentage(biz.overseas_ratio * 100)}` : null,
    biz?.domestic_ratio != null ? `境内 ${percentage(biz.domestic_ratio * 100)}` : null,
  ].filter(Boolean);
  if (biz?.domestic_ratio != null && biz?.overseas_ratio != null) {
    const other = 1 - biz.domestic_ratio - biz.overseas_ratio;
    if (other > 0.005) regions.push(`其他/未归类 ${percentage(other * 100)}`);
  }
  return (
    <ul className={`space-y-0.5 whitespace-normal break-words text-[11px] leading-snug text-muted-foreground ${className}`}>
      <li className="line-clamp-2">
        <span className="font-medium text-foreground">主营</span>{' '}
        {clues?.industry ? `${clues.industry} · ` : ''}
        {biz?.main_business || biz?.reason || '业务资料待补'}
        {biz?.main_business && mainCaptured ? `（采集 ${mainCaptured.slice(0, 10)}）` : ''}
      </li>
      {regions.length > 0 ? (
        <li>
          <span className="font-medium text-foreground">内外销</span> {regions.join(' / ')}
          {biz?.report_date ? `（收入口径 ${biz.report_date.slice(0, 10)}，非订单）` : '（收入口径，非订单）'}
        </li>
      ) : null}
      {biz?.main_business && (biz.status === 'stale' || biz.status === 'limited') ? (
        <li className="text-amber-600">{biz.reason || '业务更新失败，沿用旧资料'}</li>
      ) : null}
      <li>
        <details>
          <summary className="cursor-pointer select-none text-muted-foreground/80">
            更多（产品 / 业绩 / 客户线索 / 反复出现）
          </summary>
          <ul className="mt-0.5 space-y-0.5 pl-2">
            {(biz?.top_products ?? []).length > 0 ? (
              <li>
                <span className="font-medium text-foreground">产品收入</span>{' '}
                {biz!.top_products!.map((item) => `${item.name} ${percentage(item.ratio * 100)}`).join(' / ')}
                {biz?.product_report_date ? `（东财主营构成 ${biz.product_report_date.slice(0, 10)}）` : ''}
              </li>
            ) : biz?.products?.length ? (
              <li>
                <span className="font-medium text-foreground">产品</span> {biz.products.join('、')}
              </li>
            ) : null}
            {clues ? (
              <>
          <li>
            <span className="font-medium text-foreground">业绩</span>{' '}
            {financials ? (
              <>
                {earnings?.report_period} · 营收同比 {percentage(financials.revenue_yoy)} / 净利同比 {percentage(financials.profit_yoy)}
                {financials.ocf_ps != null ? ` · 经营现金流 ${financials.ocf_ps.toFixed(2)} 元/股` : ''}
                {' '}（{earnings?.source === 'yjbb_em' ? '东财业绩报表' : '财务缓存'}；
                {earnings?.ann_date ? `公告 ${earnings.ann_date}` : '公告日未知，按报告期+90天估计可知'}）
              </>
            ) : (earnings?.status === 'limited' ? '财务资料不可用，需补采' : '截止复盘日无可用财报，待补采')}
          </li>
          <li>
            <span className="font-medium text-foreground">客户/订单</span>{' '}
            {clues.customer_orders.items.length > 0 ? '待核验，以下标题不代表关系或订单成立' : clues.customer_orders.reason}
            {clues.customer_orders.items.length > 0 ? (
              <ul className="mt-0.5 space-y-1">
                {clues.customer_orders.items.map((item) => {
                  const href = sourceLink(item.url);
                  return (
                    <li key={`${item.date}-${item.title}`}>
                      {href ? <a className="text-primary underline underline-offset-2" href={href} target="_blank" rel="noopener noreferrer">{item.title}</a> : item.title}
                      <span className="ml-1">（{item.date} · {item.source}{href ? '' : ' · 来源未提供链接'}）</span>
                      {item.snippet ? (
                        <span className="mt-0.5 block text-muted-foreground/80">“{item.snippet}”</span>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            ) : null}
          </li>
          {recurrence ? (
            <li>
              <span className="font-medium text-foreground">反复出现</span>{' '}
              {recurrence.hot_snapshot_days ? `热榜 ${recurrence.hot_dates.length} 日（有 ${recurrence.hot_snapshot_days} 日快照）` : '热榜历史待积累'}
              {' / '}
              {recurrence.limit_up_snapshot_days ? `涨停 ${recurrence.limit_up_dates.length} 日（有 ${recurrence.limit_up_snapshot_days} 日快照）` : '涨停历史待积累'}
              <span className="block">近30自然日本地记录 · {recurrence.since} 至 {recurrence.until}；不代表完整市场记录</span>
            </li>
          ) : null}
              </>
            ) : (
              <li>业绩、客户线索与反复上榜记录待夜间生成</li>
            )}
          </ul>
        </details>
      </li>
    </ul>
  );
}
