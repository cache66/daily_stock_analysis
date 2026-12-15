import { useMemo, useState } from 'react';
import { ChevronDown, Loader2, RefreshCw } from 'lucide-react';
import { Badge } from '../common';
import { workbenchApi, type WorkbenchDefensiveMoat, type WorkbenchDefensiveMoatRow } from '../../api/workbench';
import { CandleSparkline } from './Sparklines';

type MoatFilter = 'all' | 'new' | 'multi' | 'grade_c' | 'weak' | 'watch';

const FILTER_LABELS: Array<{ key: MoatFilter; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'new', label: '今日新增' },
  { key: 'multi', label: '多策略重合' },
  { key: 'grade_c', label: '业绩承压' },
  { key: 'weak', label: '趋势转弱' },
  { key: 'watch', label: '固定观察' },
];

function num(value?: number | null, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return value.toFixed(digits);
}

function signed(value?: number | null, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `${value >= 0 ? '+' : ''}${value.toFixed(digits)}`;
}

function statusVariant(status: string): 'default' | 'danger' {
  return status === '趋势转弱' || status === '资格失效' ? 'danger' : 'default';
}

function readSession(key: string, fallback: MoatFilter): MoatFilter {
  try {
    const saved = sessionStorage.getItem(key);
    if (saved && FILTER_LABELS.some((item) => item.key === saved)) return saved as MoatFilter;
  } catch {
    // 隐私模式禁用存储时退回默认筛选
  }
  return fallback;
}

function storeSession(key: string, value: string): void {
  try {
    sessionStorage.setItem(key, value);
  } catch {
    // 不阻断页面
  }
}

function LabelChips({ labels }: { labels: string[] }) {
  return (
    <span className="flex min-w-0 flex-wrap items-center gap-1">
      {labels.map((label) => (
        <span
          key={label}
          className="rounded-full border border-border/55 bg-elevated/75 px-1.5 py-0.5 text-[10px] leading-4 text-secondary-text"
        >
          {label}
        </span>
      ))}
    </span>
  );
}

function DividendText({ row }: { row: WorkbenchDefensiveMoatRow }) {
  const financial = row.financial;
  if (!financial || financial.dividend_status === 'missing') {
    return <span className="text-muted-foreground">股息缺失（未按 0 处理）</span>;
  }
  const annual = financial.dividend_annual_yield_pct;
  const fiscal = financial.dividend_yield_pct;
  const annualDiff =
    annual != null && fiscal != null && Math.abs(annual - fiscal) >= 0.01;
  return (
    <>
      股息 <b>{num(fiscal, 2)}%</b>
      {financial.dividend_period ? (
        <span className="text-muted-foreground">
          （{financial.dividend_period}
          {annualDiff ? `，年度派息 ${num(annual, 2)}%` : ''}）
        </span>
      ) : null}
      {financial.dividend_status === 'stale' ? <span className="text-muted-foreground"> 数据偏旧</span> : null}
      {financial.dividend_status === 'partial' ? <span className="text-muted-foreground"> 仅中期分红</span> : null}
      {financial.yield_outlier ? <span className="text-muted-foreground"> 异常高股息</span> : null}
    </>
  );
}

function FinancialLine({ row }: { row: WorkbenchDefensiveMoatRow }) {
  const f = row.financial || {};
  if (!f.report_period) {
    return <span className="text-muted-foreground">财报缺失或未披露，不能进入主榜</span>;
  }
  return (
    <span>
      {f.report_period}
      {f.report_ann_date ? <span className="text-muted-foreground">（{f.report_ann_date} 公告）</span> : null}
      {' · '}营收 <b>{signed(f.revenue_yoy_pct)}%</b>
      {' / '}净利 <b>{signed(f.net_profit_yoy_pct)}%</b>
      {' / '}ROE <b>{num(f.roe_pct, 2)}%</b>
      {f.roe_caliber ? <span className="text-muted-foreground">（{f.roe_caliber}）</span> : null}
      {f.report_lag_periods != null && f.report_lag_periods > 0 ? (
        <span className="text-muted-foreground"> · 落后 {f.report_lag_periods} 个报告期</span>
      ) : null}
    </span>
  );
}

