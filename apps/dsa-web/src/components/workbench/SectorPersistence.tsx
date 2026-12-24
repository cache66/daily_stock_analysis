import { useState } from 'react';
import type {
  WorkbenchSectorConceptRow,
  WorkbenchSectorIndustryRow,
  WorkbenchSectorPersistence,
  WorkbenchSectorWindow,
} from '../../api/workbench';
import { SectorBoardDetail } from './SectorBoardDetail';

function fmtPct(value?: number | null, digits = 2): string {
  if (value == null || Number.isNaN(value)) return '—';
  return `${value > 0 ? '+' : ''}${value.toFixed(digits)}%`;
}

function fmtYi(value?: number | null): string {
  if (value == null || Number.isNaN(value)) return '—';
  return `${value > 0 ? '+' : ''}${value.toFixed(1)}亿`;
}

function statusTone(status: string): string {
  if (status.includes('持续')) return 'text-emerald-700';
  if (status.includes('升温')) return 'text-amber-600';
  if (status.includes('调整') || status.includes('间歇')) return 'text-sky-700';
  return 'text-muted-foreground';
}

function windowLabel(win?: WorkbenchSectorWindow): string {
  if (!win) return '—';
  return `${win.strong_days ?? 0}/${win.days ?? 0}`;
}

type IndustrySortKey =
  | 'score'
  | 'w3'
  | 'w5'
  | 'w10'
  | 'w20'
  | 'inflow5'
  | 'limit_up10'
  | 'anti_drop10'
  | 'change_today';
type ConceptSortKey = 'score' | 'w3' | 'w5' | 'w10' | 'w20' | 'heat10' | 'heat_latest';

const INDUSTRY_SORT_OPTIONS: Array<{ value: IndustrySortKey; label: string }> = [
  { value: 'score', label: '综合（持续分）' },
  { value: 'w3', label: '3日最强' },
  { value: 'w5', label: '5日最强' },
  { value: 'w10', label: '10日最强' },
  { value: 'w20', label: '20日最强' },
  { value: 'inflow5', label: '5日资金净流入' },
  { value: 'limit_up10', label: '10日涨停家数' },
  { value: 'anti_drop10', label: '10日下跌日抗跌' },
  { value: 'change_today', label: '今日涨幅' },
];

const CONCEPT_SORT_OPTIONS: Array<{ value: ConceptSortKey; label: string }> = [
  { value: 'score', label: '综合（持续分）' },
  { value: 'w3', label: '3日最强' },
  { value: 'w5', label: '5日最强' },
  { value: 'w10', label: '10日最强' },
  { value: 'w20', label: '20日最强' },
  { value: 'heat10', label: '10日热度' },
  { value: 'heat_latest', label: '最新热度' },
];

function windowSort(a?: WorkbenchSectorWindow, b?: WorkbenchSectorWindow): number {
  const strongDiff = (b?.strong_days ?? 0) - (a?.strong_days ?? 0);
  if (strongDiff !== 0) return strongDiff;
  return (b?.strong_ratio ?? 0) - (a?.strong_ratio ?? 0);
}

function nameCompare(a: string, b: string): number {
  return a.localeCompare(b, 'zh');
}

function sortedIndustries(
  rows: WorkbenchSectorIndustryRow[],
  sort: IndustrySortKey,
): WorkbenchSectorIndustryRow[] {
  if (sort === 'score') {
    return [...rows].sort(
      (a, b) => b.persistence_score - a.persistence_score || nameCompare(a.name, b.name),
    );
  }
  const list = [...rows];
  list.sort((a, b) => {
    let diff = 0;
    if (sort === 'w3' || sort === 'w5' || sort === 'w10' || sort === 'w20') {
      const key = sort.slice(1);
      diff = windowSort(a.windows?.[key], b.windows?.[key]);
    } else if (sort === 'inflow5') {
      diff =
        (b.windows?.['5']?.inflow_total_yi ?? -1e9) -
        (a.windows?.['5']?.inflow_total_yi ?? -1e9);
    } else if (sort === 'limit_up10') {
      diff =
        (b.windows?.['10']?.limit_up_total ?? 0) - (a.windows?.['10']?.limit_up_total ?? 0);
    } else if (sort === 'anti_drop10') {
      const ratio = (row: WorkbenchSectorIndustryRow) => {
        const win = row.windows?.['10'];
        const down = win?.down_days ?? 0;
        return down > 0 ? (win?.anti_drop_days ?? 0) / down : -1;
      };
      diff = ratio(b) - ratio(a);
    } else if (sort === 'change_today') {
      diff = (b.latest?.change_pct ?? -1e9) - (a.latest?.change_pct ?? -1e9);
    }
    return diff || b.persistence_score - a.persistence_score || nameCompare(a.name, b.name);
  });
  return list;
}

