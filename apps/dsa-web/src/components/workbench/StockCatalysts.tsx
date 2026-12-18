import { useState } from 'react';
import { Link } from 'react-router-dom';
import type { CatalystEvent, CatalystStock, StockCatalystReview, WorkbenchStockRisk } from '../../api/workbench';
import { safeUrl } from '../../pages/workbenchDisplay';
import { Card } from '../common';
import { ListPager } from './ListPager';
import { StockRiskBadge } from './StockRiskBadge';

const PREVIEW_GROUPS = 3;
const PAGE_SIZE = 10;
const GROUP_PAGE_SIZE = 3;
const LABELS: Record<string, string> = {
  limit_up: '涨停', broken: '炸板', strong: '近 5 日', slow_climb: '阶段上涨', wave_up: '近 20 日',
  hot: '热榜', strategy_picks: '策略矩阵观察', focus_pool: '聚焦池', follow: '跟进',
};
const WHEN = {
  before: '之前发布', old: '此前旧闻', after: '首封后', during: '区间内', uncertain: '先后不明', background: '早期背景',
};
const FACT = { announced: '正式披露', replied: '公司答复', reported: '媒体报道', unverified: '待核实' };

function whenLabel(timing: string, window: CatalystStock['windows'][number]) {
  if (timing === 'after') return window.kind === 'broken' ? '炸板后' : '首封后';
  return WHEN[timing as keyof typeof WHEN] ?? timing;
}

function Source({ event }: { event: CatalystEvent }) {
  const url = safeUrl(event.url);
  return (
    <>
      {url ? <a href={url} target="_blank" rel="noopener noreferrer" className="underline underline-offset-4 hover:text-primary">{event.title}</a> : event.title}
      {event.risk_context && <span className="block text-xs leading-relaxed">摘要：{event.risk_context}</span>}
      <span className="block text-xs leading-relaxed text-muted-foreground">
        {event.published_at.replace('T', ' ')} · {event.source} · {FACT[event.fact_status]}
        {event.relation === 'mention' && ' · 仅提及'}{event.relation === 'sector' && ' · 行业关联'}
      </span>
    </>
  );
}

function StockRow({ row, link, risk }: { row: CatalystStock; link: string; risk?: WorkbenchStockRisk }) {
  const primary = row.events.find(e => e.event_id === row.primary_event_id);
  const warnings = row.events.filter(e => e.counter);
  const later = row.events.find(e => row.post_hoc_event_ids.includes(e.event_id) && !e.counter && e.relation === 'direct');
  return (
    <li className="space-y-1.5 py-3 text-sm leading-relaxed [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <Link to={link} className="font-semibold text-primary hover:underline">{row.name} {row.code}</Link>
        <StockRiskBadge risk={risk} />
        <span className="text-xs text-muted-foreground">{row.tags.map(tag => LABELS[tag]).join(' · ')}</span>
      </div>
      {row.windows.map((w, index) => (
        <div key={`${w.kind}:${w.start}`} className="text-xs leading-relaxed text-muted-foreground">
          {w.start === w.end
            ? `${w.start} ${w.kind === 'broken' ? '炸板' : '首封'} ${w.first_seal ?? '时间缺失'}`
            : `${LABELS[w.kind]} ${w.start} 至 ${w.end}`}
          {w.change_pct != null && ` · ${w.change_pct.toFixed(2)}%`}
          {w.history_limited && ' · 历史覆盖不足'}
          {index > 0 && <p>起点前线索：{row.events.find(e => e.event_id === w.candidate_event_ids[0])?.title ?? '未找到'}</p>}
        </div>
      ))}
      {row.window_missing && <p className="text-xs text-muted-foreground">部分区间缺少日线，未推断起点。</p>}
      {primary ? (
        <p>{row.mode === 'ai' ? 'AI 选出' : '规则匹配'}{primary.timings[0] === 'old' ? '旧闻' : '前置线索'}：<Source event={primary} /></p>
      ) : row.positive_catalysts?.length ? (
        <p>前置线索未确认；但采集到进行中利好催化，见下方（仍待验证）。</p>
      ) : <p>{row.unknown_reason}</p>}
      {row.positive_catalysts?.map((item) => (
        <div key={item.event_id || `${item.date}-${item.event_label}`} className="rounded border border-primary/25 bg-primary/5 px-2 py-1.5 text-xs leading-relaxed">
          <p>
            <span className="font-medium text-primary">利好催化：</span>
            {item.event_label || '利好催化'}
            {item.catalyst_stage ? ` · ${item.catalyst_stage}` : ''}
            {item.date ? ` · ${item.date}` : ''}
            {item.title ? ` · ${item.title}` : ''}
          </p>
          {item.analysis ? <p className="mt-0.5 text-muted-foreground">{item.analysis}</p> : null}
        </div>
      ))}
      {row.events.filter(e => row.secondary_event_ids.includes(e.event_id)).map(e => <p key={e.event_id}>次要线索：<Source event={e} /></p>)}
      {later && <p>{row.windows[0].first_seal ? `${row.windows[0].kind === 'broken' ? '炸板' : '首封'}后材料` : '起点后材料'}（不解释启动）：<Source event={later} /></p>}
      {warnings.map(e => <p key={e.event_id}><span className="font-medium text-amber-700 dark:text-amber-400">风险或反证：</span><Source event={e} /></p>)}
      {row.follow.map(f => (
        <p key={f.day}>
          {f.day} 涨停后第 {f.offset} 个交易日核验：{f.event_ids.length ? `新增 ${f.event_ids.length} 条材料，见时间线` : '暂无后续材料'}
        </p>
      ))}
      {row.events.length > 0 && (
        <details>
          <summary className="cursor-pointer text-primary hover:underline">核对时间线（{row.events.length} 条，起点后 {row.post_hoc_event_ids.length} 条）</summary>
          <ol className="divide-y divide-border/60">
            {row.events.map(e => (
              <li key={e.event_id} className="py-2">
                <p className="text-xs text-muted-foreground">
                  {e.timings.map((t, i) => `${LABELS[row.windows[i].kind]}：${whenLabel(t, row.windows[i])}`).join(' · ')}
                  {e.counter && ' · 风险或反证'}
                </p>
                <Source event={e} />
                <p className="text-xs text-muted-foreground">本机采到 {e.first_seen_at.replace('T', ' ')}{e.occurred_at && ` · 签署日 ${e.occurred_at}`}</p>
              </li>
            ))}
          </ol>
        </details>
      )}
    </li>
  );
}