function DefenseLine({ row }: { row: WorkbenchDefensiveMoatRow }) {
  const p = row.price || {};
  return (
    <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <span>
        20日 <b>{signed(p.ret20_pct)}%</b>
      </span>
      <span>
        超额 <b>{signed(p.excess20_pp)}pp</b>
      </span>
      <span>
        抗跌率 <b>{p.win_rate_pct == null ? '—' : `${num(p.win_rate_pct)}%`}</b>
        {p.down_days ? <span className="text-muted-foreground">（{p.win_days ?? 0}/{p.down_days}）</span> : null}
      </span>
      <span>
        最大回撤 <b>{signed(p.max_dd60_pct)}%</b>
      </span>
      <span className="text-muted-foreground">波动 {num(p.vol60_pct)}%</span>
    </span>
  );
}

function Detail({ row }: { row: WorkbenchDefensiveMoatRow }) {
  const f = row.financial || {};
  const p = row.price || {};
  const worst = p.worst_index_days ?? [];
  const bigDownRate = p.big_down_win_rate_pct;
  return (
    <div className="mt-2 space-y-1 rounded border border-border/60 bg-muted/20 px-2 py-2 text-[11px] text-muted-foreground">
      <p>
        股息口径：最近财年合计 <b>{num(f.dividend_yield_pct, 2)}%</b>
        {f.dividend_annual_yield_pct != null ? ` · 年度派息 ${num(f.dividend_annual_yield_pct, 2)}%` : ''}
        {f.dividend_ttm_yield_pct != null ? ` · TTM ${num(f.dividend_ttm_yield_pct, 2)}%` : ''}
        {f.dividend_note ? ` · ${f.dividend_note}` : ''}
      </p>
      <p>
        下跌日平均 <b>{signed(p.avg_down_day_ret_pct)}%</b>
        {' · '}平均超额 <b>{signed(p.avg_excess_down_pp)}pp</b>
        {bigDownRate != null ? ` · 指数大跌日（≤-1%）跑赢 ${num(bigDownRate)}%` : ''}
        {p.amount20_yi != null ? ` · 20 日均额 ${num(p.amount20_yi, 2)} 亿` : ''}
      </p>
      {worst.length > 0 ? (
        <p>
          指数最差三天：
          {worst
            .map(
              (item) =>
                `${item.date.slice(5)} 指数 ${signed(item.index_ret_pct)}% / 个股 ${signed(item.stock_ret_pct)}%`,
            )
            .join('；')}
        </p>
      ) : null}
      <p>
        结构：上涨占比 {num(row.structure?.up_ratio_pct)}% · 最长连跌 {row.structure?.max_down_streak ?? '—'} 天 ·
        近 10 日 {signed(row.structure?.net10_pct)}%
        {p.dist_ma20_pct != null ? ` · 距 MA20 ${signed(p.dist_ma20_pct)}%` : ''}
      </p>
      {row.history && row.history.length > 0 ? (
        <p>
          近 {row.history.length} 个快照：
          {row.history
            .map((item) => `${(item.as_of ?? '').slice(5)} ${item.is_main ? '入选' : item.status ?? '未入选'}`)
            .join(' · ')}
        </p>
      ) : null}
      {row.fixed_notes && row.fixed_notes.length > 0 ? <p>固定观察备注：{row.fixed_notes.join('；')}</p> : null}
      {row.reason ? <p>未达标原因：{row.reason}</p> : null}
    </div>
  );
}