function sortedConcepts(
  rows: WorkbenchSectorConceptRow[],
  sort: ConceptSortKey,
): WorkbenchSectorConceptRow[] {
  if (sort === 'score') {
    return [...rows].sort(
      (a, b) => b.persistence_score - a.persistence_score || nameCompare(a.name, b.name),
    );
  }
  const list = [...rows];
  list.sort((a, b) => {
    let diff = 0;
    if (sort === 'w3' || sort === 'w5' || sort === 'w10' || sort === 'w20') {
      const key = sort.slice(1);
      diff = windowSort(a.windows?.[key], b.windows?.[key]);
    } else if (sort === 'heat10') {
      diff =
        (b.windows?.['10']?.heat_total ?? 0) - (a.windows?.['10']?.heat_total ?? 0);
    } else if (sort === 'heat_latest') {
      diff = (b.latest?.heat ?? 0) - (a.latest?.heat ?? 0);
    }
    return diff || b.persistence_score - a.persistence_score || nameCompare(a.name, b.name);
  });
  return list;
}

function IndustryRow({
  row,
  onOpen,
  index,
}: {
  row: WorkbenchSectorIndustryRow;
  onOpen: () => void;
  index: number;
}) {
  const w3 = row.windows?.['3'];
  const w5 = row.windows?.['5'];
  const w10 = row.windows?.['10'];
  const w20 = row.windows?.['20'];
  const latest = row.latest ?? {};
  return (
    <tr
      className={`cursor-pointer ${index > 2 ? 'text-muted-foreground' : ''} hover:bg-muted/40`}
      onClick={onOpen}
    >
      <td className="py-1 pr-2">
        <span className="font-medium text-foreground">{row.name}</span>
        {(row.watch_labels ?? []).map((label) => (
          <span key={label} className="ml-1 rounded bg-primary/10 px-1 text-[10px] text-primary">
            {label}
          </span>
        ))}
      </td>
      <td className={`py-1 pr-2 font-medium ${statusTone(row.status)}`}>{row.status}</td>
      <td className="whitespace-nowrap py-1 pr-2 text-right tabular-nums">{windowLabel(w3)}</td>
      <td className="whitespace-nowrap py-1 pr-2 text-right tabular-nums">{windowLabel(w5)}</td>
      <td className="whitespace-nowrap py-1 pr-2 text-right tabular-nums">{windowLabel(w10)}</td>
      <td className="whitespace-nowrap py-1 pr-2 text-right tabular-nums">{windowLabel(w20)}</td>
      <td className="py-1 pr-2 font-mono text-[11px]" title="近 10 个交易日强日轨迹：● 强日 ○ 非强日">
        {(row.trajectory ?? []).map((item) => (
          <span
            key={item.date}
            className={item.is_strong ? 'text-emerald-600' : 'text-muted-foreground/50'}
            title={`${item.date} 强日=${item.is_strong ? '是' : '否'} 点位=${item.points ?? 0}`}
          >
            {item.is_strong ? '●' : '○'}
          </span>
        ))}
      </td>
      <td className="whitespace-nowrap py-1 pr-2 text-right tabular-nums">
        {fmtPct(latest.change_pct)}
        {latest.limit_up ? (
          <span className="ml-1 text-amber-700">涨停{latest.limit_up}</span>
        ) : null}
      </td>
      <td className="whitespace-nowrap py-1 pr-2 text-right tabular-nums">{fmtYi(w5?.inflow_total_yi)}</td>
      <td className="py-1 pr-2 text-right tabular-nums" title="全行业中位数下跌日，板块仍跑赢中位数的天数 / 下跌日数">
        {w10?.anti_drop_days ?? 0}/{w10?.down_days ?? 0}
      </td>
      <td className="py-1 pr-2 text-xs">
        {latest.leader ? <span className="text-muted-foreground">{latest.leader}</span> : null}
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            onOpen();
          }}
          className="ml-1 whitespace-nowrap text-primary hover:underline"
        >
          查看个股 →
        </button>
      </td>
    </tr>
  );
}