function Group({ rows, expand, query, risks }: { rows: CatalystStock[]; expand: boolean; query: string; risks?: Record<string, WorkbenchStockRisk> }) {
  const [open, setOpen] = useState(expand);
  const [page, setPage] = useState(1);
  const pageCount = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const safePage = Math.min(Math.max(1, page), pageCount);
  const pageRows = rows.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);
  const first = rows[0];
  const primary = first.events.find(e => e.event_id === first.primary_event_id);
  return (
    <details open={open} onToggle={e => setOpen(e.currentTarget.open)}>
      <summary className="cursor-pointer py-3 text-sm hover:text-primary">
        <span className="font-semibold">{first.group}</span>（{rows.length} 只）
        <span className="text-muted-foreground"> · 展开查看个股与证据</span>
        {first.driver_type === 'sector' && <span className="ml-2 text-xs text-muted-foreground">同板块多股涨停，个股催化未确认</span>}
        {primary && <span className="mt-1 block text-xs text-muted-foreground">{primary.title} · {primary.source} · {primary.published_at.replace('T', ' ')} · {FACT[primary.fact_status]}</span>}
      </summary>
      {open && (
        <ul className="divide-y divide-border/60 border-t border-border/60">
          {pageRows.map(row => <StockRow key={row.code} row={row} link={`/workbench/stock/${row.code}?${query}`} risk={risks?.[row.code]} />)}
        </ul>
      )}
      {open && (
        <ListPager
          page={safePage}
          pageCount={pageCount}
          total={rows.length}
          unit="只"
          onPageChange={setPage}
          className="mb-3"
        />
      )}
    </details>
  );
}

function priority(row: CatalystStock) {
  return row.primary_event_id ? 0 : row.driver_type === 'sector' ? 1 : row.windows.length ? 2 : 3;
}