function MoatRow({ row, rank, showRank }: { row: WorkbenchDefensiveMoatRow; rank: number; showRank: boolean }) {
  const p = row.price || {};
  const isMain = row.is_main;
  const hasSpark = Boolean(row.spark_bars && row.spark_bars.length > 1);
  if (!isMain && p.ret20_pct == null) {
    return (
      <div className="border-t border-border/60 px-1 py-2.5 first:border-t-0">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-xs">
          <span className="text-sm font-medium">{row.name}</span>
          <span className="text-muted-foreground">{row.code}</span>
          {row.fixed_groups?.map((group) => (
            <span key={group} className="rounded-full border border-border/55 bg-elevated/75 px-1.5 py-0.5 text-[10px] text-secondary-text">
              {group}
            </span>
          ))}
          <span className="text-muted-foreground">{row.reason}</span>
        </div>
      </div>
    );
  }
  return (
    <div className="border-t border-border/60 px-1 py-3 first:border-t-0">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1 space-y-1.5">
          <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
            {showRank ? (
              <span className="w-5 shrink-0 text-right text-xs tabular-nums text-muted-foreground">
                {rank}
              </span>
            ) : null}
            <span className="truncate text-sm font-medium">{row.name}</span>
            <span className="text-xs text-muted-foreground">{row.code}</span>
            {row.industry ? <span className="text-[11px] text-muted-foreground">{row.industry}</span> : null}
            <Badge>
              {row.grade} · {row.grade_label}
            </Badge>
            <Badge variant={statusVariant(row.status)}>{row.status}</Badge>
            {row.fixed_watch ? <Badge>固定观察</Badge> : null}
            {row.streak > 1 && isMain ? (
              <span className="text-[11px] text-muted-foreground">连续 {row.streak} 个交易日</span>
            ) : null}
          </div>
          <div className="flex items-start justify-between gap-2">
            <LabelChips labels={row.labels ?? []} />
            {hasSpark ? (
              <div className="shrink-0 sm:hidden">
                <CandleSparkline bars={row.spark_bars} testId="moat-candle-spark-mobile" compact />
              </div>
            ) : null}
          </div>
          <p className="text-xs">
            <FinancialLine row={row} />
            {' · '}
            <DividendText row={row} />
            {p.amount20_yi != null ? (
              <span className="text-muted-foreground"> · 20 日均额 {num(p.amount20_yi, 2)} 亿</span>
            ) : null}
          </p>
          {isMain || p.ret20_pct != null ? (
            <p className="text-xs">
              <DefenseLine row={row} />
            </p>
          ) : null}
          {row.reason ? <p className="text-xs text-muted-foreground">{row.reason}</p> : null}
          {row.ai_text ? (
            <div className="mt-1 whitespace-pre-line rounded border border-border/60 bg-muted/20 px-2 py-1.5 text-xs leading-relaxed text-foreground">
              <span className="mr-1 font-medium text-primary">AI 解读</span>
              {row.ai_text}
            </div>
          ) : null}
          <details className="text-[11px] text-muted-foreground">
            <summary className="cursor-pointer select-none text-primary">详情与口径</summary>
            <Detail row={row} />
          </details>
        </div>
        {hasSpark ? (
          <div className="hidden shrink-0 sm:block">
            <CandleSparkline bars={row.spark_bars} testId="moat-candle-spark" />
          </div>
        ) : null}
      </div>
    </div>
  );
}

