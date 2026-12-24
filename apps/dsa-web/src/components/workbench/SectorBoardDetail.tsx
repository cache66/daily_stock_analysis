import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import type {
  WorkbenchSectorDetail,
  WorkbenchSectorDetailStock,
  WorkbenchSectorKlineBar,
} from '../../api/workbench';
import { workbenchApi } from '../../api/workbench';

function fmtPct(value?: number | null, digits = 1): string {
  if (value == null || Number.isNaN(value)) return '—';
  return `${value > 0 ? '+' : ''}${value.toFixed(digits)}%`;
}

function fmtPlainPct(value?: number | null, digits = 1): string {
  if (value == null || Number.isNaN(value)) return '—';
  return `${value.toFixed(digits)}%`;
}

function fmtPrice(value?: number | null): string {
  if (value == null || Number.isNaN(value)) return '—';
  return value.toFixed(2);
}

function pctTone(value?: number | null): string {
  if (value == null || Number.isNaN(value) || value === 0) return 'text-foreground';
  return value > 0 ? 'text-rose-600 dark:text-rose-400' : 'text-emerald-600 dark:text-emerald-400';
}

function statusTone(status: string): string {
  if (status.includes('持续')) return 'text-emerald-700 dark:text-emerald-400';
  if (status.includes('升温')) return 'text-amber-600 dark:text-amber-400';
  if (status.includes('调整') || status.includes('间歇')) return 'text-sky-700 dark:text-sky-400';
  return 'text-muted-foreground';
}

function tagTone(tag: string): string {
  if (tag === '走强') return 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300';
  if (tag.includes('业绩')) return 'bg-amber-500/10 text-amber-700 dark:text-amber-300';
  if (tag === '热榜') return 'bg-sky-500/10 text-sky-700 dark:text-sky-300';
  return 'bg-muted text-muted-foreground';
}

function windowText(
  windows: Record<string, { strong_days?: number; days?: number }> | undefined,
  key: string,
): string {
  const win = windows?.[key];
  return `${win?.strong_days ?? 0}/${win?.days ?? 0}`;
}

/** 个股 30 日前复权日 K：红涨绿跌，不画日期轴。 */
function Kline30({ bars }: { bars?: WorkbenchSectorKlineBar[] }) {
  const rows = bars ?? [];
  if (rows.length < 2) {
    return <span className="text-[11px] text-muted-foreground">近 30 日 K 线不足</span>;
  }
  const width = 244;
  const height = 64;
  const padding = 2;
  const low = Math.min(...rows.map((bar) => bar[2]));
  const high = Math.max(...rows.map((bar) => bar[1]));
  const span = high - low || 1;
  const slot = (width - padding * 2) / rows.length;
  const bodyWidth = Math.max(1.4, slot * 0.58);
  const y = (value: number) => height - padding - ((value - low) / span) * (height - padding * 2);
  return (
    <svg
      data-testid="sector-stock-kline"
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      className="shrink-0"
      role="img"
      aria-label="近30日K线"
    >
      {rows.map(([open, candleHigh, candleLow, close], index) => {
        const center = padding + (index + 0.5) * slot;
        const openY = y(open);
        const closeY = y(close);
        const up = close >= open;
        return (
          <g key={index} className={up ? 'text-rose-500' : 'text-emerald-500'}>
            <line
              x1={center}
              x2={center}
              y1={y(candleHigh)}
              y2={y(candleLow)}
              stroke="currentColor"
              strokeWidth={0.8}
            />
            <rect
              x={center - bodyWidth / 2}
              y={Math.min(openY, closeY)}
              width={bodyWidth}
              height={Math.max(1, Math.abs(openY - closeY))}
              fill="currentColor"
            />
          </g>
        );
      })}
    </svg>
  );
}