function ConceptRow({
  row,
  onOpen,
  index,
}: {
  row: WorkbenchSectorConceptRow;
  onOpen: () => void;
  index: number;
}) {
  const w3 = row.windows?.['3'];
  const w5 = row.windows?.['5'];
  const w10 = row.windows?.['10'];
  const w20 = row.windows?.['20'];
  const latest = row.latest ?? {};
  return (
    <tr
      className={`cursor-pointer ${index > 2 ? 'text-muted-foreground' : ''} hover:bg-muted/40`}
      onClick={onOpen}
    >
      <td className="py-1 pr-2">
        <span className="font-medium text-foreground">{row.name}</span>
        {(row.watch_labels ?? []).map((label) => (
          <span key={label} className="ml-1 rounded bg-primary/10 px-1 text-[10px] text-primary">
            {label}
          </span>
        ))}
        {(row.catalysts ?? []).map((label) => (
          <span key={label} className="ml-1 rounded bg-amber-100 px-1 text-[10px] text-amber-700">
            {label}
          </span>
        ))}
      </td>
      <td className={`py-1 pr-2 font-medium ${statusTone(row.status)}`}>{row.status}</td>
      <td className="whitespace-nowrap py-1 pr-2 text-right tabular-nums">{w3?.strong_days ?? 0}/{w3?.days ?? 0}</td>
      <td className="whitespace-nowrap py-1 pr-2 text-right tabular-nums">{w5?.strong_days ?? 0}/{w5?.days ?? 0}</td>
      <td className="whitespace-nowrap py-1 pr-2 text-right tabular-nums">{w10?.strong_days ?? 0}/{w10?.days ?? 0}</td>
      <td className="whitespace-nowrap py-1 pr-2 text-right tabular-nums">{w20?.strong_days ?? 0}/{w20?.days ?? 0}</td>
      <td className="py-1 pr-2 font-mono text-[11px]" title="近 10 个交易日热榜强度：● 强日 ○ 非强日">
        {(row.trajectory ?? []).map((item) => (
          <span
            key={item.date}
            className={item.strong ? 'text-emerald-600' : item.active ? 'text-sky-600' : 'text-muted-foreground/50'}
            title={`${item.date} 热度=${item.heat ?? 0}`}
          >
            {item.strong ? '●' : item.active ? '◐' : '○'}
          </span>
        ))}
      </td>
      <td className="whitespace-nowrap py-1 pr-2 text-right tabular-nums">{w10?.heat_total ?? 0}</td>
      <td className="whitespace-nowrap py-1 pr-2 text-right tabular-nums">{latest.heat ?? 0}</td>
      <td className="py-1 pr-2 text-xs">
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            onOpen();
          }}
          className="whitespace-nowrap text-primary hover:underline"
        >
          查看 {row.stock_count ?? row.stocks?.length ?? 0} 只 →
        </button>
      </td>
    </tr>
  );
}