export function StockCatalysts({ review, asOf, contextDate, risks }: { review?: StockCatalystReview; asOf: string; contextDate: string; risks?: Record<string, WorkbenchStockRisk> }) {
  const [search, setSearch] = useState('');
  const [groupPage, setGroupPage] = useState(1);
  const [filter, setFilter] = useState('');
  if (!review || review.as_of !== asOf) return null;
  const { rows, coverage } = review;
  const other = coverage.total - coverage.with_primary - coverage.only_later - coverage.without_evidence;
  const keyword = search.trim().toLowerCase();
  const groups = new Map<string, CatalystStock[]>();
  for (const row of rows) {
    if (keyword && !`${row.name} ${row.code} ${row.group}`.toLowerCase().includes(keyword)
      && !row.events.some(event => event.title.toLowerCase().includes(keyword))) continue;
    if (filter === 'primary' && !row.primary_event_id) continue;
    if (filter === 'ai' && (row.mode !== 'ai' || !row.primary_event_id)) continue;
    if (filter === 'unknown' && (row.primary_event_id || !row.windows.length)) continue;
    if (filter === 'risk' && !row.counter_event_ids.length) continue;
    if (filter === 'follow' && !row.follow.length) continue;
    const group = groups.get(row.group) ?? [];
    group.push(row);
    groups.set(row.group, group);
  }
  const sorted = [...groups.values()].sort((a, b) => priority(a[0]) - priority(b[0]) || b.length - a.length);
  const filtered = Boolean(keyword || filter);
  const groupPageCount = Math.max(1, Math.ceil(sorted.length / GROUP_PAGE_SIZE));
  const safeGroupPage = Math.min(Math.max(1, groupPage), groupPageCount);
  const visibleGroups = filtered
    ? sorted
    : sorted.slice((safeGroupPage - 1) * GROUP_PAGE_SIZE, safeGroupPage * GROUP_PAGE_SIZE);
  return (
    <section aria-label="上涨线索">
      <Card>
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-lg font-semibold text-foreground">上涨线索</h3>
          <span className="text-xs text-muted-foreground">{asOf} · 核查 {coverage.total} 只，含涨停 {coverage.limit_up} 只</span>
        </div>
        <p className="mt-1 text-sm leading-relaxed">前置线索 {coverage.with_primary} 只 · 仅后续材料 {coverage.only_later} 只 · 其他待核 {other} 只 · 无材料 {coverage.without_evidence} 只</p>
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
          {coverage.with_official > 0 && `其中 ${coverage.with_official} 只有正式披露。`}
          {coverage.ai_total ? `有可选证据的 ${coverage.ai_total} 只中，AI 已核查 ${coverage.ai_matched} 只，其余按规则整理${coverage.ai_skipped ? `（超出预算未送模型 ${coverage.ai_skipped} 只）` : ''}。` : '没有可供 AI 选择的前置证据。'}
          按首封或区间起点核对，时间在前不代表因果。
        </p>
        {coverage.errors.length > 0 || coverage.news_checked < coverage.total ? (
          <details className="mt-1 text-xs leading-relaxed text-amber-700 dark:text-amber-400">
            <summary className="cursor-pointer">覆盖不全：当日个股新闻已查 {coverage.news_checked}/{coverage.total} 只，查看缺口</summary>
            {coverage.news_checked < coverage.total && <p>未查到当日缓存的股票只使用已有归档。</p>}
            {coverage.errors.map(error => <p key={error}>{error}</p>)}
          </details>
        ) : null}
        <div className="mt-3 flex flex-wrap gap-2 text-sm">
          <input type="search" aria-label="搜索代码、名称、主线或消息标题" placeholder="搜股票、主线或消息" value={search} onChange={e => { setSearch(e.target.value); setGroupPage(1); }} className="min-w-0 flex-1 rounded-md border border-border bg-background px-3 py-2 placeholder:text-muted-foreground sm:max-w-xs" />
          <select aria-label="核查范围" value={filter} onChange={e => { setFilter(e.target.value); setGroupPage(1); }} className="rounded-md border border-border bg-background px-2 py-2">
            <option value="">全部线索</option>
            <option value="primary">有前置线索</option>
            <option value="ai">AI 已选出</option>
            <option value="unknown">催化未明</option>
            <option value="risk">风险与反证</option>
            <option value="follow">后续核验</option>
          </select>
        </div>
        {filtered && sorted.length > 0 && (
          <p role="status" className="mt-2 text-xs text-muted-foreground">
            找到 {sorted.reduce((sum, group) => sum + group.length, 0)} 只{keyword && '，搜索范围包含后续材料的标题。'}
          </p>
        )}
        <div className="mt-2 divide-y divide-border/60">
          {visibleGroups.map(group => (
            <Group key={`${group[0].group}:${keyword}:${filter}`} rows={group} expand={!!keyword && group.length <= PREVIEW_GROUPS} query={`as_of=${asOf}&date=${contextDate}`} risks={risks} />
          ))}
          {!sorted.length && <p className="py-3 text-sm text-muted-foreground">{filtered ? '没有匹配的股票，请换个关键词或核查范围。' : '暂无同日候选。'}</p>}
        </div>
        {!filtered && (
          <ListPager
            page={safeGroupPage}
            pageCount={groupPageCount}
            total={sorted.length}
            unit="组"
            onPageChange={setGroupPage}
          />
        )}
      </Card>
    </section>
  );
}