function StockCard({
  stock,
  asOf,
  kind,
}: {
  stock: WorkbenchSectorDetailStock;
  asOf: string;
  kind: 'industry' | 'concept';
}) {
  const code = stock.code || '';
  const name = stock.name || code || '—';
  const kline = stock.kline ?? [];
  const tags = stock.tags ?? [];
  const earnings = stock.earnings;
  const hotDays = stock.hot_days ?? (kind === 'concept' ? stock.days : undefined);
  const bestRank = stock.best_rank ?? stock.rank;
  const link = code
    ? `/workbench/stock/${code}?as_of=${encodeURIComponent(asOf)}`
    : null;
  const klineHigh = kline.length ? Math.max(...kline.map((bar) => bar[1])) : null;
  const klineLow = kline.length ? Math.min(...kline.map((bar) => bar[2])) : null;
  return (
    <article
      data-testid="sector-detail-stock"
      className="rounded-lg border border-border/70 bg-background/35 p-2.5"
    >
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        {link ? (
          <Link to={link} className="font-semibold text-primary hover:underline">
            {name}
            {code ? (
              <span className="ml-1 text-xs font-normal text-muted-foreground tabular-nums">
                {code}
              </span>
            ) : null}
          </Link>
        ) : (
          <span className="font-semibold text-foreground">{name}</span>
        )}
        {stock.elastic ? (
          <span className="rounded bg-amber-100 px-1 text-[10px] text-amber-700 dark:bg-amber-500/15 dark:text-amber-300">
            300弹性
          </span>
        ) : null}
        {tags.map((tag) => (
          <span key={tag} className={`rounded px-1 text-[10px] ${tagTone(tag)}`}>
            {tag}
          </span>
        ))}
        {stock.strength_score != null ? (
          <span className="ml-auto text-[11px] text-muted-foreground tabular-nums">
            强度 {stock.strength_score.toFixed(1)}
          </span>
        ) : null}
      </div>

      <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-xs tabular-nums">
        <span>
          今日{' '}
          <b className={pctTone(stock.change_pct)}>{fmtPct(stock.change_pct)}</b>
        </span>
        <span>
          3日 <b className={pctTone(stock.ret3)}>{fmtPct(stock.ret3)}</b>
        </span>
        <span>
          5日 <b className={pctTone(stock.ret5)}>{fmtPct(stock.ret5)}</b>
        </span>
        <span>
          10日 <b className={pctTone(stock.ret10)}>{fmtPct(stock.ret10)}</b>
        </span>
        <span>
          20日 <b className={pctTone(stock.ret20)}>{fmtPct(stock.ret20)}</b>
        </span>
      </div>

      <div className="mt-2 flex flex-wrap items-end gap-x-3 gap-y-1.5">
        <div className="space-y-0.5">
          <Kline30 bars={kline} />
          {kline.length >= 2 ? (
            <p className="text-[10px] text-muted-foreground tabular-nums">
              近 30 日 K（{kline.length} 根）· 高 {fmtPrice(klineHigh)} / 低{' '}
              {fmtPrice(klineLow)}
            </p>
          ) : null}
        </div>
        <div className="min-w-[11rem] flex-1 space-y-0.5 text-[11px] leading-relaxed text-muted-foreground">
          {stock.latest_date ? (
            <p>
              最新 {stock.latest_date} 收盘{' '}
              <span className="text-foreground tabular-nums">{fmtPrice(stock.close)}</span>
            </p>
          ) : null}
          {earnings?.report_date ? (
            <p>
              业绩 {earnings.report_date}：营收同比 {fmtPct(earnings.revenue_yoy)} · 净利同比{' '}
              {fmtPct(earnings.profit_yoy)} · ROE {fmtPlainPct(earnings.roe)}
            </p>
          ) : null}
          {kind === 'concept' && (hotDays != null || bestRank != null || stock.heat != null) ? (
            <p>
              热榜 {hotDays ?? 0} 天
              {bestRank != null ? ` · 最高 #${bestRank}` : ''}
              {stock.heat != null ? ` · 概念热度 ${stock.heat}` : ''}
            </p>
          ) : null}
          {kind === 'industry' &&
          (stock.limit_up_days != null || stock.boards != null || stock.hot_days != null) ? (
            <p>
              近 20 日涨停 {stock.limit_up_days ?? 0} 天
              {stock.boards != null ? ` · 最高 ${stock.boards} 板` : ''}
              {stock.limit_stat ? ` · ${stock.limit_stat}` : ''}
              {stock.hot_days ? ` · 热榜 ${stock.hot_days} 天` : ''}
            </p>
          ) : null}
        </div>
      </div>
    </article>
  );
}

