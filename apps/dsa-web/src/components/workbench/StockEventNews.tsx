import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Badge } from '../common';
import { workbenchApi, type WorkbenchStockEvent, type WorkbenchStockNews } from '../../api/workbench';
import { isStStockName, safeUrl } from '../../pages/workbenchDisplay';
import { ListPager } from './ListPager';

const PAGE_SIZE = 10;
const REFRESH_TITLE = '重抓关注对象与今日热榜/涨停的个股新闻并重建事件（约 30~60 秒，不做 AI 评估）';

type Filter = 'all' | 'critical' | 'catalyst' | 'order' | 'risk' | 'cancel';

const FILTER_SPECS: Array<{ key: Exclude<Filter, 'all'>; label: string }> = [
  { key: 'critical', label: '重大风险' },
  { key: 'catalyst', label: '利好催化' },
  { key: 'order', label: '订单大单' },
  { key: 'risk', label: '监管/合同风险' },
  { key: 'cancel', label: '解除/终止' },
];

function polarityVariant(event: WorkbenchStockEvent): 'danger' | 'success' | 'warning' | 'default' {
  if (event.polarity === '超级利空' || event.polarity === '利空') return 'danger';
  if (event.polarity === '利好') return 'success';
  if (event.polarity === '多空混杂' || event.polarity === '待验证') return 'warning';
  return 'default';
}

function eventTone(event: WorkbenchStockEvent): string {
  if (event.event_type === 'risk_critical') return 'border-danger/40 bg-danger/5';
  if (event.event_type === 'risk' || event.event_type === 'order_cancel' || event.event_type === 'catalyst_cancel') return 'border-warning/40 bg-warning/5';
  if (event.event_type === 'catalyst' || event.event_type === 'risk_resolved') return 'border-primary/25 bg-primary/5';
  return 'border-border/55';
}

function mergedDateRange(dates?: string[]): string {
  const days = [...new Set((dates ?? []).map((day) => String(day ?? '').slice(0, 10)).filter(Boolean))].sort();
  if (days.length < 2) return '';
  return `${days[0].slice(5)}~${days[days.length - 1].slice(5)}`;
}

function matchesFilter(event: WorkbenchStockEvent, filter: Filter): boolean {
  switch (filter) {
    case 'critical':
      return event.event_type === 'risk_critical';
    case 'catalyst':
      return event.event_type === 'catalyst';
    case 'order':
      return event.event_type === 'order_big' || event.event_type === 'order';
    case 'risk':
      return event.event_type === 'risk';
    case 'cancel':
      return event.event_type === 'order_cancel' || event.event_type === 'catalyst_cancel' || event.event_type === 'risk_resolved';
    default:
      return true;
  }
}

