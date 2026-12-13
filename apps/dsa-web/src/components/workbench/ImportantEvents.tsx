import { Link } from 'react-router-dom';
import type { WorkbenchMarketEvent, WorkbenchMarketEvents } from '../../api/workbench';
import { Card } from '../common';

function safeUrl(url: string | null): string | undefined {
  if (!url) return undefined;
  try {
    const parsed = new URL(url);
    return ['http:', 'https:'].includes(parsed.protocol) ? url : undefined;
  } catch {
    return undefined;
  }
}

function changeText(value?: number | null): string {
  return value == null ? '未覆盖' : `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;
}

function timingText(event: WorkbenchMarketEvent): string {
  if (event.after_close) return '盘后发布';
  const parts: string[] = [];
  if (event.has_pre_market) parts.push('盘前');
  if (event.has_lunch_break) parts.push('午间');
  if (event.has_intraday) parts.push('盘中');
  if (event.has_after_close) parts.push('盘后');
  if (parts.length > 1) return `${parts.join(' + ')}发布`;
  if (event.has_pre_market) return '盘前发布';
  if (event.has_lunch_break) return '午间休市';
  return '';
}

function marketText(event: WorkbenchMarketEvent): string {
  if (event.market.sectors.length) {
    return event.market.sectors
      .map((sector) => `${sector.industry} ${changeText(sector.board_change)}，涨停 ${sector.limit_up ?? '—'} / 炸板 ${sector.broken ?? '—'}`)
      .join('；');
  }
  if (event.market.stocks.length) return '有同日涨停/炸板记录；暂无同口径板块数据';
  return '暂无同口径板块数据';
}

export function ImportantEvents({ events, asOf }: { events?: WorkbenchMarketEvents; asOf: string }) {
  const items = events?.items ?? [];
  const hotThemes = events?.hot_themes ?? [];
  return (
    <section aria-label="今日重要事件">
      <Card>
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-lg font-semibold text-foreground">今日重要事件</h3>
          <span className="text-xs text-muted-foreground">
            {events?.as_of ?? asOf} · 重大事件 + 题材热点（传闻只作线索） · 点标题展开
          </span>
        </div>
        {events?.reason ? <p className="mt-2 text-sm text-amber-700 dark:text-amber-400">数据覆盖受限：{events.reason}</p> : null}
        {!items.length ? (
          <p className="mt-3 text-sm text-muted-foreground">
            {!events || events.status === 'pending'
              ? '当日事件数据未覆盖；请确认快讯已采集后点击页面「重算」。这不代表今天没有大事。'
              : '已采集的当日消息中暂无达到门槛的重大事件，不拿例行消息填充。'}
          </p>
        ) : (
          <div className="mt-1 divide-y divide-border">
            {items.map((event) => (
              <details key={event.id} className="py-2 first:pt-1 last:pb-0">
                <summary className="cursor-pointer break-words [&::marker]:text-muted-foreground">
                  <span className="text-sm font-medium leading-relaxed text-foreground">{event.title}</span>
                  <span className="ml-2 inline-flex flex-wrap items-baseline gap-x-2 text-[11px] leading-relaxed text-muted-foreground">
                    <span>{event.category}</span>
                    {event.fact_status_label ? <span>{event.fact_status_label}</span> : null}
                    {event.listing_status === 'denied' || event.listing_status === 'no_comment' ? (
                      <span>{event.listing_status_label}</span>
                    ) : null}
                    <span>{event.first_published_at}</span>
                    {timingText(event) ? <span>{timingText(event)}</span> : null}
                  </span>
                </summary>
                <div className="mt-2">
                {event.direction ? (
                  <div className="mt-3 space-y-1.5 text-sm leading-relaxed">
                    <p>
                      <span className="font-medium text-foreground">方向：</span>
                      <span className="text-foreground">{event.direction.summary}</span>
                    </p>
                    <p className="text-muted-foreground">{event.direction.reason}</p>
                    <p className="text-xs text-muted-foreground">{event.direction.limits}</p>
                  </div>
                ) : (
                  <p className="mt-3 text-sm leading-relaxed text-muted-foreground">{event.impact}</p>
                )}
                <p className="mt-3 text-sm leading-relaxed">
                  <span className="font-medium text-foreground">盘面：</span>
                  <span className="text-muted-foreground">{marketText(event)}</span>
                </p>
                <details className="mt-3 text-sm">
                  <summary className="cursor-pointer text-foreground underline-offset-4 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4">
                    原文、核验与来源（{event.sources.length} 条）
                  </summary>
                  <div className="mt-2 space-y-2 leading-relaxed text-muted-foreground">
                    <p className="whitespace-pre-wrap break-words">{event.fact}</p>
                    <p><span className="font-medium text-foreground">影响链：</span>{event.impact}</p>
                    {event.checkpoints.length ? (
                      <p><span className="font-medium text-foreground">待核：</span>{event.checkpoints.join('；')}</p>
                    ) : null}
                    <p><span className="font-medium text-foreground">风险：</span>{event.risk}</p>
                    <p>{event.observation}</p>
                    {event.market.stocks.map((stock) => (
                      <p key={stock.code}>
                        待核标的 {stock.name}（{stock.code}）：{stock.kind === 'broken' ? '炸板未封住' : '收盘涨停'}
                        ，{changeText(stock.change_pct)}
                        {stock.first_seal ? `，首次封板 ${stock.first_seal}` : ''}。
                      </p>
                    ))}
                    {event.first_seen_at ? (
                      <p className="text-xs">本机首次生成事件卡：{event.first_seen_at.replace('T', ' ')}</p>
                    ) : null}
                    {event.group_evidence ? (
                      <p className="text-xs">集团状态依据：{event.group_evidence}</p>
                    ) : null}
                    {event.listing_evidence ? (
                      <p className="text-xs">上市关系依据：{event.listing_evidence}</p>
                    ) : null}
                  </div>
                  <ul className="mt-2 space-y-2">
                    {event.sources.map((source, index) => (
                      <li key={`${source.published_at}-${index}`} className="break-words">
                        <span className="mr-2 text-xs text-muted-foreground">
                          {source.published_at} · {source.source_label}
                          {' · '}{source.session ?? (source.after_close ? '盘后发布' : '交易时段')}
                        </span>
                        {safeUrl(source.url) ? (
                          <a className="text-foreground underline underline-offset-4" href={safeUrl(source.url)} target="_blank" rel="noopener noreferrer">{source.title}</a>
                        ) : <span>{source.title}（原文链接未提供）</span>}
                      </li>
                    ))}
                  </ul>
                </details>
                {event.stock_clues.length ? (
                  <details className="mt-3 text-sm">
                    <summary className="cursor-pointer text-foreground underline-offset-4 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4">
                      模型关联线索（{event.stock_clues.length} 只，非已确认受益股）
                    </summary>
                    <ul className="mt-2 space-y-2 text-muted-foreground">
                      {event.stock_clues.map((stock) => (
                        <li key={stock.code}>
                          <Link className="text-foreground underline underline-offset-4" to={`/workbench/stock/${stock.code}?as_of=${asOf}&date=${events?.as_of ?? asOf}`}>
                            {stock.name}（{stock.code}）
                          </Link>
                          {stock.in_watchlist ? ' · 我的关注池命中（关系待核）' : ''}：{stock.reason}
                          <span className="block text-xs">线索依据：{stock.source_title}</span>
                        </li>
                      ))}
                    </ul>
                  </details>
                ) : null}
                </div>
              </details>
            ))}
          </div>
        )}
        {hotThemes.length ? (
          <div className="mt-4 border-t border-border pt-3">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h4 className="text-sm font-semibold text-foreground">题材热点（消息驱动，待核）</h4>
              <span className="text-[11px] text-muted-foreground">同题材覆盖个股越多越靠前 · 只作炒作线索</span>
            </div>
            {events?.hot_theme_note ? (
              <p className="mt-1 text-xs text-muted-foreground">{events.hot_theme_note}</p>
            ) : null}
            <div className="mt-2 space-y-2">
              {hotThemes.map((event) => (
                <details key={event.id} className="rounded border border-border/60 p-2">
                  <summary className="cursor-pointer break-words">
                    <span className="text-sm font-medium leading-relaxed text-foreground">{event.title}</span>
                    <span className="ml-2 inline-flex flex-wrap items-baseline gap-x-2 text-[11px] leading-relaxed text-muted-foreground">
                      <span>{event.category}</span>
                      {event.fact_status_label ? <span>{event.fact_status_label}</span> : null}
                      <span>{event.first_published_at}</span>
                      {timingText(event) ? <span>{timingText(event)}</span> : null}
                    </span>
                  </summary>
                  <div className="mt-2 space-y-1.5 text-sm leading-relaxed">
                    {event.direction ? (
                      <p>
                        <span className="font-medium text-foreground">方向：</span>
                        <span className="text-foreground">{event.direction.summary}</span>
                      </p>
                    ) : null}
                    <p className="text-muted-foreground">{event.impact}</p>
                    {event.fact ? (
                      <p className="text-xs text-muted-foreground">报道：{event.fact}</p>
                    ) : null}
                    {event.stock_clues.length ? (
                      <p className="text-xs text-muted-foreground">
                        题材线索：{event.stock_clues.map((stock) => `${stock.name}（${stock.code}）`).join('、')}
                      </p>
                    ) : null}
                    <p className="text-xs text-muted-foreground">盘面：{marketText(event)}</p>
                    <p className="text-xs text-muted-foreground">{event.observation}</p>
                    <details className="text-xs">
                      <summary className="cursor-pointer text-foreground underline-offset-4 hover:underline">
                        来源（{event.sources.length} 条）
                      </summary>
                      <ul className="mt-1 space-y-1 text-muted-foreground">
                        {event.sources.map((source, index) => (
                          <li key={`${source.published_at}-${index}`}>
                            <span className="mr-2">{source.published_at} · {source.source_label}</span>
                            {safeUrl(source.url) ? (
                              <a className="text-foreground underline underline-offset-4" href={safeUrl(source.url)} target="_blank" rel="noopener noreferrer">{source.title}</a>
                            ) : <span>{source.title}</span>}
                          </li>
                        ))}
                      </ul>
                    </details>
                  </div>
                </details>
              ))}
            </div>
          </div>
        ) : null}
        <p className="mt-4 text-xs leading-relaxed text-muted-foreground">
          方向是事件影响分析，盘面同时出现不代表因果，不构成买卖建议；题材热点是消息/传闻聚合，只作线索。
        </p>
      </Card>
    </section>
  );
}
