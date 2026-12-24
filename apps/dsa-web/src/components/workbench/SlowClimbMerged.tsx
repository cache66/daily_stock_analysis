import { useMemo, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Badge } from '../common';
import type { WorkbenchSlowClimb, WorkbenchSlowClimbRow, WorkbenchStockRisk } from '../../api/workbench';
import { CandleSparkline, Sparkline } from './Sparklines';
import { ListPager } from './ListPager';
import { StockRiskBadge } from './StockRiskBadge';

type SortKey = 'performance' | 'day_chg' | 'profit_yoy' | 'roe' | 'chg20' | 'drawdown' | 'win_rate';
type ScopeKey = 'all' | 'qualified' | 'both' | 'slow_climb' | 'moat';

const PREVIEW_ROWS = 20;
const GRADE_ORDER: Record<string, number> = { A: 0, B: 1, 'B?': 1.5, C: 2, D: 3 };
const SORT_OPTIONS: Array<{ key: SortKey; label: string }> = [
  { key: 'performance', label: '业绩优先（有业绩在前）' },
  { key: 'day_chg', label: '当天收盘涨跌（高→低）' },
  { key: 'profit_yoy', label: '净利同比（高→低）' },
  { key: 'roe', label: 'ROE（高→低）' },
  { key: 'chg20', label: '20 日涨幅（高→低）' },
  { key: 'drawdown', label: '60 日回撤（小→大）' },
  { key: 'win_rate', label: '下跌日抗跌率（高→低）' },
];
const SCOPE_OPTIONS: Array<{ key: ScopeKey; label: string }> = [
  { key: 'all', label: '全部（合并）' },
  { key: 'qualified', label: '有业绩（通过业绩资格）' },
  { key: 'both', label: '双重重合' },
  { key: 'slow_climb', label: '小涨连绵' },
  { key: 'moat', label: '逆势慢牛' },
];

function num(value?: number | null, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return value.toFixed(digits);
}

function signed(value?: number | null, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `${value >= 0 ? '+' : ''}${value.toFixed(digits)}`;
}

function gradeVariant(row: WorkbenchSlowClimbRow): 'success' | 'info' | 'warning' | 'default' {
  if (row.grade === 'A') return 'success';
  if (row.grade === 'B') return 'info';
  if (row.grade === 'B?' || row.grade === 'C') return 'warning';
  return 'default';
}

function statusVariant(status?: string | null): 'default' | 'warning' {
  return status === '趋势转弱' || status === '资格失效' ? 'warning' : 'default';
}

function rowMatchesScope(row: WorkbenchSlowClimbRow, scope: ScopeKey): boolean {
  if (scope === 'qualified') return Boolean(row.business?.qualified);
  if (scope === 'both') return Boolean(row.is_slow_climb && row.is_moat);
  if (scope === 'slow_climb') return Boolean(row.is_slow_climb);
  if (scope === 'moat') return Boolean(row.is_moat);
  return true;
}

function numberOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function dayChangePct(row: WorkbenchSlowClimbRow): number | null {
  const direct = numberOrNull(row.price?.day_chg_pct);
  if (direct !== null) return direct;
  const bars = row.slow?.spark_bars?.length ? row.slow.spark_bars : row.spark_bars;
  if (!bars || bars.length < 2) return null;
  const last = numberOrNull(bars[bars.length - 1]?.[3]);
  const prev = numberOrNull(bars[bars.length - 2]?.[3]);
  if (last === null || prev === null || prev <= 0) return null;
  return Math.round((last / prev - 1) * 10000) / 100;
}