export function StockEventNews({
  section,
  asOf,
  day,
  onUpdated,
}: {
  section?: WorkbenchStockNews;
  asOf: string;
  day: string;
  onUpdated?: (next: WorkbenchStockNews) => void;
}) {
  const [filter, setFilter] = useState<Filter>('all');
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const events = useMemo(
    () => (section?.collected_events ?? []).filter((event) => !isStStockName(event.name)),
    [section],
  );
  const filtered = useMemo(() => events.filter((event) => matchesFilter(event, filter)), [events, filter]);
  const conflictCodes = useMemo(() => {
    const negative = new Set<string>();
    const positive = new Set<string>();
    for (const event of events) {
      if (['risk_critical', 'risk', 'order_cancel', 'catalyst_cancel'].includes(event.event_type)) {
        negative.add(event.code);
      } else if (['catalyst', 'order_big', 'order', 'risk_resolved'].includes(event.event_type)) {
        positive.add(event.code);
      }
    }
    return new Set([...negative].filter((code) => positive.has(code)));
  }, [events]);
  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(Math.max(1, page), pageCount);
  const visible = filtered.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);
  const ai = section?.event_ai;
  const criticalCount = events.filter((item) => item.event_type === 'risk_critical').length;
  const catalystCount = events.filter((item) => item.event_type === 'catalyst').length;
  const orderCount = events.filter((item) => matchesFilter(item, 'order')).length;
  const priorityCount = events.filter((item) => matchesFilter(item, 'critical') || matchesFilter(item, 'catalyst')).length;
  const eligible = ai?.eligible ?? priorityCount;
  const covered = ai?.covered ?? 0;
  const needsAi = events.length > 0 && (ai?.status !== 'ready' || covered < eligible);

  const runRefresh = async () => {
    if (refreshing) return;
    setRefreshing(true);
    setError(null);
    try {
      const result = await workbenchApi.refreshStockEvents(day || undefined);
      if (result.stock_news) onUpdated?.(result.stock_news);
      if (!result.ok) {
        setError(result.reason || '个股快讯刷新失败');
      } else if ((result.errors?.length ?? 0) > 0) {
        setError(`部分股票抓取失败：${result.errors!.slice(0, 2).join('；')}`);
      } else if ((result.remaining ?? 0) > 0) {
        setError(`本轮已刷新 ${result.refreshed ?? 0} 只，剩余 ${result.remaining} 只受时间预算限制未刷新`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '个股快讯刷新失败');
    } finally {
      setRefreshing(false);
    }
  };

  if (!section) return null;
  if (events.length === 0) {
    return (
      <div className="mb-3 rounded-md border border-border/60 px-3 py-2 text-xs text-muted-foreground">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-foreground">采集股票事件</span>
          <span>
            {section.collected_status === 'error'
              ? (section.collected_reason || '事件快讯生成失败')
              : '本次采集的股票快讯里没有识别到立案/被抓、订单/大单、授权/许可等事件。'}
          </span>
          <button
            type="button"
            onClick={() => void runRefresh()}
            disabled={refreshing}
            title={REFRESH_TITLE}
            className="ml-auto rounded border border-input px-2 py-0.5 text-xs hover:bg-accent disabled:cursor-not-allowed disabled:opacity-50"
          >
            {refreshing ? '刷新中…' : '刷新个股快讯'}
          </button>
        </div>
        {error ? <p role="alert" className="mt-1 text-xs text-danger">{error}</p> : null}
      </div>
    );
  }

  const runAi = async () => {
    if (loading) return;
    setLoading(true);
    setError(null);
    try {
      const result = await workbenchApi.stockNewsAi({ date: day || undefined });
      if (result.stock_news) onUpdated?.(result.stock_news);
      if (!result.ok) setError(result.reason || 'AI 分析失败');
      else if (result.stock_news?.event_ai?.status === 'unavailable') {
        setError(result.stock_news.event_ai.reason || '模型不可用，保留规则分析');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'AI 分析失败');
    } finally {
      setLoading(false);
    }
  };

  const filterChips = [
    { key: 'all' as const, label: '全部', count: events.length },
    ...FILTER_SPECS.map((spec) => ({
      ...spec,
      count: events.filter((item) => matchesFilter(item, spec.key)).length,
    })).filter((spec) => spec.count > 0),
  ];

  return (
    <div className="mb-1 rounded-md border border-border/60 p-2.5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="text-sm font-medium text-foreground">采集股票事件</span>
        <span className="text-xs text-muted-foreground">
          采集 {section.collected_scanned ?? 0} 只 · 事件 {events.length} 条
          {criticalCount > 0 ? ` · 重大风险 ${criticalCount}` : ''}
          {catalystCount > 0 ? ` · 利好催化 ${catalystCount}` : ''}
          {orderCount > 0 ? ` · 订单/大单 ${orderCount}` : ''}
        </span>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void runRefresh()}
            disabled={refreshing || loading}
            title={REFRESH_TITLE}
            className="rounded border border-input px-2 py-0.5 text-xs hover:bg-accent disabled:cursor-not-allowed disabled:opacity-50"
          >
            {refreshing ? '刷新中…' : '刷新个股快讯'}
          </button>
          {needsAi ? (
            <button
              type="button"
              onClick={() => void runAi()}
              disabled={loading || refreshing}
              className="rounded border border-input px-2 py-0.5 text-xs text-primary hover:bg-accent disabled:cursor-not-allowed disabled:opacity-50"
            >
              {loading
                ? 'AI 分析中…'
                : covered > 0 && covered < eligible
                  ? `AI 补齐事件（${eligible - covered}）`
                  : `AI 分析事件（${eligible}）`}
            </button>
          ) : null}
        </div>
      </div>

      {events.length > 0 ? (
        <>
          <div className="mt-2 flex flex-wrap items-center gap-1">
            {filterChips.map((item) => {
              const active = filter === item.key;
              return (
                <button
                  key={item.key}
                  type="button"
                  className={`rounded-full border px-2 py-0.5 text-xs ${
                    active
                      ? 'border-primary/60 bg-primary/10 text-primary'
                      : 'border-border text-muted-foreground hover:bg-accent'
                  }`}
                  onClick={() => {
                    setFilter(item.key);
                    setPage(1);
                  }}
                >
                  {item.label} {item.count}
                </button>
              );
            })}
            <span className="ml-auto text-[11px] text-muted-foreground">
              {ai?.status === 'ready'
                ? `AI 已分析 ${covered}/${eligible}（critical 与近期利好催化）${ai.model ? ` · ${ai.model}` : ''}${ai.generated_at ? ` · ${ai.generated_at.slice(5, 16).replace('T', ' ')}` : ''}`
                : ai?.status === 'unavailable'
                  ? (ai.reason || '模型不可用，保留规则分析')
                  : `规则分析已生成；AI 只补充 critical 与近期利好催化（${eligible} 条）`}
            </span>
          </div>
          {events.some((event) => event.polarity === '待验证') ? (
            <p className="mt-1 text-[11px] text-muted-foreground">
              「待验证」= 已确认公告/快讯里的事件本身（发生什么事），但金额占营收、毛利率、生效与回款/审批进展尚未核对，系统不会自动改成「已验证」；已签署 / 落地只是进展阶段，不等于业绩已确认。
            </p>
          ) : null}
          {error ? <p role="alert" className="mt-1 text-xs text-danger">{error}</p> : null}

          {filtered.length === 0 ? (
            <p className="mt-2 text-xs text-muted-foreground">当前筛选下没有采集事件。</p>
          ) : (
            <ul className="mt-2 space-y-2">
              {visible.map((event) => {
                const url = safeUrl(event.url || null);
                const mergedRange = mergedDateRange(event.merged_dates);
                return (
                  <li key={event.event_id} className={`rounded border px-2.5 py-2 text-xs ${eventTone(event)}`}>
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <Badge
                        variant={polarityVariant(event)}
                        title={
                          event.polarity === '待验证'
                            ? '待验证：事件本身已确认（公告/快讯标题），但金额占营收、毛利率、生效与回款/审批进展尚未核对；系统不会自动改成「已验证」，已签署 / 落地只是进展阶段。'
                            : undefined
                        }
                      >
                        {event.polarity}
                      </Badge>
                      <Badge
                        variant={
                          event.event_type === 'risk_critical'
                            ? 'danger'
                            : event.event_type === 'risk_resolved'
                              ? (event.polarity === '利好' ? 'success' : 'default')
                              : event.event_type.startsWith('order') || event.event_type === 'catalyst'
                                ? 'info'
                                : 'warning'
                        }
                      >
                        {event.event_label}
                      </Badge>
                      {conflictCodes.has(event.code) ? (
                        <Badge variant="warning" title="同一只股票同时存在利好与利空事件，请分别核对">
                          多空并存
                        </Badge>
                      ) : null}
                      {(event.merged_count ?? 0) > 1 ? (
                        <span className="text-muted-foreground">
                          合并 {event.merged_count} 条{mergedRange ? `（${mergedRange}）` : ''}
                        </span>
                      ) : null}
                      {(event.merged_market_count ?? 0) > 0 ? (
                        <span
                          className="text-muted-foreground"
                          title={event.market_refs?.map((ref) => `${ref.published_at?.slice(11, 16) ?? ''} ${ref.title ?? ''}`).join('\n')}
                        >
                          含市场快讯 {event.merged_market_count} 条
                        </span>
                      ) : null}
                      {event.catalyst_stage ? <span className="text-muted-foreground">{event.catalyst_stage}</span> : null}
                      <Link
                        className="font-medium text-primary hover:underline"
                        to={`/workbench/stock/${event.code}?as_of=${asOf}&date=${day}`}
                      >
                        {event.name} {event.code}
                      </Link>
                      <span className="text-muted-foreground">{event.date}</span>
                      {event.order_amount_yi != null ? (
                        <span className="text-muted-foreground">金额约 {event.order_amount_yi.toFixed(2)} 亿</span>
                      ) : null}
                      <span className="text-muted-foreground">{event.source}</span>
                    </div>
                    <p className="mt-1 text-sm leading-relaxed text-foreground">
                      {url ? (
                        <a className="hover:text-primary hover:underline" href={url} target="_blank" rel="noreferrer">
                          {event.title}
                        </a>
                      ) : event.title}
                    </p>
                    {event.market_refs?.length ? (
                      <ul className="mt-1 space-y-0.5 border-l-2 border-border pl-2 text-muted-foreground">
                        {event.market_refs.map((ref, index) => (
                          <li key={`${ref.url ?? ref.title ?? 'ref'}-${index}`}>
                            <span className="mr-1">市场快讯</span>
                            {ref.polarity ? <span className="mr-1">[{ref.polarity}]</span> : null}
                            {ref.url ? (
                              <a className="hover:text-primary hover:underline" href={ref.url} target="_blank" rel="noreferrer">
                                {ref.title}
                              </a>
                            ) : ref.title}
                            {ref.published_at ? (
                              <span className="ml-1 opacity-70">{ref.published_at.slice(11, 16)}</span>
                            ) : null}
                          </li>
                        ))}
                      </ul>
                    ) : null}
                    {event.analysis ? (
                      <p className="mt-1 leading-relaxed text-muted-foreground">规则：{event.analysis}</p>
                    ) : null}
                    {event.ai_analysis ? (
                      <p className="mt-1 leading-relaxed text-foreground">
                        <span className="mr-1 font-medium text-primary">AI：</span>
                        {event.ai_analysis}
                      </p>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          )}
          <ListPager
            page={safePage}
            pageCount={pageCount}
            total={filtered.length}
            unit="条"
            onPageChange={setPage}
          />
        </>
      ) : null}

      {(section.collected_limitations?.length ?? 0) > 0 ? (
        <details className="mt-2 text-[11px] text-muted-foreground">
          <summary className="cursor-pointer">采集范围与口径</summary>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {section.collected_limitations?.map((item) => <li key={item}>{item}</li>)}
          </ul>
        </details>
      ) : null}
    </div>
  );
}
