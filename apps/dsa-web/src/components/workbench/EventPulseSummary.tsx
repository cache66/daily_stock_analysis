import { Link } from 'react-router-dom';
import { Badge } from '../common';
import type { WorkbenchStockEvent, WorkbenchStockNews } from '../../api/workbench';
import { isStStockName } from '../../pages/workbenchDisplay';

function collectStocks(
  events: WorkbenchStockEvent[],
  match: (event: WorkbenchStockEvent) => boolean,
  limit: number,
): { total: number; rows: WorkbenchStockEvent[] } {
  const sorted = events
    .filter(match)
    .sort((left, right) => {
      const dateOrder = String(right.date || '').localeCompare(String(left.date || ''));
      if (dateOrder !== 0) return dateOrder;
      return String(right.published_at || '').localeCompare(String(left.published_at || ''));
    });
  const seen = new Set<string>();
  const rows: WorkbenchStockEvent[] = [];
  for (const event of sorted) {
    if (!event.code || seen.has(event.code)) continue;
    seen.add(event.code);
    if (rows.length < limit) rows.push(event);
  }
  return { total: seen.size, rows };
}

function openStockNewsDetails() {
  const node = document.getElementById('stock-news');
  if (!(node instanceof HTMLDetailsElement)) {
    node?.scrollIntoView?.({ block: 'start' });
    return;
  }
  if (!node.open) {
    // 名单在展开后才挂载，等页面有足够高度后再对齐锚点。
    node.addEventListener('toggle', () => {
      requestAnimationFrame(() => node.scrollIntoView?.({ block: 'start' }));
    }, { once: true });
    node.open = true;
    return;
  }
  node.scrollIntoView?.({ block: 'start' });
}

function SummaryGroup({
  tone,
  label,
  stocks,
  asOf,
  day,
}: {
  tone: 'danger' | 'success';
  label: string;
  stocks: { total: number; rows: WorkbenchStockEvent[] };
  asOf: string;
  day: string;
}) {
  if (stocks.total === 0) return null;
  return (
    <span className="inline-flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
      <Badge variant={tone}>
        {label} {stocks.total} 只
      </Badge>
      {stocks.rows.map((event) => (
        <Link
          key={event.code}
          className="text-primary hover:underline"
          title={`${event.name || event.code} ${event.code} · ${event.event_label} · ${event.date}`}
          to={`/workbench/stock/${event.code}?as_of=${asOf}&date=${day}`}
        >
          {event.name || event.code}
        </Link>
      ))}
      {stocks.total > stocks.rows.length ? <span className="text-muted-foreground">等</span> : null}
    </span>
  );
}

export function EventPulseSummary({
  section,
  asOf,
  day,
}: {
  section?: WorkbenchStockNews;
  asOf: string;
  day: string;
}) {
  const events = (section?.collected_events ?? []).filter((event) => !isStStockName(event.name));
  if (!section || events.length === 0) return null;
  const critical = collectStocks(events, (event) => event.event_type === 'risk_critical', 3);
  const catalysts = collectStocks(events, (event) => event.event_type === 'catalyst', 4);
  if (critical.total === 0 && catalysts.total === 0) return null;

  return (
    <section
      aria-label="风险与催化摘要"
      title="来自采集股票事件（展示窗口内的近 14 天快照）；重大风险在近 90 天采集快照内会传播到其它策略行标红"
      className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-md border border-border/60 bg-muted/30 px-2.5 py-2 text-xs"
    >
      <SummaryGroup tone="danger" label="重大风险" stocks={critical} asOf={asOf} day={day} />
      <SummaryGroup tone="success" label="利好催化" stocks={catalysts} asOf={asOf} day={day} />
      <button
        type="button"
        className="ml-auto shrink-0 text-primary hover:underline"
        onClick={openStockNewsDetails}
      >
        查看事件明细
      </button>
    </section>
  );
}