export function DefensiveMoat({
  section,
  day,
  onAiUpdated,
}: {
  section?: WorkbenchDefensiveMoat;
  day: string;
  onAiUpdated: (next: WorkbenchDefensiveMoat) => void;
}) {
  const filterKey = `workbench-moat:${day}:filter`;
  const expandedKey = `workbench-moat:${day}:expanded`;
  const [filter, setFilter] = useState<MoatFilter>(() => readSession(filterKey, 'all'));
  const [expanded, setExpanded] = useState<boolean>(() => {
    try {
      return sessionStorage.getItem(expandedKey) === 'open';
    } catch {
      return false;
    }
  });
  const [aiLoading, setAiLoading] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);

  const mainRows = useMemo(() => (section?.rows ?? []).filter((row) => row.is_main), [section]);
  const weakRows = useMemo(() => (section?.rows ?? []).filter((row) => !row.is_main), [section]);
  const rankMap = useMemo(() => {
    const map = new Map<string, number>();
    mainRows.forEach((row, index) => map.set(row.code, index + 1));
    return map;
  }, [mainRows]);

  const filteredRows = useMemo(() => {
    if (!section) return [];
    if (filter === 'new') return mainRows.filter((row) => row.status === '今日新增');
    if (filter === 'multi') return mainRows.filter((row) => row.multi_dimension);
    if (filter === 'grade_c') return mainRows.filter((row) => row.grade === 'C');
    if (filter === 'weak') {
      return [...mainRows.filter((row) => row.status === '延续观察'), ...weakRows];
    }
    if (filter === 'watch') {
      return [...mainRows.filter((row) => row.fixed_watch), ...(section.watch_rows ?? [])];
    }
    return mainRows;
  }, [filter, mainRows, section, weakRows]);

  const shownRows = filter === 'all' && !expanded ? filteredRows.slice(0, 8) : filteredRows;
  const hiddenCount = filteredRows.length - shownRows.length;
  const counts = section?.counts ?? {};
  const chipCount = (key: MoatFilter): number => {
    if (key === 'all') return mainRows.length;
    if (key === 'new') return counts.new_today ?? 0;
    if (key === 'multi') return counts.multi_dimension ?? 0;
    if (key === 'grade_c') return counts.grade_c ?? 0;
    if (key === 'weak') return counts.weakening ?? 0;
    return (section?.watch_rows?.length ?? 0) + mainRows.filter((row) => row.fixed_watch).length;
  };

  const changeFilter = (next: MoatFilter) => {
    setFilter(next);
    storeSession(filterKey, next);
  };

  const toggleExpanded = () => {
    const next = !expanded;
    setExpanded(next);
    storeSession(expandedKey, next ? 'open' : 'closed');
  };

  const generateAi = async () => {
    if (!section || aiLoading) return;
    setAiLoading(true);
    setAiError(null);
    try {
      const updated = await workbenchApi.defensiveMoatAi({ date: section.as_of });
      onAiUpdated(updated);
    } catch (error) {
      setAiError(error instanceof Error ? error.message : 'AI 解读生成失败');
    } finally {
      setAiLoading(false);
    }
  };

  if (!section || section.status !== 'ok') {
    return (
      <p className="text-sm text-muted-foreground">
        {section?.reason ?? '弱市防守产物还没生成；需要本地日线、季度财报与分红缓存'}
      </p>
    );
  }

  const market = section.market ?? {};
  const ai = section.ai ?? { status: 'idle', eligible: 0, covered: 0 };
  const canGenerate = (ai.eligible ?? 0) > 0;

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
        <span>
          市场 <b>{market.label ?? '—'}</b>
          {market.hs300_ret20_pct != null ? (
            <span className="text-muted-foreground">（沪深 300 近 20 日 {signed(market.hs300_ret20_pct)}%）</span>
          ) : null}
        </span>
        <span>
          防守候选 <b>{counts.candidates ?? 0}</b> 只
        </span>
        <span>
          多策略重合 <b>{counts.multi_dimension ?? 0}</b> 只
        </span>
        <span>
          今日新增 <b>{counts.new_today ?? 0}</b> 只
        </span>
        {section.first_run ? <span className="text-muted-foreground">首次运行：先攒快照，不标今日新增</span> : null}
        {section.prev_as_of ? <span className="text-muted-foreground">对比 {section.prev_as_of}</span> : null}
      </div>

      <div className="-mx-1 flex gap-1.5 overflow-x-auto px-1 pb-1">
        {FILTER_LABELS.map((item) => {
          const count = chipCount(item.key);
          const active = filter === item.key;
          return (
            <button
              key={item.key}
              type="button"
              aria-pressed={active}
              onClick={() => changeFilter(item.key)}
              className={`shrink-0 rounded-full border px-2.5 py-1 text-xs transition ${
                active
                  ? 'border-primary bg-primary/10 font-medium text-primary'
                  : 'border-border text-muted-foreground hover:bg-accent'
              }`}
            >
              {item.label} {count}
            </button>
          );
        })}
      </div>

      <p className="text-[11px] text-muted-foreground">
        {section.note}
        {counts.fixed_watch_hidden
          ? ` 固定观察另有 ${counts.fixed_watch_hidden} 只科创板/北交所按页面规则不展示。`
          : ''}
      </p>

      {filteredRows.length === 0 ? (
        <p className="py-3 text-sm text-muted-foreground">当前筛选下没有股票。</p>
      ) : (
        <div className="rounded-md border border-border/60">
          {shownRows.map((row) => (
            <MoatRow
              key={`${filter}-${row.code}`}
              row={row}
              rank={rankMap.get(row.code) ?? 0}
              showRank={filter === 'all' || filter === 'new' || filter === 'multi' || filter === 'grade_c'}
            />
          ))}
        </div>
      )}

      {filter === 'all' && filteredRows.length > 8 ? (
        <div className="flex items-center justify-between gap-2 text-xs">
          <span className="text-muted-foreground">
            显示 {shownRows.length} 只，共 {filteredRows.length} 只
            {weakRows.length > 0 ? ` · 另有 ${weakRows.length} 只转弱/失效，见「趋势转弱」` : ''}
          </span>
          <button
            type="button"
            onClick={toggleExpanded}
            className="inline-flex items-center gap-1 rounded border border-input px-2.5 py-1 text-primary hover:bg-accent"
          >
            {expanded ? '收起' : `展开剩余 ${hiddenCount} 只`}
            <ChevronDown className={`h-3.5 w-3.5 transition ${expanded ? 'rotate-180' : ''}`} />
          </button>
        </div>
      ) : null}

      {(section.pending_rows?.length ?? 0) > 0 ? (
        <details className="rounded-md border border-border/60 px-2 py-1.5">
          <summary className="cursor-pointer select-none text-xs font-medium">
            ▶ 相对强势 · 业绩待验证（{section.pending_rows.length} 只）
          </summary>
          <p className="mt-1 text-[11px] text-muted-foreground">
            仅表示阶段性跑赢市场，不代表通过防守资格；不参与主榜排名，也不计入候选数量。
          </p>
          <div className="mt-1 divide-y divide-border/50">
            {section.pending_rows.map((row) => (
              <div key={`pending-${row.code}`} className="flex flex-wrap items-baseline gap-x-2 gap-y-1 py-1.5 text-xs">
                <b>{row.name}</b>
                <span className="text-muted-foreground">{row.code}</span>
                <span>
                  抗跌率 <b>{num(row.price?.win_rate_pct)}%</b>
                </span>
                <span>
                  20 日超额 <b>{signed(row.price?.excess20_pp)}pp</b>
                </span>
                <span className="text-muted-foreground">未通过：{row.reason}</span>
              </div>
            ))}
          </div>
        </details>
      ) : null}

      <div className="flex flex-wrap items-center gap-2 text-xs">
        <button
          type="button"
          onClick={generateAi}
          disabled={!canGenerate || aiLoading}
          className="inline-flex items-center gap-1 rounded border border-input px-2.5 py-1 text-primary hover:bg-accent disabled:cursor-not-allowed disabled:opacity-50"
        >
          {aiLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
          {aiLoading
            ? 'AI 解读生成中…'
            : canGenerate
              ? `生成 AI 解读（${ai.eligible} 只，已覆盖 ${ai.covered ?? 0} 只）`
              : '暂无可生成的 AI 解读'}
        </button>
        {ai.status === 'unavailable' ? (
          <span className="text-muted-foreground">{ai.reason ?? '模型不可用；确定性主榜不受影响'}</span>
        ) : null}
        {aiError ? <span className="text-danger">{aiError}</span> : null}
        {ai.generated_at ? (
          <span className="text-muted-foreground">
            最近生成 {ai.generated_at.replace('T', ' ').slice(0, 16)}
            {ai.model ? ` · ${ai.model}` : ''}
          </span>
        ) : null}
      </div>

      <details className="text-[11px] text-muted-foreground">
        <summary className="cursor-pointer select-none">筛选漏斗与口径</summary>
        <p className="mt-1">{section.funnel.map((item) => `${item.label} ${item.remaining}`).join(' → ')}</p>
        <ul className="mt-1 list-disc space-y-0.5 pl-4">
          {(section.limitations ?? []).map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </details>
    </div>
  );
}
