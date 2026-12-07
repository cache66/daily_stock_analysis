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

type ClueProps = {
  clues?: WorkbenchCompanyClues;
  business?: WorkbenchCompanyBusiness;
};

function buildClues({ clues, business }: ClueProps) {
  const biz = clues?.business ?? business;
  const mainCaptured = biz?.main_updated_at || biz?.updated_at;
  const regions = [
    biz?.overseas_ratio != null ? `境外 ${percentage(biz.overseas_ratio * 100)}` : null,
    biz?.domestic_ratio != null ? `境内 ${percentage(biz.domestic_ratio * 100)}` : null,
  ].filter((item): item is string => Boolean(item));
  if (biz?.domestic_ratio != null && biz?.overseas_ratio != null) {
    const other = 1 - biz.domestic_ratio - biz.overseas_ratio;
    if (other > 0.005) regions.push(`其他/未归类 ${percentage(other * 100)}`);
  }
  return {
    biz,
    mainCaptured,
    regions,
    earnings: clues?.earnings,
    financials: clues?.earnings?.data,
    recurrence: clues?.recurrence,
  };
}

function MainBusiness({ biz, mainCaptured, industry }: {
  biz?: WorkbenchCompanyBusiness;
  mainCaptured?: string;
  industry?: string | null;
}) {
  return (
    <>
      <span className="font-medium text-foreground">主营</span>{' '}
      {industry ? `${industry} · ` : ''}
      {biz?.main_business || biz?.reason || '业务资料待补'}
      {biz?.main_business && mainCaptured ? `（采集 ${mainCaptured.slice(0, 10)}）` : ''}
    </>
  );
}

function RegionText({ biz, regions }: { biz?: WorkbenchCompanyBusiness; regions: string[] }) {
  return (
    <>
      <span className="font-medium text-foreground">内外销</span> {regions.join(' / ')}
      {biz?.report_date ? `（收入口径 ${biz.report_date.slice(0, 10)}，非订单）` : '（收入口径，非订单）'}
    </>
  );
}

/** 热榜行内的一行式公司事实：主营 + 内外销，不再各占一行。 */
export function CompanyClueFacts({ clues, business, className = '' }: ClueProps & { className?: string }) {
  const { biz, mainCaptured, regions } = buildClues({ clues, business });
  return (
    <span className={`inline-flex flex-wrap items-baseline gap-x-3 gap-y-0.5 whitespace-normal break-words text-[11px] leading-snug text-muted-foreground ${className}`}>
      <span>
        <MainBusiness biz={biz} mainCaptured={mainCaptured} industry={clues?.industry} />
      </span>
      {regions.length > 0 ? (
        <span>
          <RegionText biz={biz} regions={regions} />
        </span>
      ) : null}
      {biz?.main_business && (biz.status === 'stale' || biz.status === 'limited') ? (
        <span className="text-amber-600">{biz.reason || '业务更新失败，沿用旧资料'}</span>
      ) : null}
    </span>
  );
}

/** 产品收入、业绩、客户线索与反复出现：默认收起，展开后信息一条不少。 */
export function CompanyClueMore({ clues, business, className = '' }: ClueProps & { className?: string }) {
  const { biz, earnings, financials, recurrence } = buildClues({ clues, business });
  return (
    <details className={className}>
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
                  {earnings?.report_period} · 营收同比 {percentage(financials.revenue_yoy)} / 净利同比{' '}
                  {percentage(financials.profit_yoy)}
                  {financials.ocf_ps != null ? ` · 经营现金流 ${financials.ocf_ps.toFixed(2)} 元/股` : ''}{' '}
                  （{earnings?.source === 'yjbb_em' ? '东财业绩报表' : '财务缓存'}；
                  {earnings?.ann_date ? `公告 ${earnings.ann_date}` : '公告日未知，按报告期+90天估计可知'}）
                </>
              ) : earnings?.status === 'limited' ? (
                '财务资料不可用，需补采'
              ) : (
                '截止复盘日无可用财报，待补采'
              )}
            </li>
            <li>
              <span className="font-medium text-foreground">客户/订单</span>{' '}
              {clues.customer_orders.items.length > 0
                ? '待核验，以下标题不代表关系或订单成立'
                : clues.customer_orders.reason}
              {clues.customer_orders.items.length > 0 ? (
                <ul className="mt-0.5 space-y-1">
                  {clues.customer_orders.items.map((item) => {
                    const href = sourceLink(item.url);
                    return (
                      <li key={`${item.date}-${item.title}`}>
                        {href ? (
                          <a className="text-primary underline underline-offset-2" href={href} target="_blank" rel="noopener noreferrer">
                            {item.title}
                          </a>
                        ) : (
                          item.title
                        )}
                        <span className="ml-1">
                          （{item.date} · {item.source}
                          {href ? '' : ' · 来源未提供链接'}）
                        </span>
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
                {recurrence.hot_snapshot_days
                  ? `热榜 ${recurrence.hot_dates.length} 日（有 ${recurrence.hot_snapshot_days} 日快照）`
                  : '热榜历史待积累'}
                {' / '}
                {recurrence.limit_up_snapshot_days
                  ? `涨停 ${recurrence.limit_up_dates.length} 日（有 ${recurrence.limit_up_snapshot_days} 日快照）`
                  : '涨停历史待积累'}
                <span className="block">
                  近30自然日本地记录 · {recurrence.since} 至 {recurrence.until}；不代表完整市场记录
                </span>
              </li>
            ) : null}
          </>
        ) : (
          <li>业绩、客户线索与反复上榜记录待夜间生成</li>
        )}
      </ul>
    </details>
  );
}

/** 榜单共用公司资料；不藏在 tooltip 里，不把注意力/价格事实改成选股评分。 */
export function CompanyClues({ clues, business, className = 'max-w-lg' }: ClueProps & { className?: string }) {
  const { biz, mainCaptured, regions } = buildClues({ clues, business });
  return (
    <ul className={`space-y-0.5 whitespace-normal break-words text-[11px] leading-snug text-muted-foreground ${className}`}>
      <li className="line-clamp-2">
        <MainBusiness biz={biz} mainCaptured={mainCaptured} industry={clues?.industry} />
      </li>
      {regions.length > 0 ? (
        <li>
          <RegionText biz={biz} regions={regions} />
        </li>
      ) : null}
      {biz?.main_business && (biz.status === 'stale' || biz.status === 'limited') ? (
        <li className="text-amber-600">{biz.reason || '业务更新失败，沿用旧资料'}</li>
      ) : null}
      <li>
        <CompanyClueMore clues={clues} business={business} />
      </li>
    </ul>
  );
}