function sortRows(rows: WorkbenchSlowClimbRow[], key: SortKey): WorkbenchSlowClimbRow[] {
  const prepared = rows.map((row, index) => ({ row, index }));
  const compareNullableDesc = (a: number | null, b: number | null): number => {
    if (a === null && b === null) return 0;
    if (a === null) return 1;
    if (b === null) return -1;
    return b - a;
  };
  prepared.sort((left, right) => {
    const a = left.row;
    const b = right.row;
    let result = 0;
    if (key === 'performance') {
      result = Number(Boolean(a.business?.qualified)) === Number(Boolean(b.business?.qualified))
        ? 0
        : a.business?.qualified ? -1 : 1;
      if (result === 0) {
        result = (GRADE_ORDER[a.grade] ?? 9) - (GRADE_ORDER[b.grade] ?? 9);
      }
      if (result === 0) {
        result = compareNullableDesc(
          numberOrNull(a.financial?.net_profit_yoy_pct),
          numberOrNull(b.financial?.net_profit_yoy_pct),
        );
      }
      if (result === 0) {
        result = compareNullableDesc(numberOrNull(a.slow?.chg20_pct), numberOrNull(b.slow?.chg20_pct));
      }
    } else if (key === 'day_chg') {
      result = compareNullableDesc(dayChangePct(a), dayChangePct(b));
    } else if (key === 'profit_yoy') {
      result = compareNullableDesc(
        numberOrNull(a.financial?.net_profit_yoy_pct),
        numberOrNull(b.financial?.net_profit_yoy_pct),
      );
    } else if (key === 'roe') {
      result = compareNullableDesc(numberOrNull(a.financial?.roe_pct), numberOrNull(b.financial?.roe_pct));
    } else if (key === 'chg20') {
      result = compareNullableDesc(
        numberOrNull(a.slow?.chg20_pct) ?? numberOrNull(a.price?.ret20_pct),
        numberOrNull(b.slow?.chg20_pct) ?? numberOrNull(b.price?.ret20_pct),
      );
    } else if (key === 'drawdown') {
      result = compareNullableDesc(
        numberOrNull(a.price?.max_dd60_pct) ?? numberOrNull(a.slow?.max_pullback_pct),
        numberOrNull(b.price?.max_dd60_pct) ?? numberOrNull(b.slow?.max_pullback_pct),
      );
    } else if (key === 'win_rate') {
      result = compareNullableDesc(
        numberOrNull(a.price?.win_rate_pct),
        numberOrNull(b.price?.win_rate_pct),
      );
    }
    return result || left.index - right.index;
  });
  return prepared.map((item) => item.row);
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <span className="inline-flex items-baseline whitespace-nowrap">
      <span className="text-muted-foreground">{label}</span>{' '}
      <span className="font-medium tabular-nums text-foreground">{value}</span>
    </span>
  );
}

/**
 * 指标网格（2026-12-21 用户口径：营收 与下一行上涨 靠齐，其他类似）：
 * 每行 6 列，列起点对齐；手机端 2 列，避免超宽。
 */
function MetricRow({ tag, children }: { tag: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline gap-2">
      <span className="w-8 shrink-0 text-[11px] font-medium text-muted-foreground">{tag}</span>
      <div className="grid min-w-0 flex-1 grid-cols-2 gap-x-3 gap-y-1 sm:grid-cols-3 lg:grid-cols-6">
        {children}
      </div>
    </div>
  );
}

/** 网格里可能缺指标：占位保持后续列对齐。 */
function MetricCell({ children }: { children: ReactNode }) {
  return <span className="min-w-0">{children}</span>;
}

function RowMetrics({ row }: { row: WorkbenchSlowClimbRow }) {
  const f = row.financial || {};
  const slow = row.slow;
  const p = row.price || {};
  const businessReasons = row.business?.reasons ?? [];
  const days = slow?.move?.trading_days ?? 20;
  const upDays = slow?.up_day_ratio != null ? Math.round(slow.up_day_ratio * days) : null;
  const stage = slow?.stage === 'early' ? '起步' : slow?.stage === 'mid' ? '中段' : slow?.stage === 'extended' ? '高位' : '';
  const phase = slow?.phase === 'pullback' ? '回踩中' : slow?.phase === 'climbing' ? '沿均线上行' : '';
  const hasDefense = (
    p.win_rate_pct != null
    || p.excess20_pp != null
    || p.max_dd60_pct != null
    || p.vol60_pct != null
    || p.amount20_yi != null
    || p.ret20_pct != null
  );
  return (
    <div className="mt-2 space-y-1 text-xs leading-5">
      <MetricRow tag="业绩">
        {f.report_period ? (
          <>
            <MetricCell><Metric label="报告期" value={f.report_period} /></MetricCell>
            <MetricCell><Metric label="营收" value={`${signed(f.revenue_yoy_pct)}%`} /></MetricCell>
            <MetricCell><Metric label="净利同比" value={`${signed(f.net_profit_yoy_pct)}%`} /></MetricCell>
            <MetricCell><Metric label="ROE" value={`${num(f.roe_pct, 2)}%`} /></MetricCell>
            <MetricCell>{f.net_profit_yi != null ? <Metric label="净利" value={`${num(f.net_profit_yi, 2)} 亿`} /> : null}</MetricCell>
            <MetricCell>{f.dividend_yield_pct != null ? <Metric label="股息" value={`${num(f.dividend_yield_pct, 2)}%`} /> : null}</MetricCell>
          </>
        ) : (
          <MetricCell><span className="text-muted-foreground">财报缺失或未披露</span></MetricCell>
        )}
      </MetricRow>
      {slow ? (
        <MetricRow tag="小涨">
          <MetricCell><Metric label="20日" value={`${signed(slow.chg20_pct)}%`} /></MetricCell>
          <MetricCell>{upDays != null ? <Metric label="上涨" value={`${upDays}/${days} 天`} /> : null}</MetricCell>
          <MetricCell>
            {slow.max_pullback_pct != null ? (
              <Metric
                label="最大回撤"
                value={`${signed(slow.max_pullback_pct)}%${slow.recovery_days != null ? `（${slow.recovery_days} 日收回）` : ''}`}
              />
            ) : null}
          </MetricCell>
          <MetricCell>{slow.from_high_pct != null ? <Metric label="距高" value={`${signed(slow.from_high_pct)}%`} /> : null}</MetricCell>
          <MetricCell>
            {stage || phase ? <span className="whitespace-nowrap text-muted-foreground">{[stage, phase].filter(Boolean).join(' · ')}</span> : null}
          </MetricCell>
          <MetricCell>{slow.nmc_yi != null ? <Metric label="流通" value={`${num(slow.nmc_yi)} 亿`} /> : null}</MetricCell>
        </MetricRow>
      ) : null}
      {hasDefense ? (
        <MetricRow tag="防守">
          <MetricCell>
            {!slow && p.ret20_pct != null ? (
              <Metric label="20日涨幅" value={`${signed(p.ret20_pct)}%`} />
            ) : null}
          </MetricCell>
          <MetricCell>
            {p.win_rate_pct != null ? (
              <Metric
                label="抗跌率"
                value={`${num(p.win_rate_pct)}%${p.down_days ? `（${p.win_days ?? 0}/${p.down_days}）` : ''}`}
              />
            ) : null}
          </MetricCell>
          <MetricCell>{p.excess20_pp != null ? <Metric label="20日超额" value={`${signed(p.excess20_pp)}pp`} /> : null}</MetricCell>
          <MetricCell>{p.max_dd60_pct != null ? <Metric label="60日回撤" value={`${signed(p.max_dd60_pct)}%`} /> : null}</MetricCell>
          <MetricCell>{p.vol60_pct != null ? <Metric label="波动" value={`${num(p.vol60_pct)}%`} /> : null}</MetricCell>
          <MetricCell>{p.amount20_yi != null ? <Metric label="20日均额" value={`${num(p.amount20_yi, 2)} 亿`} /> : null}</MetricCell>
        </MetricRow>
      ) : null}
      {businessReasons.length > 0 ? (
        <p className="text-[11px] leading-5 text-muted-foreground sm:pl-10">业绩未通过：{businessReasons.join('；')}</p>
      ) : null}
    </div>
  );
}