export function SectorPersistence({
  section,
  asOf,
}: {
  section?: WorkbenchSectorPersistence;
  asOf: string;
}) {
  const [industrySort, setIndustrySort] = useState<IndustrySortKey>('score');
  const [conceptSort, setConceptSort] = useState<ConceptSortKey>('score');
  const [selected, setSelected] = useState<{
    kind: 'industry' | 'concept';
    name: string;
  } | null>(null);
  if (!section || section.status !== 'ok') {
    return (
      <p className="text-sm text-muted-foreground">
        {section?.reason ?? '还没有持续强板块快照，运行 scripts/build_sector_persistence.py --as-of <日期>'}
      </p>
    );
  }
  if (selected) {
    return (
      <SectorBoardDetail
        key={`${selected.kind}:${selected.name}`}
        kind={selected.kind}
        name={selected.name}
        asOf={section.as_of ?? asOf}
        onBack={() => setSelected(null)}
      />
    );
  }
  const industries = section.industries ?? [];
  const concepts = section.concepts ?? [];
  const watch = section.watch_sectors ?? [];
  const sortedIndustryRows = sortedIndustries(industries, industrySort);
  const sortedConceptRows = sortedConcepts(concepts, conceptSort);
  return (
    <>
      {section.stale ? (
        <p className="mb-2 text-xs text-amber-600">
          当天还没有新快照，上面是 {section.as_of ?? '—'} 的结果（不是今日信号）
        </p>
      ) : null}
      {watch.length > 0 ? (
        <div className="mb-2 flex flex-wrap gap-x-3 gap-y-1 text-xs">
          {watch.map((item) => (
            <span key={item.key} className="inline-flex flex-wrap items-baseline gap-1">
              <span className="font-semibold text-foreground">{item.label}</span>
              {(item.concepts ?? []).map((entry) => (
                <span
                  key={`${item.key}-c-${entry.name}`}
                  className="rounded bg-muted px-1 text-muted-foreground"
                >
                  {entry.name} {entry.status}
                </span>
              ))}
              {(item.industries ?? []).map((entry) => (
                <span
                  key={`${item.key}-i-${entry.name}`}
                  className="rounded bg-muted px-1 text-muted-foreground"
                >
                  {entry.name} {entry.status}
                </span>
              ))}
            </span>
          ))}
        </div>
      ) : null}

      <p className="text-xs text-muted-foreground">
        多日持续性口径（不按单日重排）：行业强日 =（涨停 ≥1 或 行业指数创 20 日新高）且（资金净流入 &gt;0 或 跑赢全行业中位数）；
        概念强日 = 热榜/热门股概念命中数 ≥5。窗口单位：交易日。状态慢变：持续强 / 调整中 / 升温 / 间歇 / 退潮。
        点击任一板块行进入个股详情（更多代表股、30 日 K 线、业绩/热度标签）。
      </p>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <h4 className="text-sm font-semibold text-foreground">行业板块 · 多日持续强</h4>
        <label className="ml-auto flex items-center gap-1 text-xs text-muted-foreground">
          排序
          <select
            aria-label="行业排序"
            className="rounded border border-border bg-background px-1 py-0.5 text-xs text-foreground"
            value={industrySort}
            onChange={(event) => setIndustrySort(event.target.value as IndustrySortKey)}
          >
            {INDUSTRY_SORT_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      </div>
      {industries.length === 0 ? (
        <p className="mt-1 text-sm text-muted-foreground">暂无行业数据</p>
      ) : (
        <table className="mt-1 w-full min-w-[70rem] text-left text-xs">
          <thead>
            <tr className="text-muted-foreground">
              <th className="py-1 pr-2">板块</th>
              <th className="py-1 pr-2">状态</th>
              <th className="whitespace-nowrap py-1 pr-2 text-right">3日</th>
              <th className="whitespace-nowrap py-1 pr-2 text-right">5日</th>
              <th className="whitespace-nowrap py-1 pr-2 text-right">10日</th>
              <th className="whitespace-nowrap py-1 pr-2 text-right">20日</th>
              <th className="py-1 pr-2">强日轨迹</th>
              <th className="whitespace-nowrap py-1 pr-2 text-right">今日</th>
              <th className="whitespace-nowrap py-1 pr-2 text-right">5日资金</th>
              <th className="whitespace-nowrap py-1 pr-2 text-right">下跌日抗跌</th>
              <th className="py-1 pr-2">领涨 / 个股</th>
            </tr>
          </thead>
          <tbody>
            {sortedIndustryRows.slice(0, 12).map((row, index) => (
              <IndustryRow
                key={row.name}
                row={row}
                index={index}
                onOpen={() => setSelected({ kind: 'industry', name: row.name })}
              />
            ))}
          </tbody>
        </table>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <h4 className="text-sm font-semibold text-foreground">热榜概念 · 多日活跃</h4>
        <label className="ml-auto flex items-center gap-1 text-xs text-muted-foreground">
          排序
          <select
            aria-label="概念排序"
            className="rounded border border-border bg-background px-1 py-0.5 text-xs text-foreground"
            value={conceptSort}
            onChange={(event) => setConceptSort(event.target.value as ConceptSortKey)}
          >
            {CONCEPT_SORT_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      </div>
      {concepts.length === 0 ? (
        <p className="mt-1 text-sm text-muted-foreground">暂无概念数据</p>
      ) : (
        <table className="mt-1 w-full min-w-[64rem] text-left text-xs">
          <thead>
            <tr className="text-muted-foreground">
              <th className="py-1 pr-2">概念</th>
              <th className="py-1 pr-2">状态</th>
              <th className="whitespace-nowrap py-1 pr-2 text-right">3日</th>
              <th className="whitespace-nowrap py-1 pr-2 text-right">5日</th>
              <th className="whitespace-nowrap py-1 pr-2 text-right">10日</th>
              <th className="whitespace-nowrap py-1 pr-2 text-right">20日</th>
              <th className="py-1 pr-2">活跃轨迹</th>
              <th className="whitespace-nowrap py-1 pr-2 text-right">10日热度</th>
              <th className="whitespace-nowrap py-1 pr-2 text-right">最新热度</th>
              <th className="py-1 pr-2">个股（点击查看30日K）</th>
            </tr>
          </thead>
          <tbody>
            {sortedConceptRows.slice(0, 12).map((row, index) => (
              <ConceptRow
                key={row.name}
                row={row}
                index={index}
                onOpen={() => setSelected({ kind: 'concept', name: row.name })}
              />
            ))}
          </tbody>
        </table>
      )}

      {(section.limitations ?? []).length > 0 ? (
        <details className="mt-2 text-[11px] text-muted-foreground">
          <summary className="cursor-pointer">口径与限制</summary>
          <ul className="mt-1 space-y-0.5 pl-4">
            {(section.limitations ?? []).map((item) => (
              <li key={item}>· {item}</li>
            ))}
          </ul>
        </details>
      ) : null}
    </>
  );
}