function DetailHeader({ data }: { data: WorkbenchSectorDetail }) {
  const board = data.board;
  const windows = board?.windows;
  return (
    <div className="mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1">
      <h4 className="text-sm font-semibold text-foreground">
        {data.kind === 'concept' ? '概念' : '行业'} · {data.name}
      </h4>
      {board?.status ? (
        <span className={`text-xs font-medium ${statusTone(board.status)}`}>{board.status}</span>
      ) : null}
      {board?.persistence_score != null ? (
        <span className="text-xs text-muted-foreground tabular-nums">
          持续分 {board.persistence_score.toFixed(1)}
        </span>
      ) : null}
      <span className="text-xs text-muted-foreground tabular-nums">
        3日 {windowText(windows, '3')} · 5日 {windowText(windows, '5')} · 10日{' '}
        {windowText(windows, '10')} · 20日 {windowText(windows, '20')}
      </span>
      {(board?.watch_labels ?? []).map((label) => (
        <span key={label} className="rounded bg-primary/10 px-1 text-[10px] text-primary">
          {label}
        </span>
      ))}
      {(board?.catalysts ?? []).map((label) => (
        <span
          key={label}
          className="rounded bg-amber-100 px-1 text-[10px] text-amber-700 dark:bg-amber-500/15 dark:text-amber-300"
        >
          {label}
        </span>
      ))}
    </div>
  );
}

export function SectorBoardDetail({
  kind,
  name,
  asOf,
  onBack,
}: {
  kind: 'industry' | 'concept';
  name: string;
  asOf: string;
  onBack: () => void;
}) {
  const [data, setData] = useState<WorkbenchSectorDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    workbenchApi
      .getSectorDetail(kind, name, asOf)
      .then((result) => {
        if (cancelled) return;
        setData(result);
        setLoading(false);
      })
      .catch((exc) => {
        if (cancelled) return;
        setError(exc instanceof Error ? exc.message : String(exc));
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [kind, name, asOf, reloadKey]);

  const stocks = data?.stocks ?? [];
  return (
    <section
      aria-label={`${kind === 'concept' ? '概念' : '行业'}板块详情`}
      className="mt-2"
    >
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={onBack}
          className="rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground hover:bg-muted"
        >
          ← 返回板块列表
        </button>
        <span className="text-xs text-muted-foreground">
          {data?.as_of ?? asOf} · 点击个股名进入个股页
        </span>
      </div>

      {loading && !data ? (
        <p className="mt-3 text-sm text-muted-foreground">正在加载个股与 30 日 K 线…</p>
      ) : null}
      {error ? (
        <div
          role="alert"
          className="mt-2 flex flex-wrap items-center gap-2 rounded-md border border-danger/40 bg-danger/10 px-2.5 py-2 text-xs text-danger"
        >
          加载失败：{error}
          <button
            type="button"
            onClick={() => {
              setLoading(true);
              setError(null);
              setReloadKey((value) => value + 1);
            }}
            className="underline"
          >
            重试
          </button>
        </div>
      ) : null}

      {data ? (
        data.status === 'ok' ? (
          <>
            <DetailHeader data={data} />
            <p className="mt-1 text-xs text-muted-foreground">
              近 20 日候选 {data.candidate_count ?? 0} 只 · 符合走势过滤{' '}
              {data.stock_count ?? stocks.length} 只
              {stocks.length < (data.stock_count ?? stocks.length)
                ? `（展示前 ${stocks.length} 只）`
                : ''}
              · 已剔除 ST/退、北交所/科创板与近 3 日明显走弱；按走势、热榜、业绩综合排序。
            </p>
            {stocks.length ? (
              <div className="mt-2 grid gap-2 lg:grid-cols-2">
                {stocks.map((stock, index) => (
                  <StockCard
                    key={stock.code || `${stock.name || 'stock'}-${index}`}
                    stock={stock}
                    asOf={data.as_of ?? asOf}
                    kind={kind}
                  />
                ))}
              </div>
            ) : (
              <p className="mt-3 text-sm text-muted-foreground">
                当前没有同时满足近期走势过滤的个股（候选 {data.candidate_count ?? 0} 只）；不拿弱势票填充。
              </p>
            )}
            {(data.limitations ?? []).length > 0 ? (
              <details className="mt-2 text-[11px] text-muted-foreground">
                <summary className="cursor-pointer">口径与限制</summary>
                <ul className="mt-1 space-y-0.5 pl-4">
                  {(data.limitations ?? []).map((item) => (
                    <li key={item}>· {item}</li>
                  ))}
                </ul>
              </details>
            ) : null}
          </>
        ) : (
          <p className="mt-3 text-sm text-muted-foreground">
            {data.reason ?? data.limitations?.[0] ?? '当前没有可用的板块详情'}
          </p>
        )
      ) : null}
    </section>
  );
}
