import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Badge } from '../common';
import { workbenchApi, type WorkbenchStockEvent, type WorkbenchStockNews } from '../../api/workbench';
import { safeUrl } from '../../pages/workbenchDisplay';
import { ListPager } from './ListPager';
import { StockRiskBadge } from './StockRiskBadge';

const PAGE_SIZE = 10;

type Filter = 'all' | 'risk' | 'order';

function polarityVariant(event: WorkbenchStockEvent): 'danger' | 'success' | 'warning' | 'default' {
  if (event.polarity === '超级利空' || event.polarity === '利空') return 'danger';
  if (event.polarity === '利好') return 'success';
  if (event.polarity === '多空混杂' || event.polarity === '待验证') return 'warning';
  return 'default';
}

function eventTone(event: WorkbenchStockEvent): string {
  if (event.event_type === 'risk_critical') return 'border-danger/40 bg-danger/5';
  if (event.event_type === 'risk' || event.event_type === 'order_cancel' || event.event_type === 'catalyst_cancel') return 'border-warning/40 bg-warning/5';
  if (event.event_type === 'catalyst') return 'border-primary/25 bg-primary/5';
  return 'border-border/55';
}

function matchesFilter(event: WorkbenchStockEvent, filter: Filter): boolean {
  if (filter === 'risk') {
    return event.event_type === 'risk_critical' || event.event_type === 'risk' || event.event_type === 'order_cancel';
  }
  if (filter === 'order') return event.event_type === 'order_big' || event.event_type === 'order' || event.event_type === 'catalyst';
  return true;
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
  const [error, setError] = useState<string | null>(null);

  const events = useMemo(() => section?.collected_events ?? [], [section]);
  const riskCodes = useMemo(() => Object.values(section?.risk_codes ?? {}), [section]);
  const counts = section?.collected_counts ?? {};
  const filtered = useMemo(() => events.filter((event) => matchesFilter(event, filter)), [events, filter]);
  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(Math.max(1, page), pageCount);
  const visible = filtered.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);
  const ai = section?.event_ai;
  const criticalCount = counts.risk_critical ?? events.filter((item) => item.event_type === 'risk_critical').length;
  const orderCount = (counts.order_big ?? 0) + (counts.order ?? 0);

  if (!section) return null;
  if (events.length === 0 && criticalCount === 0 && riskCodes.length === 0) {
    return (
      <div className="mb-3 rounded-md border border-border/60 px-3 py-2 text-xs text-muted-foreground">
        <span className="font-medium text-foreground">采集股票事件</span>
        <span className="ml-2">
          {section.collected_status === 'error'
            ? (section.collected_reason || '事件快讯生成失败')
            : '本次采集的股票快讯里没有识别到立案/被抓/订单/大单事件。'}
        </span>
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

  return (
    <div className="mb-4 rounded-md border border-border/60 p-2.5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="text-sm font-medium text-foreground">采集股票事件</span>
        <span className="text-xs text-muted-foreground">
          采集 {section.collected_scanned ?? 0} 只 · 事件 {events.length} 条
          {criticalCount > 0 ? ` · 重大风险 ${criticalCount}` : ''}
          {orderCount > 0 ? ` · 订单/大单 ${orderCount}` : ''}
          {(counts.catalyst ?? events.filter((item) => item.event_type === 'catalyst').length) > 0
            ? ` · 利好催化 ${counts.catalyst ?? events.filter((item) => item.event_type === 'catalyst').length}`
            : ''}
        </span>
        {events.length > 0 ? (
          <button
            type="button"
            onClick={() => void runAi()}
            disabled={loading}
            className="ml-auto rounded border border-input px-2 py-0.5 text-xs text-primary hover:bg-accent disabled:cursor-not-allowed disabled:opacity-50"
          >
            {loading ? 'AI 分析中…' : `AI 分析事件（${ai?.eligible ?? events.length}）`}
          </button>
        ) : null}
      </div>

      {riskCodes.length > 0 ? (
        <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 rounded border border-danger/30 bg-danger/5 px-2 py-1.5 text-xs">
          <span className="font-medium text-danger">重大风险票（其它策略选到也会标红）：</span>
          {riskCodes.slice(0, 12).map((risk) => (
            <span key={risk.code} className="inline-flex items-center gap-1">
              <Link
                className="text-primary hover:underline"
                to={`/workbench/stock/${risk.code}?as_of=${asOf}&date=${day}`}
              >
                {risk.name || risk.code} {risk.code}
              </Link>
              <StockRiskBadge risk={risk} />
            </span>
          ))}
          {riskCodes.length > 12 ? <span className="text-muted-foreground">等 {riskCodes.length} 只</span> : null}
        </div>
      ) : null}

      {events.length > 0 ? (
        <>
          <div className="mt-2 flex flex-wrap items-center gap-1">
            {[
              { key: 'all' as const, label: `全部 ${events.length}` },
              { key: 'risk' as const, label: `风险/解除 ${events.filter((item) => matchesFilter(item, 'risk')).length}` },
              { key: 'order' as const, label: `订单/利好 ${events.filter((item) => matchesFilter(item, 'order')).length}` },
            ].map((item) => {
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
                  {item.label}
                </button>
              );
            })}
            <span className="ml-auto text-[11px] text-muted-foreground">
              {ai?.status === 'ready'
                ? `AI 已分析 ${ai.covered ?? 0}/${ai.eligible ?? 0}${ai.model ? ` · ${ai.model}` : ''}${ai.generated_at ? ` · ${ai.generated_at.slice(5, 16).replace('T', ' ')}` : ''}`
                : ai?.status === 'unavailable'
                  ? (ai.reason || '模型不可用，保留规则分析')
                  : '规则分析已生成；点 AI 分析可补充业绩/风险含义'}
            </span>
          </div>
          {error ? <p role="alert" className="mt-1 text-xs text-danger">{error}</p> : null}

          <ul className="mt-2 space-y-2">
            {visible.map((event) => {
              const url = safeUrl(event.url || null);
              return (
                <li key={event.event_id} className={`rounded border px-2.5 py-2 text-xs ${eventTone(event)}`}>
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <Badge variant={polarityVariant(event)}>{event.polarity}</Badge>
                    <Badge variant={event.event_type === 'risk_critical' ? 'danger' : event.event_type.startsWith('order') || event.event_type === 'catalyst' ? 'info' : 'warning'}>
                      {event.event_label}
                    </Badge>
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