export function SlowClimbMerged({
  section,
  asOf,
  day,
  risks,
  peerBadges,
}: {
  section?: WorkbenchSlowClimb;
  asOf: string;
  day: string;
  risks?: Record<string, WorkbenchStockRisk>;
  peerBadges?: (code: string) => ReactNode;
}) {
  const [sortKey, setSortKey] = useState<SortKey>('performance');
  const [scope, setScope] = useState<ScopeKey>('all');
  const [page, setPage] = useState(1);

  const rows = useMemo(() => section?.rows ?? [], [section]);
  const filteredRows = useMemo(
    () => sortRows(rows.filter((row) => rowMatchesScope(row, scope)), sortKey),
    [rows, scope, sortKey],
  );
  const pageCount = Math.max(1, Math.ceil(filteredRows.length / PREVIEW_ROWS));
  const safePage = Math.min(page, pageCount);
  const shownRows = filteredRows.slice((safePage - 1) * PREVIEW_ROWS, safePage * PREVIEW_ROWS);
  const counts = section?.counts ?? {};
  const qualifiedCount = counts.qualified ?? rows.filter((row) => row.business?.qualified).length;
  const bothCount = counts.both ?? rows.filter((row) => row.is_slow_climb && row.is_moat).length;
  const total = counts.total ?? rows.length;

  if (!section || section.status !== 'ok') {
    return (
      <p className="text-sm text-muted-foreground">
        {section?.reason ?? '小涨连绵与弱市防守还没生成；运行 scripts/scan_triggers.py --write 后重建首页'}
      </p>
    );
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
        <span>
          合并 <b>{total}</b> 只
        </span>
        <span>
          小涨连绵 <b>{counts.slow_climb ?? rows.filter((row) => row.is_slow_climb).length}</b>
        </span>
        <span>
          逆势慢牛 <b>{counts.moat ?? rows.filter((row) => row.is_moat).length}</b>
        </span>
        <span>
          双重重合 <b>{bothCount}</b>
        </span>
        <span>
          有业绩 <b>{qualifiedCount}</b>
        </span>
        {section.market?.label ? (
          <span className="text-muted-foreground">
            市场 {section.market.label}
            {section.market.hs300_ret20_pct != null ? `（沪深 300 近 20 日 ${signed(section.market.hs300_ret20_pct)}%）` : ''}
          </span>
        ) : null}
        {section.stale ? <span className="text-amber-600">快照不是当日信号</span> : null}
      </div>
      <p className="text-[11px] text-muted-foreground">
        原「小涨连绵」与「弱市防守 · 逆势慢牛」合并到这一处：同一只票只出现一次；「业绩」按弱市防守的财报/ROE/增长或股息口径复算，默认有业绩的在前。小涨连绵的 A/B 档只看回撤深浅，不代表业绩。
      </p>

      <div className="flex flex-wrap items-center gap-2 text-xs">
        <label className="inline-flex items-center gap-1 text-muted-foreground">
          范围
          <select
            aria-label="筛选范围"
            value={scope}
            onChange={(event) => {
              setScope(event.target.value as ScopeKey);
              setPage(1);
            }}
            className="rounded border border-input bg-background px-2 py-1 text-xs text-foreground"
          >
            {SCOPE_OPTIONS.map((option) => (
              <option key={option.key} value={option.key}>{option.label}</option>
            ))}
          </select>
        </label>
        <label className="inline-flex items-center gap-1 text-muted-foreground">
          排序
          <select
            aria-label="排序方式"
            value={sortKey}
            onChange={(event) => {
              setSortKey(event.target.value as SortKey);
              setPage(1);
            }}
            className="rounded border border-input bg-background px-2 py-1 text-xs text-foreground"
          >
            {SORT_OPTIONS.map((option) => (
              <option key={option.key} value={option.key}>{option.label}</option>
            ))}
          </select>
        </label>
      </div>

      {filteredRows.length === 0 ? (
        <p className="py-3 text-sm text-muted-foreground">当前筛选下没有股票。</p>
      ) : (
        <ul className="rounded-md border border-border/60">
          {shownRows.map((row, index) => {
            const hasSparkBars = Boolean(row.slow?.spark_bars?.length || row.spark_bars?.length);
            const dayChange = dayChangePct(row);
            return (
              <li key={row.code} className={`border-t border-border/60 px-3 py-3 first:border-t-0 ${risks?.[row.code] ? 'bg-danger/5' : ''}`}>
                <div className="flex items-start gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
                      <span className="w-6 shrink-0 text-right text-[11px] tabular-nums text-muted-foreground">{index + 1}</span>
                      <Link
                        className="text-sm font-medium text-primary hover:underline"
                        to={`/workbench/stock/${row.code}?as_of=${asOf}&date=${day}`}
                      >
                        {row.code}
                      </Link>
                      <span className="text-sm font-medium text-foreground">{row.name}</span>
                      <StockRiskBadge risk={risks?.[row.code]} />
                      {row.industry ? <span className="text-[11px] text-muted-foreground">{row.industry}</span> : null}
                      {dayChange !== null ? (
                        <span className="text-[11px] text-muted-foreground">
                          今日 <span className="font-medium tabular-nums text-foreground">{signed(dayChange)}%</span>
                        </span>
                      ) : null}
                      {row.is_slow_climb && row.is_moat ? (
                        <Badge variant="info">双重重合</Badge>
                      ) : row.is_slow_climb ? (
                        <Badge>小涨连绵</Badge>
                      ) : (
                        <Badge>逆势慢牛</Badge>
                      )}
                      {row.moat_status ? <Badge variant={statusVariant(row.moat_status)}>{row.moat_status}</Badge> : null}
                      <Badge variant={gradeVariant(row)}>业绩 {row.grade} · {row.grade_label}</Badge>
                      {row.slow?.slow_grade ? <Badge>小涨 {row.slow.slow_grade} 档</Badge> : null}
                      {row.slow?.stage === 'extended' ? <Badge variant="warning">高位</Badge> : null}
                      {row.fixed_watch ? <Badge>固定观察</Badge> : null}
                      {peerBadges?.(row.code)}
                    </div>
                    <RowMetrics row={row} />
                    {row.ai_text ? (
                      <p className="mt-2 whitespace-pre-line rounded border border-border/60 bg-muted/20 px-2 py-1.5 text-xs leading-relaxed text-foreground">
                        <span className="mr-1 font-medium text-primary">AI 解读</span>
                        {row.ai_text}
                      </p>
                    ) : null}
                  </div>
                  {hasSparkBars ? (
                    <div className="hidden shrink-0 sm:block">
                      <CandleSparkline bars={row.slow?.spark_bars?.length ? row.slow.spark_bars : row.spark_bars} />
                    </div>
                  ) : row.slow?.spark?.length ? (
                    <div className="hidden shrink-0 sm:block">
                      <Sparkline points={row.slow.spark} />
                    </div>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <ListPager
        page={safePage}
        pageCount={pageCount}
        total={filteredRows.length}
        unit="只"
        onPageChange={setPage}
      />

      {(section.limitations?.length ?? 0) > 0 ? (
        <details className="text-[11px] text-muted-foreground">
          <summary className="cursor-pointer select-none">口径说明</summary>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {section.limitations?.map((item) => <li key={item}>{item}</li>)}
          </ul>
        </details>
      ) : null}
    </div>
  );
}
