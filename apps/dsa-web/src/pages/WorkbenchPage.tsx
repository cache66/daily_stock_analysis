import type React from 'react';
import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigationType, useSearchParams } from 'react-router-dom';
import { ArrowRight, CalendarDays, RefreshCw } from 'lucide-react';
import { AppPage, Badge, Card, InlineAlert, Loading, PageHeader, Tooltip } from '../components/common';
import {
  workbenchApi,
  type WorkbenchFocusRow,
  type WorkbenchHome,
  type WorkbenchLedgerRow,
  type WorkbenchSourceHealth,
  type WorkbenchTriggerItem,
} from '../api/workbench';
import { useTrackReviewActions } from '../hooks/useTrackReviewActions';
import { TrackReviewActions, TrackReviewFeedback } from '../components/workbench/TrackReviewActions';
import { CompanyClueFacts, CompanyClueMore, CompanyClues } from '../components/workbench/CompanyClues';
import { ReviewSection } from '../components/workbench/ReviewSection';
import { ReviewShortlist } from '../components/workbench/ReviewShortlist';
import { StockCatalysts } from '../components/workbench/StockCatalysts';
import { ImportantEvents } from '../components/workbench/ImportantEvents';
import { focusReasonText, lhbTag, limitStatText, slowClimbFlowText, wanText } from './workbenchDisplay';

const STATUS_TONE: Record<string, 'default' | 'success' | 'warning' | 'danger'> = {
  ok: 'success',
  limited: 'warning',
  pending: 'warning',
  missing: 'danger',
};

// 转折信号按三态上色：确认=绿、初现=黄、出清=中性（2026-12-04 用户口径：出清中别用红色）
const TURN_TONE: Record<string, 'success' | 'warning' | 'default'> = {
  confirmed: 'success',
  emerging: 'warning',
  flushing: 'default',
};

function reasonSummary(hot?: WorkbenchHome['sections']['hot_board']): string {
  if (!hot?.reason_total) return '';
  const matched = hot.reason_matched ?? 0;
  const fallback = hot.reason_fallback ?? 0;
  const missing = hot.reason_total - matched - fallback;
  return ` · AI 归纳 ${matched}/${hot.reason_total} 行 · 原始证据 ${fallback} 行${missing ? ` · 暂无解释 ${missing} 行` : ''}`;
}

function listSummary(
  section: { status: string; stale?: boolean; as_of?: string | null } | undefined,
  summary: string,
): string {
  if (section?.status !== 'ok') return '待更新';
  return section.stale ? `${summary} · ${section.as_of ?? '旧'} 快照` : summary;
}

function pct(value?: number | null, digits = 1): string {
  if (value === null || value === undefined) return '—';
  return `${(value * 100).toFixed(digits)}%`;
}

/** A 股口径：红涨绿跌。全页涨跌类数字统一用它（2026-12-07 统一） */
function changeTone(value?: number | null): string {
  return (value ?? 0) >= 0 ? 'text-rose-600' : 'text-emerald-600';
}

/** 聚焦池候选的证据维度：热度 / 资金 / 结构，分别标注有没有证据（缺证据不算确认） */
function focusEvidenceDims(row: WorkbenchFocusRow): Array<{ label: string; value: string; ok: boolean }> {
  const reasons = row.reasons ?? [];
  const capital = Boolean(row.in_lhb || row.in_limit_up);
  // 2026-12-07 之前的快照没有这两个字段，按理由文本兜底
  const structureMissing = Boolean(
    row.structure_missing_ma20 ?? reasons.some((reason) => reason.includes('MA20 数据缺失')),
  );
  const structureOk = Boolean(row.in_structure ?? reasons.some((reason) => reason.includes('站稳 MA20')));
  return [
    { label: '热度', value: row.in_hot ? '✓' : '—', ok: Boolean(row.in_hot) },
    { label: '资金', value: capital ? '✓' : '—', ok: capital },
    {
      label: '结构',
      value: structureOk ? '✓' : structureMissing ? '未确认' : '—',
      ok: structureOk,
    },
  ];
}

/**
 * 账本读法：只比补录回溯里样本 ≥30 的档位，给出最好/最差与差距。
 * 只描述回溯结果，不下「优先跟」的策略结论；两档没有前向样本时明确写出来。
 */
function LedgerSpread({
  rows,
  forward,
}: {
  rows: WorkbenchLedgerRow[];
  forward: WorkbenchLedgerRow[];
}) {
  const ranked = rows
    .filter(
      (row) =>
        row.n >= 30 &&
        (row.matured ?? 0) >= 30 &&
        row.ret3 !== null &&
        row.ret3 !== undefined,
    )
    .sort((a, b) => (b.ret3 ?? 0) - (a.ret3 ?? 0));
  if (ranked.length < 2) return null;
  const best = ranked[0];
  const worst = ranked[ranked.length - 1];
  const gap = ((best.ret3 ?? 0) - (worst.ret3 ?? 0)) * 100;
  const labelOf = (row: WorkbenchLedgerRow) =>
    // 长中文档位名已含位置语义，bucket 只剩英文枚举时不要拼出来
    row.bucket && /[\u4e00-\u9fa5]/.test(row.bucket) ? `${row.label}·${row.bucket}` : row.label;
  // 前向区里是否已有同档（label + bucket 相同）的到期样本，决定最后一句怎么写
  const hasForward = (row: WorkbenchLedgerRow) =>
    forward.some(
      (item) =>
        item.label === row.label &&
        (item.bucket ?? '') === (row.bucket ?? '') &&
        (item.matured ?? 0) > 0,
    );
  const covered = hasForward(best) || hasForward(worst);
  return (
    <p className="mt-2 rounded border border-border/60 bg-muted/30 px-2 py-1 text-xs">
      <b>补录回溯</b>（不是实盘成绩）：「{labelOf(best)}」T+3 均值{' '}
      <b className={changeTone(best.ret3)}>{pct(best.ret3, 2)}</b>
      （{(best.matured ?? 0)}/{best.n} 条到期）；「{labelOf(worst)}」T+3 均值{' '}
      <b className={changeTone(worst.ret3)}>{pct(worst.ret3, 2)}</b>
      （{(worst.matured ?? 0)}/{worst.n} 条到期）。两档相差 {gap.toFixed(1)} 个百分点，
      {covered ? '前向样本已到期，可直接对照。' : '尚无这两档的前向对照。'}
    </p>
  );
}

// 成交额无方向，不加正负号（资金流才带 +/-，见个股页）
function amountText(value?: number | null): string {
  if (value === null || value === undefined) return '—';
  const yi = value / 1e8;
  return Math.abs(yi) >= 1 ? `${yi.toFixed(2)}亿` : `${(value / 1e4).toFixed(0)}万`;
}

// observe 产物里的收益已是百分数（11.61 表示 11.61%），不要再乘 100
function pctRaw(value?: number | null, digits = 2): string {
  if (value === null || value === undefined) return '—';
  return `${value.toFixed(digits)}%`;
}

// 后端给的是 main / chinext / star / bse，页面上不要直接显示英文枚举
function boardLabel(board?: string | null): string {
  switch (board) {
    case 'main':
      return '主板';
    case 'chinext':
      return '创业板';
    case 'star':
      return '科创板';
    case 'bse':
      return '北交所';
    default:
      return board ?? '';
  }
}

type SortDir = 'asc' | 'desc';
type SortState = { key: string; dir: SortDir };

/**
 * 表头排序：点一次切换升/降序。
 *
 * 缺值（null / 空串）永远排最后，不受升序降序影响——否则「没取到数据」的票
 * 会在降序时抢占第一屏，看起来像真有异常。时间字段是零填充的 HH:MM:SS，
 * 直接按字符串比较即可，无需转 Date。
 */
function sortRows<T>(rows: T[], state: SortState, pick: (row: T) => number | string | null | undefined): T[] {
  const factor = state.dir === 'asc' ? 1 : -1;
  return [...rows].sort((left, right) => {
    const a = pick(left);
    const b = pick(right);
    const aMissing = a === null || a === undefined || a === '';
    const bMissing = b === null || b === undefined || b === '';
    if (aMissing && bMissing) return 0;
    if (aMissing) return 1;
    if (bMissing) return -1;
    if (typeof a === 'number' && typeof b === 'number') return (a - b) * factor;
    return String(a).localeCompare(String(b), 'zh-Hans-CN') * factor;
  });
}

function SortHeader({
  label,
  sortKey,
  state,
  onChange,
  title,
}: {
  label: string;
  sortKey: string;
  state: SortState;
  onChange: (next: SortState) => void;
  title?: string;
}) {
  const active = state.key === sortKey;
  const toggle = () => {
    onChange({ key: sortKey, dir: active && state.dir === 'desc' ? 'asc' : 'desc' });
  };
  return (
    <th className="whitespace-nowrap py-1 pr-2" title={title ?? `按${label}排序`}>
      <button
        type="button"
        onClick={toggle}
        className={`inline-flex items-center gap-0.5 hover:text-foreground ${active ? 'text-primary' : ''}`}
      >
        {label}
        <span className="text-[10px]">{active ? (state.dir === 'desc' ? '▼' : '▲') : '↕'}</span>
      </button>
    </th>
  );
}

// 数据下载是否正常：只关心「核心有没有断」，降级接口只在悬停里列出，不占版面
function sourceHealthSummary(health?: WorkbenchSourceHealth): { dot: string; text: string } {
  if (!health || health.status === 'pending') {
    return { dot: 'bg-slate-400', text: '数据未体检' };
  }
  const coreDown = health.core_down ?? [];
  if (coreDown.length > 0) {
    return { dot: 'bg-rose-500', text: `数据异常（${coreDown.length} 个核心源不可用）` };
  }
  const degraded = health.degraded ?? [];
  if (degraded.length > 0) {
    return { dot: 'bg-amber-500', text: `数据正常（${degraded.length} 个接口降级）` };
  }
  return { dot: 'bg-emerald-500', text: '数据正常' };
}

// 同一游资营业部在 ≥N 个交易日反复出现在买方 = 资金在来回接力（阈值与 config/triggers.json 对齐）
const SLOW_RELAY_DAYS_MIN = 3;
// 先读各组前几名，再按需展开快照中其余候选。
const SCAN_PREVIEW_ROWS = 5;

function patternRowsCount(
  rankRows: Array<{ pattern?: { key: string } | null }>,
  upRows: Array<{ pattern?: { key: string } | null }>,
): number {
  return [...rankRows, ...upRows].filter((row) => row.pattern?.key === 'base_pullback').length;
}
const TRIGGER_GROUPS = [
  { name: 'sharp_drop', title: '短期急跌榜', period: '局部高点 → 首次达到急跌门槛', order: '未修复跌幅优先，再看时间', decline: true },
  { name: 'quick_pullback', title: '急涨短回踩再涨', period: '底部 → 波段高 → 回踩低点 → 今天', order: '前面涨势优先，再看今日反弹', decline: false },
  { name: 'crash_stall', title: '急涨急跌后止跌', period: '高点 → 谷底', order: '跌速优先，已失效单列', decline: true },
  { name: 'flow_dip', title: '资金逆势接', period: '高点 → 谷底', order: '跌速优先，已见净买、不要求企稳', decline: true },
  { name: 'slide_stall', title: '深跌后跌不动', period: '区间高点 → 扫描日', order: '跌速优先', decline: true },
  { name: 'stall', title: '横盘跌不动', period: '横盘首尾收盘', order: '当日涨停、异动优先', decline: false },
  { name: 'breakout', title: '走强', period: '前收 → 扫描日', order: '量比高的在前', decline: false },
  { name: 'breakout_pending', title: '走强待确认', period: '前收 → 扫描日', order: '仍需次日复核', decline: false },
  { name: 'slow_climb', title: '小涨连绵', period: '观察窗口首尾收盘', order: '先看 A 档，再看资金接力', decline: false },
] as const;

function triggerEvidence(item: WorkbenchTriggerItem, group: string): string {
  const parts = [item.why];
  if (group === 'slow_climb') {
    parts.push(
      item.stage === 'extended' ? '高位' : item.stage === 'mid' ? '中段' : item.stage === 'early' ? '起步' : '',
      item.phase === 'pullback' ? '回踩中' : item.phase === 'climbing' ? '沿均线上行' : '',
      item.grade ? `${item.grade} 档` : '',
      item.market_ret20_pct != null ? `大盘 20 日 ${pctRaw(item.market_ret20_pct)}` : '',
      slowClimbFlowText(item),
    );
  }
  return parts.filter(Boolean).join(' · ');
}

const Sparkline: React.FC<{ points?: number[] }> = ({ points }) => {
  if (!points || points.length < 2) return null;
  const width = 88;
  const height = 26;
  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = max - min || 1;
  const path = points
    .map((value, index) => {
      const x = (index / (points.length - 1)) * width;
      const y = height - ((value - min) / span) * height;
      return `${index === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
  const up = points[points.length - 1] >= points[0];
  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      className={up ? 'shrink-0 text-rose-500' : 'shrink-0 text-emerald-500'}
      aria-hidden="true"
    >
      <path d={path} fill="none" stroke="currentColor" strokeWidth={1.5} />
    </svg>
  );
};

const CandleSparkline: React.FC<{ bars?: Array<[number, number, number, number]> }> = ({ bars }) => {
  if (!bars || bars.length < 2) return null;
  const width = 112;
  const height = 34;
  const low = Math.min(...bars.map(([, , candleLow]) => candleLow));
  const high = Math.max(...bars.map(([, candleHigh]) => candleHigh));
  const span = high - low || 1;
  const padding = 2;
  const slot = (width - padding * 2) / bars.length;
  const bodyWidth = Math.max(1.2, slot * 0.55);
  const y = (value: number) => height - 1 - ((value - low) / span) * (height - 2);
  return (
    <svg
      data-testid="candle-spark"
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      className="shrink-0"
      role="img"
      aria-label="近 20 个交易日 K 线"
    >
      {bars.map(([open, candleHigh, candleLow, close], index) => {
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
};

export const WorkbenchPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();
  const navigationType = useNavigationType();
  const scrollRestored = useRef(false);
  // ⑤ 炸板跟踪 / 研究跟踪 / 短线方法 / 个股页都是独立路由：返回时把滚动位置放回原处
  const scrollKey = `workbench-scroll:${location.key}`;
  const date = searchParams.get('date') ?? '';
  const [data, setData] = useState<WorkbenchHome | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // 快讯展开后默认只显示 10 条，可查看全部
  const [newsExpanded, setNewsExpanded] = useState(false);
  // 涨停榜默认前 15 只（按主动性排序），可展开全部
  const [limitUpExpanded, setLimitUpExpanded] = useState(false);
  // 账本按分档展开明细（哪几只票、后来多少）；明细默认前 40 只，可单档展开全部
  const [ledgerOpen, setLedgerOpen] = useState<string | null>(null);
  const [ledgerAllOpen, setLedgerAllOpen] = useState<Record<string, boolean>>({});
  // 触发扫描展开后，按组预览，可单独展开完整名单
  const [scanExpanded, setScanExpanded] = useState<Record<string, boolean>>({});
  // 热榜是实时数据：快照不会自己更新，提供手动刷新
  const [hotRefreshing, setHotRefreshing] = useState(false);
  const [hotPattern, setHotPattern] = useState<'all' | 'base_pullback'>('all');
  // 飙升榜更像当天突发的搜索异动，默认收起，人气榜保持可见
  const [hotUpOpen, setHotUpOpen] = useState(false);
  // 个股快讯：收盘后新闻还在更新 + 需要按多空筛
  const [newsRefreshing, setNewsRefreshing] = useState(false);
  const [newsError, setNewsError] = useState<string | null>(null);
  const [newsPolarity, setNewsPolarity] = useState<string>('全部');
  // ④ 涨停 / ③ 炸板两张表支持点表头排序；默认沿用后端口径（主动性 / 炸板次数）
  const [limitUpSort, setLimitUpSort] = useState<SortState>({ key: 'initiative', dir: 'desc' });
  const [brokenSort, setBrokenSort] = useState<SortState>({ key: 'break_count', dir: 'desc' });
  // 页面只读缓存：新日期还没生成时后端返回 pending，这里每 3 秒自动问一次（上限 20 次）
  const [pendingTries, setPendingTries] = useState(0);

  // 离开页面时记住当前滚动位置（按 history entry）。必须用 layout cleanup：
  // 路由切到独立页面后文档变短，浏览器会把 scrollY 夹到 0，passive cleanup 拿到的就是 0。
  useLayoutEffect(() => {
    const key = scrollKey;
    return () => {
      try {
        sessionStorage.setItem(key, String(window.scrollY));
      } catch {
        // 隐私模式禁用存储时忽略：最多回到顶部，不影响功能
      }
    };
  }, [scrollKey]);

  useEffect(() => {
    if (scrollRestored.current) return;
    if (navigationType !== 'POP') {
      scrollRestored.current = true;
      return;
    }
    // pending 时页面只渲染进度占位，等正文出来再滚，否则 document 高度不够会被夹到顶部
    if (!data || data.pending) return;
    scrollRestored.current = true;
    let saved = 0;
    try {
      saved = Number(sessionStorage.getItem(scrollKey) ?? '');
    } catch {
      saved = 0;
    }
    if (!Number.isFinite(saved) || saved <= 0) return;
    const frame = globalThis.requestAnimationFrame(() => window.scrollTo({ top: saved }));
    return () => globalThis.cancelAnimationFrame(frame);
  }, [data, navigationType, scrollKey]);

  const load = useCallback(async (force = false) => {
    setLoading(true);
    setError(null);
    try {
      setData(await workbenchApi.getHome(date || undefined, force));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setLoading(false);
    }
  }, [date]);

  const trackActions = useTrackReviewActions(() => load(true));

  const refreshHotBoard = useCallback(async () => {
    setHotRefreshing(true);
    try {
      const result = await workbenchApi.refreshHotBoard(date || undefined, true);
      if (!result.ok) {
        const reason = result.reason || result.failures?.join('；') || '上游未返回热榜数据，请稍后重试';
        setError(`热榜刷新失败：${reason}`);
        return;
      }
      await load(true);
    } catch (exc) {
      setError(`热榜刷新失败：${exc instanceof Error ? exc.message : String(exc)}`);
    } finally {
      setHotRefreshing(false);
    }
  }, [date, load]);

  // 快讯快照是夜间抓的，收盘后仍在更新：给一个手动重抓入口（只抓不评估，约 5~10 秒）
  const refreshStockNews = useCallback(async () => {
    setNewsRefreshing(true);
    setNewsError(null);
    try {
      const result = await workbenchApi.refreshStockNews(date || undefined);
      if (!result.ok) {
        setNewsError(result.reason ? `快讯刷新失败：${result.reason}` : '快讯刷新失败');
        return;
      }
      const fresh = result.stock_news;
      if (fresh) {
        // 只替换个股快讯分区：不重新请求整页，避免页面回到「复盘生成中」。
        setData((prev) => prev ? { ...prev, sections: { ...prev.sections, stock_news: fresh } } : prev);
        setNewsExpanded(false);
      }
    } catch (exc) {
      setNewsError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setNewsRefreshing(false);
    }
  }, [date]);

  useEffect(() => {
    void load();
  }, [load]);

  // 复盘产物还在生成时不要干等：每 3 秒重试一次，最多 20 次（约 1 分钟）
  useEffect(() => {
    if (!data?.pending) {
      setPendingTries(0);
      return;
    }
    if (pendingTries >= 20) return;
    const timer = globalThis.setTimeout(() => {
      setPendingTries((count) => count + 1);
      void load();
    }, 3000);
    return () => globalThis.clearTimeout(timer);
  }, [data?.pending, pendingTries, load]);

  const review = data?.sections.market_review ?? null;
  const brief = data?.sections.broken_followup_brief ?? null;
  const recentBreaks = data?.sections.recent_breaks ?? null;
  // ④ 涨停榜里标出「近 N 日炸过板」：炸板→再涨停是炸板跟踪最常被问的链路
  const recentBreakMap = new Map((recentBreaks?.rows ?? []).map((item) => [item.code, item]));
  // 行业列带上当天该行业涨停家数，省得再回 ② 板块表对照
  const industryLimitUp = new Map((review?.industry_limit_up ?? []).map((item) => [item.industry, item.count]));
  const contextDate = date || data?.review_as_of || data?.as_of || '';

  // 页面只读缓存：复盘还没生成好时只显示进度，不在请求里冷算（冷算 15s 会超时）
  if (data?.pending) {
    return (
      <AppPage>
        <PageHeader
          title="每日复盘"
          description={`${contextDate || '今天'} 的复盘还在生成；页面只读缓存，生成好会自动刷新`}
        />
        <div className="rounded-md border border-border/60 bg-card p-6 text-sm">
          <p className="font-medium">正在生成 {contextDate || '今天'} 的复盘…</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {data.stale_reason ?? '约 20 秒，页面会自动刷新'}
          </p>
          {pendingTries >= 20 ? (
            <button
              type="button"
              className="mt-3 text-xs text-primary underline-offset-2 hover:underline"
              onClick={() => void load()}
            >
              还没好？点这里重新检查
            </button>
          ) : null}
        </div>
      </AppPage>
    );
  }

  return (
    <AppPage>
      <PageHeader
        title="每日复盘"
        description="先看最多 3 只，其他名单按需展开。"
        className="max-sm:p-3"
        actions={
          <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
            <CalendarDays className="hidden h-4 w-4 shrink-0 text-muted-foreground sm:block" />
            <input
              type="date"
              value={date || data?.review_as_of || data?.as_of || ''}
              onChange={(event) => {
                const next = new URLSearchParams(searchParams);
                if (event.target.value) next.set('date', event.target.value);
                else next.delete('date');
                setSearchParams(next);
              }}
              className="rounded-md border border-input bg-background px-2 py-1 text-sm"
              aria-label="切换交易日"
            />
            <button type="button" className="shrink-0 whitespace-nowrap text-sm text-primary disabled:opacity-50" disabled={!date}
              onClick={() => {
                const next = new URLSearchParams(searchParams);
                next.delete('date');
                setSearchParams(next);
              }}>最新</button>
            <button
              type="button"
              onClick={() => void load(true)}
              title="强制重算（默认直接读缓存）"
              className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-input px-2 py-1 text-sm hover:bg-accent"
            >
              <RefreshCw className="h-3.5 w-3.5" /> 重算
            </button>
          </div>
        }
      />

      {loading ? <Loading /> : null}
      {data?.stale ? (
        <div className="mb-3 flex flex-wrap items-center gap-2 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-800">
          <span>{data.stale_reason ?? '缓存已过期，正在后台重算（先显示上一轮结果）'}</span>
          <button
            type="button"
            className="rounded border border-amber-400 px-2 py-0.5 hover:bg-amber-100"
            onClick={() => void load(true)}
          >
            立即重算
          </button>
        </div>
      ) : null}
      {error ? <InlineAlert variant="danger" title="加载失败" message={error} /> : null}

      {data && review ? (
        <div key={`${location.key}:${data.review_as_of ?? data.as_of}`} className="mt-4 space-y-4">
          <Card className="max-sm:p-3">
            <div className="flex flex-wrap items-center gap-2 text-sm sm:gap-3">
              <Badge variant={STATUS_TONE[data.market.status] ?? 'default'}>
                市场：{data.market.status === 'ok' ? '已计算' : data.market.status}
              </Badge>
              <span className="text-muted-foreground">
                复盘 {data.review_as_of ?? data.as_of}｜热榜 {data.sections.hot_board?.as_of ?? '—'}｜横截面{' '}
                {data.as_of}
              </span>
              {data.generated_at ? (
                <span className="text-xs text-muted-foreground">
                  生成 {data.generated_at.slice(11, 19)}
                  {data.cached ? '（缓存）' : '（刚重算）'}
                </span>
              ) : null}
              <span>{data.market.evidence ?? data.market.reason ?? '—'}</span>
              {(() => {
                const health = data.sections.source_health;
                const summary = sourceHealthSummary(health);
                const degraded = health?.degraded ?? [];
                const coreDown = health?.core_down ?? [];
                return (
                  <Tooltip
                    content={
                      <span className="block space-y-1">
                        <span className="block">
                          探针 {health?.ok ?? '—'}/{health?.total ?? '—'} 正常
                          {health?.generated_at ? ` · 生成 ${health.generated_at}` : ''}
                        </span>
                        {coreDown.length > 0 ? (
                          <span className="block">核心不可用：{coreDown.join('、')}</span>
                        ) : null}
                        {degraded.length > 0 ? (
                          <span className="block">降级接口：{degraded.join('、')}</span>
                        ) : null}
                        {(health?.core_groups ?? []).length > 0 ? (
                          <span className="block">
                            {(health?.core_groups ?? [])
                              .map((group) => `${group.name}${group.ok ? '' : '（不可用）'}`)
                              .join(' / ')}
                          </span>
                        ) : null}
                      </span>
                    }
                  >
                    <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                      <span className={`h-1.5 w-1.5 rounded-full ${summary.dot}`} />
                      {summary.text}
                    </span>
                  </Tooltip>
                );
              })()}
            </div>
            {data.market.turn_signal ? (
              <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
                <Badge variant={TURN_TONE[data.market.turn_signal.verdict ?? ''] ?? 'default'}>
                  转折：{data.market.turn_signal.verdict_label}
                </Badge>
                <details className="text-muted-foreground">
                  <summary className="cursor-pointer">查看指标与判定标准</summary>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {data.market.turn_signal.conditions.filter((item) => item.state).map((item) => (
                      <span key={item.key}>{item.label} {item.display}（{item.state_label}）</span>
                    ))}
                  </div>
                  <p className="mt-2">{data.market.turn_signal.baseline}</p>
                </details>
              </div>
            ) : null}
            {data.review_as_of && data.review_as_of !== data.as_of ? (
              <p className="mt-2 text-xs text-amber-600">
                {data.review_as_of} 日线只同步到 {data.data_coverage?.bars ?? 0}/{data.data_coverage?.peak ?? 0} 只，
                涨幅与横截面指标按 {data.as_of} 收盘计算；涨停/炸板复盘用 {data.review_as_of} 收盘数据。
              </p>
            ) : null}
          </Card>

          {(() => {
            // 首屏摘要（2026-12-07 用户口径）：先回答「看的是哪天 / 今天变了什么 / 先核查哪几只」
            const hotBoard = data.sections.hot_board;
            const focus = data.sections.focus_pool;
            const deltaItems = data.market.deltas?.items ?? {};
            const deltaSpecs: Array<{ key: string; label: string; fmt: (value: number) => string }> = [
              { key: 'limit_down', label: '跌停', fmt: (value) => `${value} 家` },
              { key: 'above_ma20_ratio', label: '站上 MA20', fmt: (value) => `${(value * 100).toFixed(1)}%` },
              { key: 'limit_up', label: '涨停', fmt: (value) => `${value} 家` },
            ];
            const deltas = deltaSpecs
              .filter((spec) => deltaItems[spec.key])
              .map((spec) => {
                const row = deltaItems[spec.key];
                return `${spec.label} ${spec.fmt(row.prev)} → ${spec.fmt(row.now)}`;
              })
              .slice(0, 3);
            const issues: string[] = [];
            for (const row of data.sections.receipts?.failed ?? []) {
              const exit = row.exit_code === null || row.exit_code === undefined ? '' : `，exit ${row.exit_code}`;
              issues.push(`步骤 ${row.step} 失败（${row.status}${exit}）`);
            }
            const missingSteps = data.sections.receipts?.missing_steps ?? [];
            if (missingSteps.length > 0) issues.push(`缺少步骤回执：${missingSteps.join('、')}`);
            const modules: Array<[string, { status?: string } | undefined]> = [
              ['热榜', hotBoard],
              ['聚焦池', focus],
              ['强势票', data.sections.strong_watch],
              ['触发扫描', data.sections.trigger_scan],
            ];
            for (const [name, section] of modules) {
              if (section && section.status && section.status !== 'ok') {
                issues.push(`${name} 未就绪（${section.status}）`);
              }
            }
            return (
              <Card title="今天变了什么" className="max-sm:p-3">
                {deltas.length > 0 ? (
                  <p className="mt-2 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-sm">
                    <span className="text-xs text-muted-foreground">
                      对比上一交易日（{data.market.deltas?.prev_date ?? '—'}）：
                    </span>
                    {deltas.map((line) => (
                      <span key={line}>{line}</span>
                    ))}
                  </p>
                ) : null}
                {issues.length > 0 ? (
                  <div className="mt-2 rounded border border-amber-300 bg-amber-50 px-2 py-1 text-xs text-amber-800">
                    <b>本轮要打折看：</b>
                    {issues.slice(0, 4).join('；')}
                    {issues.length > 4 ? `；其余 ${issues.length - 4} 条见页底「数据限制」` : ''}
                  </div>
                ) : null}
                <ReviewShortlist data={data} contextDate={contextDate} />
              </Card>
            );
          })()}

          <StockCatalysts
            key={data.review_as_of ?? data.as_of}
            review={data.sections.stock_catalysts}
            asOf={data.review_as_of ?? data.as_of}
            contextDate={contextDate}
          />
          <ImportantEvents events={data.sections.important_events} asOf={data.review_as_of ?? data.as_of} />

          <Card title={`① ${review.as_of} 市场怎么走`}>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
              <span>
                涨停 <b className="text-rose-600">{review.summary.limit_up ?? 0}</b> 家
              </span>
              <span>
                炸板 <b className="text-amber-600">{review.summary.broken ?? 0}</b> 家
              </span>
              <span>
                跌停 <b className="text-emerald-600">{review.summary.limit_down ?? 0}</b> 家
              </span>
              <span>
                封板率 <b>{pct(review.summary.seal_rate)}</b>
              </span>
              <span>
                最高 <b>{review.summary.highest_boards ?? 0}</b> 连板
              </span>
              {review.summary.seal_amount_total_yi != null ? (
                <span className="text-muted-foreground">封单合计 {review.summary.seal_amount_total_yi} 亿</span>
              ) : null}
              <Badge variant={review.status === 'ok' ? 'success' : 'warning'}>
                {review.source === 'eastmoney_zt_pool' ? '东财涨停池' : review.source === 'local_daily_approx' ? '日线近似' : '缺失'}
              </Badge>
            </div>
            {review.ladder.length > 0 ? (
              <details className="mt-3 text-xs">
                <summary className="cursor-pointer text-muted-foreground">
                  连板梯队 · {review.ladder.map((tier) => `${tier.label} ${tier.count} 家`).join(' · ')}
                </summary>
                <div className="mt-2 flex flex-wrap gap-2">
                  {review.ladder.map((tier) => (
                    <span key={tier.boards} className="rounded-md border border-border px-2 py-1 text-xs">
                      <b>{tier.label}</b> {tier.count} 家
                      <span className="ml-1 text-muted-foreground">{tier.names.slice(0, 3).join('、')}</span>
                    </span>
                  ))}
                </div>
              </details>
            ) : null}
            {review.status !== 'ok' ? (
              <p className="mt-2 text-xs text-muted-foreground">{review.limitations[0] ?? review.reason}</p>
            ) : null}
          </Card>

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="sectors"
            title="② 板块"
            summary={listSummary(review, `按涨停家数 · ${review.sectors.length} 个行业`)}
          >
            {review.sectors.length === 0 ? (
              <p className="text-sm text-muted-foreground">今日没有可统计的涨停板块。</p>
            ) : (
              <>
                <div className="mt-2">
                  <table className="w-full text-left text-xs">
                <thead className="text-muted-foreground">
                  <tr>
                    <th className="py-1">行业（涨停池口径）</th>
                    <th>板块涨幅</th>
                    <th>涨停</th>
                    <th>炸板</th>
                    <th>涨/跌家数</th>
                    <th>领涨股</th>
                  </tr>
                </thead>
                <tbody>
                  {review.sectors.map((row) => (
                    <tr key={row.industry} className="border-t border-border/50">
                      <td className="py-1">{row.industry}</td>
                      <td className={row.board_change == null ? '' : row.board_change >= 0 ? 'text-rose-600' : 'text-emerald-600'}>
                        {row.board_change == null ? '—' : `${row.board_change.toFixed(2)}%`}
                      </td>
                      <td>{row.limit_up}</td>
                      <td>{row.broken > 0 ? <span className="text-amber-600">{row.broken}</span> : 0}</td>
                      <td className="text-muted-foreground">
                        {row.up == null ? '—' : `${row.up}/${row.down}`}
                      </td>
                      <td className="text-muted-foreground">
                        {row.leader ? `${row.leader} ${row.leader_change?.toFixed(2)}%` : '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
                </div>
                <p className="mt-2 text-xs text-muted-foreground">
                  口径：涨停家数来自东财涨停池「所属行业」（截断名），板块涨幅/涨跌家数/领涨股来自东财行业板块当日行情，按名称最长前缀匹配；两者分类不完全一致。列表按涨停家数取前几，不等于全市场只有这些行业有涨停。
                </p>
              </>
            )}
          </ReviewSection>

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="broken"
            title="③ 炸板"
            defaultOpen
            summary={listSummary(review, `${review.broken.length} 只 · 默认按炸板次数排序`)}
          >
            {review.broken.length === 0 ? (
              <p className="text-sm text-muted-foreground">当日无炸板记录（或取数缺失，见下方口径）。</p>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  炸板 = 封上又打开：首封越早、炸得越晚越强。「炸板时资金」= 首封后跌破涨停价那 5 分钟的成交额，
                  占全天比例越高说明炸板那一波换手越凶。窗口按当日分笔 / 历史 5 分钟线计算，没取到的显示「—」。
                  已剔除北交所（4/8/920）和科创板（688/689）。
                </p>
                <div className="mt-2 max-h-[480px] overflow-y-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="text-muted-foreground">
                      <tr>
                        <th className="py-1">代码</th>
                        <th>名称</th>
                        <SortHeader
                          label="首封"
                          sortKey="first_seal"
                          state={brokenSort}
                          onChange={setBrokenSort}
                          title="首次封板时间（东财炸板池）；升序=最早在前"
                        />
                        <SortHeader
                          label="炸板时间"
                          sortKey="break_time"
                          state={brokenSort}
                          onChange={setBrokenSort}
                          title="首封后第一次跌破涨停价的时间；升序=炸得早的在前"
                        />
                        <SortHeader
                          label="炸板时资金"
                          sortKey="moment_amount"
                          state={brokenSort}
                          onChange={setBrokenSort}
                          title="跌破涨停价后 5 分钟内的成交额：炸板那一波有多少钱在换手"
                        />
                        <SortHeader
                          label="占全天"
                          sortKey="moment_ratio"
                          state={brokenSort}
                          onChange={setBrokenSort}
                          title="炸板瞬间成交额 ÷ 当日成交额"
                        />
                        <SortHeader
                          label="炸板次数"
                          sortKey="break_count"
                          state={brokenSort}
                          onChange={setBrokenSort}
                        />
                        <SortHeader
                          label="现价 / 涨停价"
                          sortKey="price_gap"
                          state={brokenSort}
                          onChange={setBrokenSort}
                          title="按现价 ÷ 涨停价 排序：越接近 1 越贴回涨停（回封）"
                        />
                        <SortHeader
                          label="涨幅"
                          sortKey="change_pct"
                          state={brokenSort}
                          onChange={setBrokenSort}
                        />
                        <SortHeader
                          label="成交额"
                          sortKey="amount"
                          state={brokenSort}
                          onChange={setBrokenSort}
                        />
                        <SortHeader
                          label="流通市值"
                          sortKey="float_mv"
                          state={brokenSort}
                          onChange={setBrokenSort}
                          title="按当日价格算的流通市值（亿元）；小盘票炸板后回封成本低，大跌子里炸板多半是出货"
                        />
                        <SortHeader
                          label="换手"
                          sortKey="turnover"
                          state={brokenSort}
                          onChange={setBrokenSort}
                          title="当日成交量 ÷ 流通股数；炸板 + 高换手 = 当天筹码大量换手"
                        />
                        <th>行业</th>
                      </tr>
                    </thead>
                    <tbody>
                      {sortRows(review.broken, brokenSort, (row) => {
                        const window = row.break_window ?? {};
                        switch (brokenSort.key) {
                          case 'first_seal':
                            return row.first_seal ?? null;
                          case 'break_time':
                            return window.break_time ?? null;
                          case 'moment_amount':
                            return window.moment_amount ?? null;
                          case 'moment_ratio':
                            return window.moment_ratio ?? null;
                          case 'price_gap':
                            return row.price == null || row.limit_price == null
                              ? null
                              : row.price / row.limit_price;
                          case 'change_pct':
                            return row.change_pct ?? null;
                          case 'amount':
                            return row.amount ?? null;
                          case 'float_mv':
                            return row.float_mv ?? null;
                          case 'turnover':
                            return row.turnover ?? null;
                          default:
                            return row.break_count ?? null;
                        }
                      }).map((row) => {
                        const window = row.break_window ?? {};
                        return (
                          <tr key={row.code} className="border-t border-border/50">
                            <td className="py-1">
                              <Link className="text-primary hover:underline" to={`/workbench/stock/${row.code}?as_of=${review.as_of}&date=${contextDate}`}>
                                {row.code}
                              </Link>
                            </td>
                            <td>
                              {row.name}
                              {row.price != null && row.limit_price != null && row.price >= row.limit_price - 0.001 ? (
                                <Badge variant="success" className="ml-1">
                                  回封
                                </Badge>
                              ) : null}
                            </td>
                            <td className="text-muted-foreground">{row.first_seal ?? '—'}</td>
                            <td className={window.break_time ? 'text-amber-600' : 'text-muted-foreground'}>
                              {window.break_time ?? '—'}
                            </td>
                            <td>{window.moment_amount == null ? '—' : amountText(window.moment_amount)}</td>
                            <td className="text-muted-foreground">
                              {window.moment_ratio == null ? '—' : pct(window.moment_ratio, 1)}
                            </td>
                            <td className="text-amber-600">{row.break_count ?? 0}</td>
                            <td className="text-muted-foreground">
                              {row.price ?? '—'} / {row.limit_price ?? '—'}
                            </td>
                            <td className={(row.change_pct ?? 0) >= 0 ? 'text-rose-600' : 'text-emerald-600'}>
                              {row.change_pct == null ? '—' : `${row.change_pct.toFixed(2)}%`}
                            </td>
                            <td>{amountText(row.amount)}</td>
                            <td>{amountText(row.float_mv)}</td>
                            <td className="text-muted-foreground">{pctRaw(row.turnover, 1)}</td>
                            <td className="text-muted-foreground">{row.industry ?? '—'}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </ReviewSection>

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="limit-up"
            title="④ 涨停"
            defaultOpen
            summary={listSummary(review, `名单 ${review.limit_up.length} 只 · 默认按主动性排序`)}
          >
            {review.limit_up.length === 0 ? (
              <p className="text-sm text-muted-foreground">当日涨停池为空或取数失败。</p>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  看的是「资金今天有多主动」：首板、封板越早、成交额相对前 5 个交易日放得越大、
                  成交额占流通市值越高，排得越前。悬停分数可看分项理由与缺项。
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  名字后的「开板 N 次」是当日跌破涨停价后又封回的次数；连板后面跟的是东财涨停统计（如 6天4板 = 6 天里 4 个板）。
                  行业后面是该行业今天的涨停家数。
                </p>
                <p className="mt-1 text-xs text-muted-foreground">公司线索与热榜共用；窄屏可左右滑动表格。</p>
                <div className="mt-2 overflow-x-auto">
                  <table className="w-full min-w-[52rem] text-left text-xs [&_th]:whitespace-nowrap [&_th]:pr-3 [&_td]:pr-3 [&_td]:align-top">
                    <thead className="text-muted-foreground">
                      <tr>
                        <th className="py-1">代码</th>
                        <th>名称</th>
                        <SortHeader
                          label="主动性"
                          sortKey="initiative"
                          state={limitUpSort}
                          onChange={setLimitUpSort}
                          title="主动性 = 5 日量比 40% + 成交额占流通市值 30% + 封板时间 20% + 首板 10%"
                        />
                        <SortHeader
                          label="首板/连板"
                          sortKey="boards"
                          state={limitUpSort}
                          onChange={setLimitUpSort}
                          title="按连板数排：首板=1 板"
                        />
                        <SortHeader
                          label="封板时间"
                          sortKey="seal_time"
                          state={limitUpSort}
                          onChange={setLimitUpSort}
                          title="首次封板时间，越早越强（09:25 集合竞价最强）；升序=最早在前"
                        />
                        <SortHeader
                          label="5 日量比"
                          sortKey="amount_ratio"
                          state={limitUpSort}
                          onChange={setLimitUpSort}
                          title="当日成交额 ÷ 前 5 个交易日均额"
                        />
                        <SortHeader
                          label="占流通市值"
                          sortKey="amount_to_float"
                          state={limitUpSort}
                          onChange={setLimitUpSort}
                          title="成交额 ÷ 流通市值：小盘股 15% 以上说明资金真金白银在换手"
                        />
                        <SortHeader
                          label="成交额"
                          sortKey="amount"
                          state={limitUpSort}
                          onChange={setLimitUpSort}
                        />
                        <SortHeader
                          label="封单(亿)"
                          sortKey="seal_amount"
                          state={limitUpSort}
                          onChange={setLimitUpSort}
                          title="封单资金（亿元）"
                        />
                        <th>行业</th>
                      </tr>
                    </thead>
                    <tbody>
                      {sortRows(review.limit_up, limitUpSort, (row) => {
                        const init = row.initiative ?? {};
                        switch (limitUpSort.key) {
                          case 'boards':
                            return init.first_board ? 1 : init.boards ?? row.boards ?? 1;
                          case 'seal_time':
                            return init.seal_time ?? row.first_seal ?? null;
                          case 'amount_ratio':
                            return init.amount_ratio ?? null;
                          case 'amount_to_float':
                            return init.amount_to_float ?? null;
                          case 'amount':
                            return row.amount ?? null;
                          case 'seal_amount':
                            return row.seal_amount ?? null;
                          default:
                            return init.score ?? null;
                        }
                      })
                        .slice(0, limitUpExpanded ? undefined : 15)
                        .map((row) => {
                        const init = row.initiative ?? {};
                        return (
                          <Fragment key={row.code}>
                            <tr className="border-t border-border/50">
                              <td className="py-1">
                                <Link className="text-primary hover:underline" to={`/workbench/stock/${row.code}?as_of=${review.as_of}&date=${contextDate}`}>
                                  {row.code}
                                </Link>
                              </td>
                              <td>
                                <span className="inline-flex flex-wrap items-center gap-1">
                                  <span>{row.name}</span>
                                  {recentBreakMap.has(row.code) ? (
                                    <Badge
                                      variant="default"
                                      title={`${recentBreakMap.get(row.code)?.break_date} 炸板 ${recentBreakMap.get(row.code)?.break_count} 次，炸板日收盘→今天 ${recentBreakMap.get(row.code)?.ret_from_break_pct ?? '—'}%`}
                                    >
                                      {recentBreakMap.get(row.code)?.days_since_break ?? '—'} 日前炸板
                                    </Badge>
                                  ) : null}
                                  {(row.break_count ?? 0) > 0 ? (
                                    <Badge
                                      variant="warning"
                                      title="当日开板次数：盘中跌破涨停价后重新封回，次数多说明封板不稳"
                                    >
                                      开板 {Math.round(row.break_count ?? 0)} 次
                                    </Badge>
                                  ) : null}
                                </span>
                              </td>
                              <td title={(init.reasons ?? []).join('；')}>
                                {init.score == null ? (
                                  <span className="text-muted-foreground">数据不足</span>
                                ) : (
                                  <Badge variant={init.score >= 70 ? 'success' : init.score >= 55 ? 'warning' : 'default'}>
                                    {init.score.toFixed(0)}
                                  </Badge>
                                )}
                              </td>
                              <td className={init.first_board ? 'text-rose-600' : 'text-muted-foreground'}>
                                {init.first_board ? '首板' : `${init.boards ?? row.boards ?? 1} 连板`}
                                {limitStatText(row.limit_stat) ? (
                                  <span className="ml-1 text-[10px] text-muted-foreground">
                                    · {limitStatText(row.limit_stat)}
                                  </span>
                                ) : null}
                              </td>
                              <td className="text-muted-foreground">{init.seal_time ?? row.first_seal ?? '—'}</td>
                              <td className="text-muted-foreground">
                                {init.amount_ratio == null ? '—' : `${init.amount_ratio.toFixed(1)}x`}
                              </td>
                              <td className="text-muted-foreground">
                                {init.amount_to_float == null ? '—' : `${(init.amount_to_float * 100).toFixed(1)}%`}
                              </td>
                              <td>{amountText(row.amount)}</td>
                              <td>{row.seal_amount == null ? '—' : (row.seal_amount / 1e8).toFixed(2)}</td>
                              <td className="text-muted-foreground">
                                {row.industry ?? '—'}
                                {row.industry && (industryLimitUp.get(row.industry) ?? 0) > 0 ? (
                                  <span className="ml-1 text-[10px]">
                                    · {industryLimitUp.get(row.industry)} 家涨停
                                  </span>
                                ) : null}
                              </td>
                            </tr>
                            <tr>
                              <td colSpan={10} className="pb-3 pt-1">
                                <CompanyClues clues={row.company_clues} className="max-w-none max-sm:max-w-64" />
                              </td>
                            </tr>
                          </Fragment>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                {review.limit_up.length > 15 ? (
                  <button
                    type="button"
                    className="mt-2 text-xs text-primary hover:underline"
                    onClick={() => setLimitUpExpanded((value) => !value)}
                  >
                    {limitUpExpanded ? '收起' : `展开全部 ${review.limit_up.length} 只`}
                  </button>
                ) : null}
                {review.initiative_rule ? (
                  <p className="mt-2 text-xs text-muted-foreground">
                    主动性口径：{review.initiative_rule}
                    {review.float_mv_source ? `；${review.float_mv_source}` : ''}。它只描述当天盘面强度，不是买入信号。
                  </p>
                ) : null}
              </>
            )}
            {review.limitations.length > 0 ? (
              <ul className="mt-2 list-disc pl-5 text-xs text-muted-foreground">
                {review.limitations.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            ) : null}
          </ReviewSection>

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="hot-board"
            title="今日热榜"
            defaultOpen
            summary={listSummary(data.sections.hot_board,
              `人气榜 ${data.sections.hot_board?.rows?.length ?? 0} 只 · 飙升榜 ${data.sections.hot_board?.up_rows?.length ?? 0} 只${reasonSummary(data.sections.hot_board)}`)}
          >
            {(() => {
              const hot = data.sections.hot_board;
              if (!hot || hot.status === 'pending') {
                return <p className="text-sm text-muted-foreground">{hot?.reason ?? '还没有热榜快照'}</p>;
              }
              const concepts = hot.hot_concepts ?? [];
              const rankRows = hot.rows ?? [];
              const upRows = hot.up_rows ?? [];
              const visibleRankRows = hotPattern === 'all'
                ? rankRows
                : rankRows.filter((row) => row.pattern?.key === 'base_pullback');
              const visibleUpRows = hotPattern === 'all'
                ? upRows
                : upRows.filter((row) => row.pattern?.key === 'base_pullback');
              const patternCount = patternRowsCount(rankRows, upRows);
              // 名单联动：热榜只是「注意力」，真正要看的名单在 ⑥/⑧；这里标出来，
              // 免得在两处名单之间来回对照。名单与热榜不同日时必须写清日期，
              // 不能让人读成「今天热，而且今天也入池」（2026-12-07 用户口径）。
              const focusCodes = new Set(
                (data.sections.focus_pool?.rows ?? []).map((item) => item.code),
              );
              const strongCodes = new Set(
                (data.sections.strong_watch?.rows ?? []).map((item) => item.code),
              );
              const leaderCodes = new Set(
                (data.sections.strong_watch?.leader_rows ?? []).map((item) => item.code),
              );
              const hotDate = hot.as_of ?? '';
              const focusDate = data.sections.focus_pool?.as_of ?? '';
              const strongDate = data.sections.strong_watch?.as_of ?? '';
              const focusCross = Boolean(focusDate && hotDate && focusDate !== hotDate);
              const strongCross = Boolean(strongDate && hotDate && strongDate !== hotDate);
              const patternTitle = (row: (typeof rankRows)[number]): string => {
                const p = row.pattern;
                if (!p) return '';
                return `底部 ${p.base_low} → 高 ${p.swing_high}（+${p.base_gain_pct}%）→ 回踩 ${p.pullback_low}（${p.pullback_pct}%，${p.pullback_days} 个交易日）→ 今日 ${p.close}；概念 ${p.concept_count} 个`;
              };
              const conceptLabels = (row: (typeof rankRows)[number]): string[] => {
                const evidence = row.evidence?.concepts ?? [];
                const labels = evidence.length
                  ? evidence
                  : [...(row.concept_boards ?? []), ...(row.keywords ?? []).map((k) => k.concept)];
                return labels.map((name) => name.replace(/\(\d+\)$/, ''));
              };
              const factLine = (row: (typeof rankRows)[number]): string => {
                const ev = row.evidence;
                if (!ev) return '';
                const parts: string[] = [];
                if (ev.industry) parts.push(ev.industry);
                if (ev.ret5 != null) parts.push(`近5日 ${ev.ret5 > 0 ? '+' : ''}${ev.ret5.toFixed(1)}%`);
                if (ev.turnover != null) parts.push(`换手 ${ev.turnover.toFixed(2)}%`);
                if (ev.amount_yi != null) parts.push(`成交 ${ev.amount_yi} 亿`);
                return parts.join(' · ');
              };
              // 悬停证据挂在永远会渲染的「盘面」行上，AI 句缺失时明细也不丢
              const evidenceTitle = (row: (typeof rankRows)[number]): string =>
                [
                  row.evidence?.limit_up,
                  row.evidence?.broken,
                  row.evidence?.initiative != null ? `封板主动性 ${row.evidence.initiative}` : null,
                  row.evidence?.float_mv_yi != null ? `流通市值 ${row.evidence.float_mv_yi} 亿` : null,
                  row.evidence?.ret20 != null ? `近20日 ${row.evidence.ret20}%` : null,
                  row.evidence?.lhb_net_wan != null
                    ? `龙虎榜 ${row.evidence.lhb_net_wan > 0 ? '净买' : '净卖'} ${wanText(
                        Math.abs(row.evidence.lhb_net_wan),
                      )}`
                    : null,
                  ...(row.evidence?.news ?? []),
                ]
                  .filter(Boolean)
                  .join('\n');
              return (
                <>
                  <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                    <p className="text-xs text-muted-foreground">
                      热度快照 {hot.generated_at?.replace('T', ' ') ?? '—'}
                      {reasonSummary(hot)}
                      {hot.quote_date && hot.quote_date !== hot.as_of ? (
                        <span className="ml-2">行情口径 {hot.quote_date}</span>
                      ) : null}
                      <span className="ml-2">
                        人气榜/飙升榜是实时变化的：这个快照生成后不会自己更新，隔几小时看要点「刷新热榜」
                      </span>
                    </p>
                    <button
                      type="button"
                      className="shrink-0 rounded-md border border-input px-2 py-1 text-xs hover:bg-accent disabled:opacity-50"
                      disabled={hotRefreshing}
                      onClick={() => void refreshHotBoard()}
                    >
                      {hotRefreshing ? '刷新中…（抓取 + AI 归纳，约 40 秒）' : '刷新热榜'}
                    </button>
                  </div>
                  {hot.calendar_note ? (
                    <p className="mb-2 text-xs text-muted-foreground">{hot.calendar_note}</p>
                  ) : null}
                  {hot.grab_failed_note ? (
                    <p className="mb-2 text-xs text-amber-600">{hot.grab_failed_note}</p>
                  ) : null}
                  {(hot.warnings ?? []).length > 0 ? (
                    <p className="mb-2 text-xs text-muted-foreground">
                      {(hot.warnings ?? []).slice(0, 2).join('；')}
                    </p>
                  ) : null}
                  {hot.stale ? (
                    <p className="mb-2 text-xs text-muted-foreground">
                      当前显示 {hot.as_of} 的热度快照
                    </p>
                  ) : null}
                  {concepts.length > 0 ? (
                    <div className="mb-3 flex flex-wrap items-center gap-1">
                      <span className="text-xs text-muted-foreground">概念集中度：</span>
                      {concepts.slice(0, 6).map((item) => (
                        <Badge
                          key={item.concept}
                          variant={item.count >= 3 ? 'success' : 'default'}
                        >
                          {item.concept} ×{item.count}
                        </Badge>
                      ))}
                    </div>
                  ) : null}
                  {hot.ai_summary ? (
                    <div className="mb-3 whitespace-pre-wrap rounded-md border border-border bg-accent/40 p-2 text-xs leading-relaxed">
                      {hot.ai_summary}
                    </div>
                  ) : (
                    <p className="mb-3 text-xs text-muted-foreground">
                      这份快照还没有 AI 归纳（重跑 scripts/build_hot_board.py 会补上）
                    </p>
                  )}
                  <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
                    <span className="text-muted-foreground">形态筛选：</span>
                    <button
                      type="button"
                      className={`rounded-md px-2 py-1 ${
                        hotPattern === 'all'
                          ? 'bg-primary text-primary-foreground'
                          : 'border border-input hover:bg-accent'
                      }`}
                      onClick={() => setHotPattern('all')}
                    >
                      全部
                    </button>
                    <button
                      type="button"
                      className={`rounded-md px-2 py-1 ${
                        hotPattern === 'base_pullback'
                          ? 'bg-primary text-primary-foreground'
                          : 'border border-input hover:bg-accent'
                      }`}
                      onClick={() => setHotPattern('base_pullback')}
                      disabled={patternCount === 0}
                      title="底部涨起来 → 回调 3%~15%、2~8 个交易日 → 今天继续涨，且有东财概念标签"
                    >
                      底部回踩再涨 {patternCount}
                    </button>
                    {hotPattern !== 'all' ? (
                      <span className="text-muted-foreground">
                        只显示「底部涨起来 → 小幅回调 → 今天继续涨 + 概念支撑」的票
                      </span>
                    ) : null}
                  </div>
                  {hot.macro_note ? (
                    <div className="mb-3 rounded-md border border-border bg-elevated/60 p-2 text-xs leading-relaxed">
                      <p className="mb-1 font-medium">
                        为什么这条线在热（政策 / 外部催化）
                        {hot.macro_src === 'evidence' ? (
                          <span className="ml-2 text-[11px] font-normal text-muted-foreground">
                            AI 这次没生成，下面是抓到的标题事实
                          </span>
                        ) : null}
                      </p>
                      <div className="whitespace-pre-wrap">{hot.macro_note}</div>
                      {(hot.macro_evidence ?? []).length > 0 ? (
                        <details className="mt-1">
                          <summary className="cursor-pointer text-[11px] text-muted-foreground">
                            依据的新闻：{hot.macro_evidence_total ?? (hot.macro_evidence ?? []).length} 条（点开看）
                          </summary>
                          <ul className="mt-1 space-y-0.5 text-[11px] text-muted-foreground">
                            {(hot.macro_evidence ?? []).map((item) => (
                              <li key={`macro-${item.date}-${item.title}`} className="flex gap-1">
                                <span className="shrink-0 rounded bg-muted/60 px-1">{item.kind ?? '其它'}</span>
                                <span className="shrink-0">{item.date}</span>
                                <span>{item.title}</span>
                              </li>
                            ))}
                          </ul>
                        </details>
                      ) : null}
                    </div>
                  ) : (
                    <p className="mb-3 text-xs text-muted-foreground">
                      这次没生成「政策 / 外部催化」说明：近几天没有抓到相关政策或产业新闻（重跑刷新热榜会重新尝试）
                    </p>
                  )}
                  <div className="mt-3 space-y-3">
                    {[
                      {
                        title: '人气榜（存量注意力）',
                        hint: '东财 App 内「被看次数」排名，偏向已经热的票',
                        rows: visibleRankRows,
                        isUp: false,
                      },
                      {
                        title: '飙升榜（当天排名跃迁）',
                        hint: '较昨日排名提升，偏向当天突然被搜的小票',
                        rows: visibleUpRows,
                        isUp: true,
                      },
                    ].map((group) => (
                      <details
                        key={group.title}
                        className="rounded-md border border-border/60 p-2"
                        open={group.isUp ? hotUpOpen : true}
                        onToggle={group.isUp ? (event) => setHotUpOpen(event.currentTarget.open) : undefined}
                      >
                        <summary className="mb-1 flex cursor-pointer flex-wrap items-baseline justify-between gap-x-3 gap-y-1 [&::-webkit-details-marker]:hidden">
                          <p className="text-xs font-medium">
                            {group.title}{group.isUp ? '（点击展开）' : ''}
                          </p>
                          <span className="text-[11px] text-muted-foreground">
                            {group.rows.length} 只 · {group.hint}
                          </span>
                        </summary>
                        {group.rows.length === 0 ? (
                          <p className="text-xs text-amber-600">
                            {hotPattern !== 'all'
                              ? '该形态在这组没有命中'
                              : (hot.failures ?? []).length > 0
                                ? `这一组这次没抓到：${(hot.failures ?? []).slice(0, 2).join('；')}`
                                : '这一组今天为空'}
                          </p>
                        ) : group.isUp ? (
                          <div className="overflow-x-auto">
                            <table className="w-full min-w-[24rem] text-left text-xs [&_th]:pr-3 [&_td]:pr-3">
                              <thead className="text-muted-foreground">
                                <tr>
                                  <th className="py-0.5">#</th>
                                  <th>股票</th>
                                  <th>涨幅</th>
                                  <th title="较昨日排名提升位数">跃迁</th>
                                </tr>
                              </thead>
                              <tbody>
                                {group.rows.map((row, index) => (
                                  <tr key={`${group.title}-${row.code}`} className="border-t border-border/40">
                                    <td className="py-0.5 text-muted-foreground">{index + 1}</td>
                                    <td className="py-0.5 whitespace-nowrap">
                                      <Link
                                        className="font-medium text-primary hover:underline"
                                        to={`/workbench/stock/${row.code}?as_of=${data.as_of}&date=${contextDate}`}
                                      >
                                        {row.name}
                                      </Link>
                                      <span className="ml-1 text-[11px] text-muted-foreground">{row.code}</span>
                                      {row.pattern ? (
                                        <Badge variant="success" title={patternTitle(row)}>
                                          {row.pattern.label}
                                        </Badge>
                                      ) : null}
                                    </td>
                                    <td className={(row.change_pct ?? 0) >= 0 ? 'py-0.5 text-rose-600' : 'py-0.5 text-emerald-600'}>
                                      {row.change_pct == null ? '—' : `${row.change_pct.toFixed(2)}%`}
                                    </td>
                                    <td className="py-0.5 text-amber-600">
                                      {row.rank_jump == null ? '—' : `+${row.rank_jump}`}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        ) : (
                          <div>
                            <p className="mb-1 text-[11px] text-muted-foreground sm:hidden">左右滑动查看公司线索。</p>
                            <table className="w-full min-w-[40rem] text-left text-xs [&_th]:pr-3 [&_td]:pr-3">
                              <thead className="text-muted-foreground">
                                <tr>
                                  <th className="py-0.5">#</th>
                                  <th>股票</th>
                                  <th>涨幅</th>
                                  <th>明细（概念 / 盘面 / 公司线索 / 为什么热）</th>
                                </tr>
                              </thead>
                              <tbody>
                                {group.rows.map((row) => (
                                  <tr key={`${group.title}-${row.code}`} className="border-t border-border/50 align-top">
                                    <td className="py-1 text-muted-foreground">
                                      {row.rank ?? '—'}
                                    </td>
                                    <td className="py-1 whitespace-nowrap">
                                      <div className="flex flex-wrap items-baseline gap-x-1">
                                        <Link
                                          className="font-medium text-primary hover:underline"
                                          to={`/workbench/stock/${row.code}?as_of=${data.as_of}&date=${contextDate}`}
                                        >
                                          {row.name}
                                        </Link>
                                        <span className="text-[11px] text-muted-foreground">{row.code}</span>
                                      </div>
                                      <div className="mt-0.5 flex flex-wrap gap-1">
                                        {row.evidence?.limit_up ? (
                                          <Badge
                                            variant="info"
                                            title={[row.evidence.limit_up, limitStatText(row.evidence.limit_stat)]
                                              .filter(Boolean)
                                              .join(' · ')}
                                          >
                                            {row.evidence.boards && row.evidence.boards > 1
                                              ? `${row.evidence.boards} 连板`
                                              : '涨停'}
                                          </Badge>
                                        ) : null}
                                        {row.evidence?.broken ? (
                                          <Badge variant="warning" title={row.evidence.broken}>
                                            炸板
                                          </Badge>
                                        ) : null}
                                        {(() => {
                                          const tag = lhbTag(row.evidence?.lhb_net_wan);
                                          if (!tag) return null;
                                          const net = Math.abs(row.evidence?.lhb_net_wan ?? 0);
                                          return (
                                            <Badge
                                              variant={tag.tone === 'buy' ? 'info' : 'default'}
                                              title={`龙虎榜 ${tag.tone === 'buy' ? '净买' : '净卖'} ${wanText(net)}${
                                                row.evidence?.lhb_reason ? `（上榜原因：${row.evidence.lhb_reason}）` : ''
                                              }；盘后披露，只作辅助证据`}
                                            >
                                              {tag.label}
                                            </Badge>
                                          );
                                        })()}
                                        {row.both ? <Badge variant="warning">两榜都在</Badge> : null}
                                        {row.pattern ? (
                                          <Badge variant="success" title={patternTitle(row)}>
                                            {row.pattern.label}
                                          </Badge>
                                        ) : null}
                                        {focusCodes.has(row.code) ? (
                                          <Badge
                                            variant={focusCross ? 'default' : 'info'}
                                            title={
                                              focusCross
                                                ? `聚焦池是 ${focusDate} 的快照，不是热榜日 ${hotDate}`
                                                : '当日聚焦池'
                                            }
                                          >
                                            {focusCross ? `${focusDate.slice(5)} 曾入池` : '⑥ 当日聚焦'}
                                          </Badge>
                                        ) : null}
                                        {strongCodes.has(row.code) ? (
                                          <Badge
                                            variant={strongCross ? 'default' : 'success'}
                                            title={
                                              strongCross
                                                ? `强势票是 ${strongDate} 的快照，不是热榜日 ${hotDate}`
                                                : '当日强势票'
                                            }
                                          >
                                            {strongCross ? `${strongDate.slice(5)} 曾强势` : '⑧ 当日强势'}
                                          </Badge>
                                        ) : null}
                                        {leaderCodes.has(row.code) ? (
                                          <Badge
                                            variant="default"
                                            title={
                                              strongCross
                                                ? `领涨参照是 ${strongDate} 的快照，不是热榜日 ${hotDate}`
                                                : '当日领涨参照'
                                            }
                                          >
                                            {strongCross ? `${strongDate.slice(5)} 曾领涨` : '⑧ 领涨'}
                                          </Badge>
                                        ) : null}
                                      </div>
                                    </td>
                                    <td className={(row.change_pct ?? 0) >= 0 ? 'py-1 text-rose-600' : 'py-1 text-emerald-600'}>
                                      {row.change_pct == null ? '—' : `${row.change_pct.toFixed(2)}%`}
                                    </td>
                                    <td className="py-1">
                                      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-[11px] leading-snug text-muted-foreground">
                                        {conceptLabels(row).length > 0 ? (
                                          <span title={conceptLabels(row).join(' · ')}>
                                            <span className="text-muted-foreground/70">概念</span>{' '}
                                            {conceptLabels(row).slice(0, 6).join(' / ')}
                                          </span>
                                        ) : null}
                                        {factLine(row) ? (
                                          <span title={evidenceTitle(row) || undefined}>
                                            <span className="text-muted-foreground/70">盘面</span> {factLine(row)}
                                          </span>
                                        ) : null}
                                        <CompanyClueFacts clues={row.company_clues} business={row.business} />
                                        {row.why ? (
                                          <span>
                                            <span className="text-muted-foreground/70">为什么热</span> {row.why}
                                            {row.why_src !== 'ai' ? (
                                              <span className="ml-1 text-[10px] text-muted-foreground/70">（证据）</span>
                                            ) : null}
                                          </span>
                                        ) : null}
                                      </div>
                                      <CompanyClueMore
                                        className="mt-0.5 text-[11px] leading-snug text-muted-foreground"
                                        clues={row.company_clues}
                                        business={row.business}
                                      />
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </details>
                    ))}
                  </div>
                  <p className="mt-2 text-xs text-muted-foreground">
                    热度关键词是东财给个股绑定的概念标签（热度值在悬停里），客观但不等于是涨因。名字后面的「涨停 / 炸板 /
                    资金买 / 资金卖」是可核对的事实标签：涨停带连板数与涨停统计，炸板是当天开过板，
                    资金买/卖只在龙虎榜净额过亿时出现、只回答方向。再往后的「⑥ 聚焦 / ⑧ 强势 / ⑧ 领涨」表示这只票
                    出现在对应名单里；名单和热榜不是同一天时，徽标会改成「MM-DD 曾入池 / 曾强势 / 曾领涨」，
                    不要读成当日共振。名字下面的「盘面」给出行业、近 5 日涨幅、换手与成交额；「为什么热」是 AI
                    用这些事实压缩的一句，悬停看完整证据。东财涨停池不返回「涨停原因」，所以这里不给涨因结论。
                    顽主杯（淘股吧实盘赛）持仓明细需登录，本仓库不抓。
                  </p>
                </>
              );
            })()}
          </ReviewSection>

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="broken-followup"
            title="⑤ 炸板后跟踪"
            summary={brief?.summary?.watching != null ? `观察中 ${brief.summary.watching} 只` : '查看跟踪进度'}
          >
            <p className="text-xs text-muted-foreground">
              这块每次要逐只拉资金流、炸板时段与分笔，放在首页会把整页拖慢，所以单独一页。
              现在支持多日逐日走势：炸板后第 1~N 个交易日每天涨跌多少，
              并且观察窗口（{brief?.window_days ?? 5} 个交易日）内没有一次像样反弹（单日 ≥5% 或累计 ≥3%）就标记「不再观察」。
            </p>
            {brief && Object.keys(brief.summary ?? {}).length > 0 ? (
              <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-sm">
                <span>
                  炸板事件 <b>{brief.summary.events ?? 0}</b> 个
                </span>
                <span className="text-muted-foreground">观察中 {brief.summary.watching ?? 0}</span>
                <span className="text-rose-600">已触发 {brief.summary.triggered ?? 0}</span>
                <span className="text-muted-foreground">已到期 {brief.summary.expired ?? 0}</span>
              </div>
            ) : (
              <p className="mt-2 text-xs text-amber-600">
                {brief?.reason ?? '炸板后跟踪还没生成，进独立页面会现算（较慢）'}
              </p>
            )}
            {recentBreaks?.status === 'ok' && (recentBreaks.matched ?? 0) > 0 ? (
              <div className="mt-2 rounded-md border border-border bg-accent/30 p-2 text-xs">
                <p>
                  <b>炸板过又涨停</b>：今天涨停 {recentBreaks.limit_up_total ?? 0} 只里，
                  <b className="text-rose-600"> {recentBreaks.matched} 只</b>近 {recentBreaks.window_days} 个交易日炸过板
                  （{recentBreaks.ratio_pct ?? '—'}%）。
                </p>
                <p className="mt-1 text-muted-foreground">
                  {[
                    ...(recentBreaks.rows ?? []).slice(0, 4).map(
                      (item) =>
                        `${item.name}（${item.break_date.slice(5)} 炸板，距今天 ${item.days_since_break ?? '—'} 个交易日，${
                          item.ret_from_break_pct == null ? '—' : `炸板日收盘→今天 ${item.ret_from_break_pct}%`
                        }）`,
                    ),
                  ].join('；')}
                </p>
                <p className="mt-1 text-[11px] text-muted-foreground">
                  {recentBreaks.limitation ?? ''}
                </p>
              </div>
            ) : null}
            <Link
              className="mt-3 inline-flex items-center gap-1 rounded-md border border-input px-3 py-1 text-sm text-primary hover:bg-accent"
              to={`/workbench/broken-followup?date=${data.review_as_of ?? data.as_of}`}
            >
              打开炸板后跟踪 <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </ReviewSection>

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="strategy-picks"
            title="策略精选"
            summary={listSummary(data.sections.strategy_picks,
              `命中 ${data.sections.strategy_picks?.total ?? 0} 只 · 展示 ${data.sections.strategy_picks?.rows?.length ?? 0} 只`)}
          >
            {(() => {
              const picks = data.sections.strategy_picks;
              if (!picks || picks.status !== 'ok') {
                return (
                  <p className="text-sm text-muted-foreground">
                    {picks?.reason ?? '策略矩阵产物还没生成'}
                  </p>
                );
              }
              const rows = picks.rows ?? [];
              const strategyLine = (picks.by_strategy ?? [])
                .map((item) => (item.count > 0 ? `${item.label} ${item.count}` : `${item.label} 0（空窗期）`))
                .join(' · ');
              const laneLine = Object.entries(picks.lane_summary ?? {})
                .map(([label, count]) => `${label} ${count}`)
                .join(' · ');
              const bandLine = Object.entries(picks.quality_summary?.bands ?? {})
                .map(([label, count]) => `${label} ${count}`)
                .join(' · ');
              const flagLine = (picks.quality_summary?.top_flags ?? [])
                .map((item) => `${item.flag} ${item.count}`)
                .join(' / ');
              return (
                <>
                  <p className="text-xs text-muted-foreground">
                    {strategyLine || '策略命中为空'}
                    {laneLine ? ` · 分组：${laneLine}` : ''}
                    {picks.market_regime ? ` · 市场状态 ${picks.market_regime}` : ''}
                    {picks.as_of && picks.stale ? ` · 产物为 ${picks.as_of}` : ''}
                  </p>
                  {bandLine ? (
                    <p className="mt-1 text-xs text-muted-foreground">
                      质检：{bandLine}
                      {flagLine ? ` · 高频风险：${flagLine}` : ''}
                    </p>
                  ) : null}
                  {rows.length === 0 ? (
                    <p className="mt-2 text-sm text-muted-foreground">
                      今天矩阵没有产出候选（业绩空窗期 + 图形没命中）。
                    </p>
                  ) : (
                    <table className="mt-2 w-full text-left text-xs">
                      <thead>
                        <tr className="text-muted-foreground">
                          <th className="py-1">代码</th>
                          <th>命中策略</th>
                          <th>位置</th>
                          <th>质检</th>
                          <th className="text-right">趋势分</th>
                          <th>风险</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((row) => (
                          <tr key={`pick-${row.code}`} className="border-t border-border/50">
                            <td className="py-1">
                              <Link
                                className="text-primary hover:underline"
                                to={`/workbench/stock/${row.code}?as_of=${data.as_of}&date=${contextDate}`}
                              >
                                {row.code}
                              </Link>
                              {row.name ? <span className="ml-1">{row.name}</span> : null}
                            </td>
                            <td>{(row.strategies ?? []).join(' / ') || '—'}</td>
                            <td className="text-muted-foreground">{row.lane ?? '—'}</td>
                            <td className="text-muted-foreground">{row.quality_label ?? '—'}</td>
                            <td className="text-right font-medium">
                              {row.priority_score == null ? '—' : row.priority_score.toFixed(0)}
                            </td>
                            <td className="text-muted-foreground" title={row.summary ?? ''}>
                              {(row.risks ?? []).join(' / ') || '—'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                  <p className="mt-2 text-xs text-muted-foreground">{picks.note ?? ''}</p>
                  <Link
                    className="mt-2 inline-flex items-center gap-1 rounded-md border border-input px-3 py-1 text-sm text-primary hover:bg-accent"
                    to="/personal-strategies"
                  >
                    打开策略矩阵看完整卡片（业绩分 / 图形证据 / 分组）
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Link>
                </>
              );
            })()}
          </ReviewSection>

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="stock-news"
            title="个股快讯"
            summary={data.sections.stock_news?.status === 'no_watchlist' ? '暂无关注对象'
              : data.sections.stock_news?.status === 'empty'
                ? `已抓取 ${data.sections.stock_news?.market_total ?? 0} 条 · 暂无相关`
                : listSummary(
                  data.sections.stock_news,
                  `相关 ${data.sections.stock_news?.matched ?? 0} 条 · 精选 ${data.sections.stock_news?.items?.length ?? 0} 条`,
                )}
          >
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <Tooltip className="ml-auto" content="快照是夜间抓的，收盘后新闻还在更新：这里只重抓快讯，不做 AI 评估">
                <button
                  type="button"
                  className="inline-flex shrink-0 items-center gap-1 rounded-md border border-input px-2 py-0.5 text-xs hover:bg-accent disabled:opacity-50"
                  disabled={newsRefreshing || data.sections.stock_news?.status === 'no_watchlist'}
                  onClick={() => void refreshStockNews()}
                >
                  <RefreshCw className={`h-3 w-3 ${newsRefreshing ? 'animate-spin' : ''}`} />
                  {newsRefreshing ? '抓取中…' : '刷新快讯'}
                </button>
              </Tooltip>
            </div>
            {newsError ? <p role="alert" className="mb-2 text-sm text-[hsl(var(--color-danger-alert-text))]">{newsError}</p> : null}
            {(() => {
              const stockNews = data.sections.stock_news;
              if (!stockNews || (stockNews.status !== 'ok' && stockNews.status !== 'empty')) {
                return (
                  <p className="text-sm text-muted-foreground">
                    {stockNews?.reason ?? '当日快讯未抓取'}
                    {stockNews?.status === 'no_watchlist' ? '；当前没有关注对象，重复抓取不会生成关注对象。' : ''}
                  </p>
                );
              }
              const items = stockNews.items ?? [];
              if (items.length === 0) {
                return (
                  <p className="text-sm text-muted-foreground">
                    今天市场快讯（{stockNews.market_total ?? 0} 条）里没有提到我在看的票——没有消息也是一种信息，不用硬找。
                  </p>
                );
              }
              const polarityOrder = ['利好', '利空', '多空混杂', '中性'];
              const counts = new Map<string, number>();
              items.forEach((item) => {
                const key = item.polarity ?? '中性';
                counts.set(key, (counts.get(key) ?? 0) + 1);
              });
              const chips = ['全部', ...polarityOrder.filter((key) => counts.has(key))];
              const filtered =
                newsPolarity === '全部'
                  ? items
                  : items.filter((item) => (item.polarity ?? '中性') === newsPolarity);
              const visible = newsExpanded ? filtered : filtered.slice(0, 10);
              const latestAt = items.reduce<string>((acc, item) => {
                const stamp = item.published_at ?? '';
                return stamp > acc ? stamp : acc;
              }, '');
              return (
                <>
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-xs text-muted-foreground">
                      市场快讯 {stockNews.market_total ?? 0} 条 → 命中我的票 {stockNews.matched ?? 0} 条，
                      其中个股事件 {stockNews.event_matched ?? 0}、热度票 {stockNews.hot_matched ?? 0}
                      {(stockNews.hidden_count ?? 0) > 0
                        ? `，另外 ${stockNews.hidden_count} 条行业/盘面边角新闻已隐藏`
                        : ''}
                      {latestAt ? ` · 最新 ${latestAt.slice(5, 16)}` : ''}。
                    </p>

                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-1">
                    {chips.map((chip) => {
                      const active = newsPolarity === chip;
                      return (
                        <button
                          key={chip}
                          type="button"
                          className={`rounded-full border px-2 py-0.5 text-xs ${
                            active
                              ? 'border-primary/60 bg-primary/10 text-primary'
                              : 'border-border text-muted-foreground hover:bg-accent'
                          }`}
                          onClick={() => {
                            setNewsPolarity(chip);
                            setNewsExpanded(false);
                          }}
                        >
                          {chip}
                          {chip === '全部' ? ` ${items.length}` : ` ${counts.get(chip) ?? 0}`}
                        </button>
                      );
                    })}
                  </div>
                  {filtered.length === 0 ? (
                    <p className="mt-2 text-sm text-muted-foreground">
                      今天没有「{newsPolarity}」的个股快讯。
                    </p>
                  ) : (
                    <ul className="mt-2 space-y-2 text-sm">
                    {visible.map((item) => (
                      <li
                        key={`${item.published_at}-${item.title}`}
                        className="flex flex-wrap items-start gap-2"
                      >
                        <span className="shrink-0 text-xs text-muted-foreground">
                          {item.published_at ? item.published_at.slice(11, 16) : '—'}
                        </span>
                        {item.tier ? (
                          <span
                            className={`shrink-0 rounded px-1 text-[10px] ${
                              item.tier === '个股事件'
                                ? 'bg-primary/10 text-primary'
                                : 'bg-muted text-muted-foreground'
                            }`}
                            title={item.tier_reason ? `命中：${item.tier_reason}` : undefined}
                          >
                            {item.tier === '个股事件' ? '事件' : '热度'}
                          </span>
                        ) : null}
                        <Badge
                          variant={
                            item.polarity === '利好'
                              ? 'success'
                              : item.polarity === '利空'
                                ? 'danger'
                                : 'warning'
                          }
                        >
                          {item.polarity ?? '中性'}
                        </Badge>
                        {(item.codes ?? []).map((code, index) => (
                          <Link
                            key={`${code}-${index}`}
                            className="shrink-0 text-primary hover:underline"
                            to={`/workbench/stock/${code}?as_of=${data.as_of}&date=${contextDate}`}
                          >
                            {code} {item.names?.[index] ?? ''}
                          </Link>
                        ))}
                        {item.url ? (
                          <a
                            className="text-primary hover:underline"
                            href={item.url}
                            target="_blank"
                            rel="noreferrer"
                          >
                            {item.title}
                          </a>
                        ) : (
                          <span>{item.title}</span>
                        )}
                      </li>
                    ))}
                    </ul>
                  )}
                  {filtered.length > 10 ? (
                    <button
                      type="button"
                      className="mt-2 text-xs text-primary hover:underline"
                      onClick={() => setNewsExpanded((value) => !value)}
                    >
                      {newsExpanded ? '收起' : `展开全部 ${filtered.length} 条`}
                    </button>
                  ) : null}
                  {(stockNews.hidden ?? []).length > 0 ? (
                    <details className="mt-2 border-t border-border/50 pt-2">
                      <summary className="cursor-pointer text-xs text-muted-foreground">
                        已隐藏 {stockNews.hidden_count ?? 0} 条行业/盘面边角新闻（只看个股事件与热度票）
                      </summary>
                      <ul className="mt-1 space-y-1 text-xs text-muted-foreground">
                        {(stockNews.hidden ?? []).map((item) => (
                          <li key={`hidden-${item.published_at}-${item.title}`} className="flex flex-wrap items-baseline gap-2">
                            <span className="shrink-0">{item.published_at ? item.published_at.slice(11, 16) : '—'}</span>
                            <span className="shrink-0 rounded bg-muted px-1 text-[10px]">{item.tier_reason || item.tier}</span>
                            <span className="shrink-0">{item.names?.join('、')}</span>
                            <span>{item.title}</span>
                          </li>
                        ))}
                      </ul>
                    </details>
                  ) : null}
                </>
              );
            })()}
          </ReviewSection>

          {/* 龙虎榜不再单独出卡片（2026-11-27 用户口径：只作证据，不当清单）：
              资金证据用于 ⑥ 聚焦池的净买分、⑩ 触发扫描的「×资金」交叉与个股页。 */}

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="review-ledger"
            title="复盘账本"
            summary={listSummary(data.sections.review_ledger, '前向验证与回溯统计')}
          >
            {data.sections.review_ledger?.status !== 'ok' ? (
              <p className="text-sm text-muted-foreground">
                {data.sections.review_ledger?.reason ?? '还没有账本，运行 scripts/build_review_ledger.py'}
              </p>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  截至 {data.sections.review_ledger.as_of ?? '—'} · 近{' '}
                  {data.sections.review_ledger.window ?? '—'} 个交易日 · 实盘前向{' '}
                  {(data.sections.review_ledger.forward ?? []).reduce((sum, row) => sum + row.n, 0)} 只 ·
                  筛选类{' '}
                  {(data.sections.review_ledger.other ?? []).reduce((sum, row) => sum + row.n, 0)} 只 ·
                  补录回溯 {data.sections.review_ledger.coverage?.replay_samples ?? 0} 只 · 退潮日{' '}
                  {data.sections.review_ledger.coverage?.cold_days ?? 0} 天
                </p>
                {data.sections.review_ledger.stale ? (
                  <p className="mt-1 text-xs text-amber-600">
                    当前复盘日没有账本，显示的是 {data.sections.review_ledger.as_of} 生成的最新一份
                    （只取不晚于复盘日的快照，不会读到之后的结果）。
                  </p>
                ) : null}
                <LedgerSpread
                  rows={data.sections.review_ledger.replay ?? []}
                  forward={data.sections.review_ledger.forward ?? []}
                />
                {[
                  {
                    group: 'forward',
                    title: '真实前向',
                    hint: '规则上线后每天实际给出的名单，只能等结果',
                    rows: data.sections.review_ledger.forward ?? [],
                  },
                  {
                    group: 'replay',
                    title: '补录回溯',
                    hint: '用今天的规则回溯历史名单，看分档有没有区分度，不是实盘成绩',
                    rows: data.sections.review_ledger.replay ?? [],
                  },
                ].map((section) => (
                  <div key={section.group} className="mt-3">
                    <p className="text-xs font-medium">
                      {section.title}
                      <span className="ml-1 font-normal text-muted-foreground">· {section.hint}</span>
                    </p>
                    {section.rows.length === 0 ? (
                      <p className="mt-1 text-xs text-muted-foreground">
                        {section.group === 'forward'
                          ? '短线口径还没有真实前向样本（龙虎榜分档规则上线后要等结果）；下面是补录回溯。'
                          : '还没有补录样本。'}
                      </p>
                    ) : (
                      <div className="mt-1 space-y-1">
                        {section.rows.map((row) => {
                          const key = `${section.group}-${row.label}-${row.bucket ?? ''}`;
                          const open = ledgerOpen === key;
                          const details = row.details ?? [];
                          const showAll = ledgerAllOpen[key] ?? false;
                          const visible = showAll ? details : details.slice(0, 40);
                          return (
                            <div key={key} className="border-t border-border/50 pt-1">
                              <button
                                type="button"
                                className="flex w-full flex-wrap items-baseline justify-between gap-2 text-left"
                                onClick={() => setLedgerOpen(open ? null : key)}
                              >
                                <span className="text-sm">
                                  {row.label}
                                  {row.bucket && /[\u4e00-\u9fa5]/.test(row.bucket) ? (
                                    <span className="ml-1 text-xs text-muted-foreground">{row.bucket}</span>
                                  ) : null}
                                </span>
                                <span className="text-xs text-muted-foreground">
                                  样本 {row.n} · 已到期 {row.matured} · T+3{' '}
                                  <b className={changeTone(row.ret3)}>
                                    {pct(row.ret3, 2)}
                                  </b>{' '}
                                  · 胜率{' '}
                                  {row.ret3_win === null || row.ret3_win === undefined
                                    ? '—'
                                    : `${(row.ret3_win * 100).toFixed(0)}%`}
                                  {' · '}
                                  {open ? '收起' : `看明细 ${details.length} 只`}
                                </span>
                              </button>
                              {open ? (
                                details.length === 0 ? (
                                  <p className="mt-1 text-xs text-muted-foreground">这一档没有可展示的明细</p>
                                ) : (
                                  <>
                                    <div className="mt-1 max-h-[420px] overflow-x-auto overflow-y-auto">
                                      <table className="w-full min-w-[420px] text-left text-xs">
                                        <thead>
                                          <tr className="text-muted-foreground">
                                            <th className="py-0.5">代码</th>
                                            <th>入选日</th>
                                            <th className="text-right">T+1</th>
                                            <th className="text-right">T+3</th>
                                            <th className="text-right">T+5</th>
                                          </tr>
                                        </thead>
                                        <tbody>
                                          {visible.map((detail) => (
                                            <tr key={`${key}-${detail.code}-${detail.signal_date}`}>
                                              <td className="py-0.5">
                                                <Link
                                                  className="text-primary hover:underline"
                                                  to={`/workbench/stock/${detail.code}?as_of=${data.as_of}&date=${contextDate}`}
                                                >
                                                  {detail.code}
                                                </Link>
                                                {detail.name ? <span className="ml-1">{detail.name}</span> : null}
                                              </td>
                                              <td className="text-muted-foreground">{detail.signal_date ?? '—'}</td>
                                              <td className="text-right">{pct(detail.ret1, 2)}</td>
                                              <td className="text-right">
                                                {detail.ret3 === null || detail.ret3 === undefined
                                                  ? '未到期'
                                                  : pct(detail.ret3, 2)}
                                              </td>
                                              <td className="text-right">
                                                {detail.ret5 === null || detail.ret5 === undefined
                                                  ? '未到期'
                                                  : pct(detail.ret5, 2)}
                                              </td>
                                            </tr>
                                          ))}
                                        </tbody>
                                      </table>
                                    </div>
                                    {details.length > 40 ? (
                                      <button
                                        type="button"
                                        className="mt-1 text-xs text-primary hover:underline"
                                        onClick={() =>
                                          setLedgerAllOpen((prev) => ({ ...prev, [key]: !showAll }))
                                        }
                                      >
                                        {showAll
                                          ? '收起（只看前 40 只）'
                                          : `显示全部 ${row.details_total ?? details.length} 只`}
                                      </button>
                                    ) : null}
                                  </>
                                )
                              ) : null}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                ))}
                {(data.sections.review_ledger.other ?? []).length > 0 ? (
                  <details className="mt-3 border-t border-border/50 pt-2">
                    <summary className="cursor-pointer text-xs text-muted-foreground">
                      其它策略（价值 / 质量口径，不是短线）：
                      {(data.sections.review_ledger.other ?? []).length} 档 · 点开看说明与样例
                    </summary>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {data.sections.review_ledger.other_note ??
                        '筛选类策略只看估值与质量，不代表短线口径。'}
                    </p>
                    <ul className="mt-1 space-y-1 text-xs">
                      {(data.sections.review_ledger.other ?? []).map((row) => (
                        <li
                          key={`other-${row.label}-${row.bucket ?? ''}`}
                          className="flex flex-wrap items-baseline gap-2"
                        >
                          <span>{row.label}</span>
                          <span className="text-muted-foreground">
                            样本 {row.n} · T+3 {pct(row.ret3, 2)}
                          </span>
                          <span className="text-muted-foreground">
                            例：
                            {(row.details ?? [])
                              .slice(0, 6)
                              .map((detail) => detail.name || detail.code)
                              .join('、') || '—'}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </details>
                ) : null}
                <p className="mt-2 text-xs text-muted-foreground">
                  口径：T+1 开盘进场；T+3 未到期不计入均值。点分档可展开具体是哪几只、哪天入选、后来多少；
                  明细一次最多先列 40 只，可点「显示全部」。样本 &lt; 20 的档位先不下结论。
                </p>
              </>
            )}
          </ReviewSection>

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="focus-pool"
            title="⑥ 聚焦池"
            summary={listSummary(data.sections.focus_pool, `${data.sections.focus_pool?.rows?.length ?? 0} 只 · 热度 / 资金 / 结构`)}
          >
            {(() => {
              const focus = data.sections.focus_pool;
              if (!focus || focus.status === 'pending') {
                return <p className="text-sm text-muted-foreground">{focus?.reason ?? '还没有聚焦池快照'}</p>;
              }
              const rows = focus.rows ?? [];
              const evidenceLine = (row: WorkbenchFocusRow) => (
                <span className="flex flex-wrap gap-x-2 text-[11px]">
                  {focusEvidenceDims(row).map((dim) => (
                    <span
                      key={`${row.code}-${dim.label}`}
                      className={dim.ok ? 'text-muted-foreground' : 'text-amber-600'}
                      title={
                        dim.label === '结构' && row.structure_missing_ma20
                          ? '超额为正但 MA20 数据缺失：结构未确认，也不计结构分'
                          : dim.ok
                            ? `${dim.label}有证据`
                            : `${dim.label}暂无证据`
                      }
                    >
                      {dim.label}
                      {dim.value}
                    </span>
                  ))}
                </span>
              );
              return (
                <>
                  <p className="text-xs text-muted-foreground">
                    任一来源命中即可入围，按 注意力（人气榜/飙升榜）＋ 资金（龙虎榜净买、涨停主动性）＋
                    结构（跑赢全市场、站稳 MA20）加权排序——不是三线同时满足。只回答「今天先看哪几只」，不是买卖建议。
                  </p>
                  {focus.stale ? (
                    <p className="mt-1 text-xs text-amber-600">当前显示 {focus.as_of} 的快照（不是所选交易日）</p>
                  ) : null}
                  {(focus.main_concepts ?? []).length > 0 ? (
                    <div className="mt-2 flex flex-wrap items-center gap-1">
                      <span className="text-xs text-muted-foreground">今日主线：</span>
                      {(focus.main_concepts ?? []).map((concept) => (
                        <Badge key={concept} variant="success">
                          {concept}
                        </Badge>
                      ))}
                    </div>
                  ) : null}
                  {rows.length === 0 ? (
                    <p className="mt-2 text-sm text-muted-foreground">今天没有命中任一维度的票。</p>
                  ) : (
                    <>
                      {/* 手机端：股名 + 关键事实 + 证据缺口，不要求横滑 */}
                      <div className="mt-2 space-y-2 md:hidden">
                        {rows.map((row) => (
                          <div key={`m-${row.code}`} className="rounded border border-border/60 p-2 text-xs">
                            <div className="flex flex-wrap items-baseline gap-2">
                              <Link
                                className="font-medium text-primary hover:underline"
                                to={`/workbench/stock/${row.code}?as_of=${data.as_of}&date=${contextDate}`}
                              >
                                {row.name || row.code}
                              </Link>
                              <span className="text-muted-foreground">
                                {row.code} · {row.score.toFixed(0)} 分
                              </span>
                              <span className={`font-medium ${changeTone(row.change_pct)}`}>
                                {row.change_pct == null ? '—' : `${row.change_pct.toFixed(2)}%`}
                              </span>
                              {(row.tags ?? []).map((tag) => (
                                <Badge key={`m-${row.code}-${tag}`}>{tag}</Badge>
                              ))}
                            </div>
                            <p className="mt-0.5 text-muted-foreground">
                              {row.reasons.map(focusReasonText).join(' · ')}
                            </p>
                            {evidenceLine(row)}
                          </div>
                        ))}
                      </div>
                      <div className="mt-2 hidden overflow-x-auto md:block">
                        <table className="w-full text-left text-xs">
                          <thead className="text-muted-foreground">
                            <tr>
                              <th className="py-1" title="注意力 26 + 飙升 24 + 主线概念 18 + 龙虎榜 16 + 涨停 14 + 结构 12，归一化到 100">
                                分数
                              </th>
                              <th>代码</th>
                              <th>名称</th>
                              <th>涨幅</th>
                              <th>为什么进池</th>
                            </tr>
                          </thead>
                          <tbody>
                            {rows.map((row) => (
                              <tr key={row.code} className="border-t border-border/50">
                                <td className="py-1 font-medium">{row.score.toFixed(0)}</td>
                                <td>
                                  <Link
                                    className="text-primary hover:underline"
                                    to={`/workbench/stock/${row.code}?as_of=${data.as_of}&date=${contextDate}`}
                                  >
                                    {row.code}
                                  </Link>
                                </td>
                                <td>{row.name}</td>
                                <td className={changeTone(row.change_pct)}>
                                  {row.change_pct == null ? '—' : `${row.change_pct.toFixed(2)}%`}
                                </td>
                                <td className="text-muted-foreground">
                                  {row.reasons.map(focusReasonText).join(' · ')}
                                  {(row.tags ?? []).length > 0 ? (
                                    <span className="ml-1">
                                      {(row.tags ?? []).map((tag) => (
                                        <Badge key={`${row.code}-${tag}`} className="ml-1">
                                          {tag}
                                        </Badge>
                                      ))}
                                    </span>
                                  ) : null}
                                  <div className="mt-0.5">{evidenceLine(row)}</div>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </>
                  )}
                  <p className="mt-2 text-xs text-muted-foreground">
                    {focus.truncated ?? 0} 只未入选（分数更低）。
                    短板：热榜是注意力不是资金；龙虎榜盘后披露只能用于次日；结构分只作兜底，
                    且必须「跑赢 + 站上 MA20」同时成立才计分（MA20 缺失时标「未确认」）。
                  </p>
                </>
              );
            })()}

            <details className="mt-4 border-t border-border/50 pt-3">
              <summary className="cursor-pointer text-xs text-muted-foreground">
                看按方法的原始清单（结构类方法，仅供参考；不再作为每日主视角）
              </summary>
              <div className="mt-3 grid gap-3 md:grid-cols-2">
                {data.sections.shortline.map((method) => (
                  <Link
                    key={method.id}
                    to={`/workbench/shortline?method=${method.id}&date=${contextDate}`}
                    className="rounded-lg border border-border p-3 transition hover:bg-accent"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-medium">{method.name}</span>
                      <ArrowRight className="h-4 w-4 text-muted-foreground" />
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">{method.question}</p>
                    <div className="mt-2 flex flex-wrap gap-3 text-xs">
                      <span>发现 <b>{method.count}</b></span>
                      <span>跟踪 {method.tracking}</span>
                      <span className="text-emerald-600">确认 {method.confirming}</span>
                      <span className="text-rose-600">失效 {method.invalid}</span>
                      {!method.default_daily ? <Badge variant="warning">非默认每日</Badge> : null}
                    </div>
                  </Link>
                ))}
              </div>
              <p className="mt-2 text-xs text-muted-foreground">
                这些方法只看日线结构，不知道今天市场在看什么（例如会给青岛啤酒这类 20 日超额但当天无注意力的票），
                所以降级为参考；每日主视角改为上面的聚焦池。
              </p>
            </details>
          </ReviewSection>

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="longterm-changes"
            title="⑦ 长线变化"
            summary={listSummary(data.sections.longterm_changes,
              `有启动痕迹 ${data.sections.longterm_changes.visible_count ?? data.sections.longterm_changes.rows.length} 条 · 跟踪 ${data.sections.longterm_changes.tracking_count ?? 0} 条`)}
          >
            <TrackReviewFeedback actions={trackActions} />
            {data.sections.longterm_changes.status !== 'ok' ? (
              <>
                <p className="text-sm text-muted-foreground">{data.sections.longterm_changes.reason}</p>
                <p className="mt-2 text-xs text-muted-foreground">
                  建长线跟踪：点下面任意股票代码进个股页，在「长线跟踪（horizon=long）」里选假设分类即可。
                </p>
              </>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  跟踪 {data.sections.longterm_changes.tracking_count ?? 0} 条长线假设 ·
                  当前展示 {data.sections.longterm_changes.visible_count ?? data.sections.longterm_changes.rows.length} 条有启动痕迹 ·
                  有效披露日期更新才标「有新披露」；仅比较本地已缓存记录，缺数不代表没有新披露
                  {data.sections.longterm_changes.from_cache && data.sections.longterm_changes.computed_at ? (
                    <span className="ml-2 text-muted-foreground/80">
                      （机构/户数证据已于 {data.sections.longterm_changes.computed_at.replace('T', ' ').slice(0, 16)} 算好，源文件未变不重算）
                    </span>
                  ) : null}
                </p>
                {(data.sections.longterm_changes.hidden_no_launch ?? 0) > 0 ? (
                  <details className="mt-1 text-[11px] text-muted-foreground">
                    <summary className="cursor-pointer">
                      已隐藏 {data.sections.longterm_changes.hidden_no_launch} 只无启动痕迹（业绩好但长期没涨，等走出独立小阳线再看）
                    </summary>
                    <ul className="mt-1 space-y-0.5 pl-4">
                      {(data.sections.longterm_changes.hidden_rows ?? []).map((item) => (
                        <li key={`hidden-${item.code}`}>
                          {item.code} {item.name} — {item.reason ?? '没有启动痕迹'}
                        </li>
                      ))}
                    </ul>
                  </details>
                ) : null}
                {(data.sections.longterm_changes.rows?.length ?? 0) === 0 ? (
                  <p className="mt-2 text-sm text-muted-foreground">
                    当前没有带启动痕迹的长线票；无启动的业绩改善票已隐藏，等走出独立小阳线再看。
                  </p>
                ) : (
                <ul className="mt-1 space-y-1.5 text-sm">
                  {data.sections.longterm_changes.rows.slice(0, 8).map((row) => {
                    const disclosure = row.disclosure;
                    const checkedAt = (disclosure?.last_checked_at ?? disclosure?.fingerprint_at)?.slice(0, 10);
                    const detail = [
                      disclosure?.description ? `披露口径：${disclosure.description}` : '',
                      disclosure?.reason,
                    ].filter(Boolean).join('；');
                    // 披露口径里已经写了报告期，就不再单独重复一次
                    const showReportPeriod =
                      Boolean(row.earnings?.report_period) && !disclosure?.description?.includes(row.earnings?.report_period ?? '');
                    return (
                      <li
                        key={`${row.code}-${row.hypothesis_key}`}
                        className="border-b border-border/30 pb-1 last:border-0"
                      >
                        <div className="flex flex-wrap items-baseline gap-x-2">
                          <Link
                            className="text-primary hover:underline"
                            to={`/workbench/stock/${row.code}?as_of=${data.as_of}&date=${contextDate}`}
                          >
                            {row.code}
                          </Link>
                          {row.name ? <span className="text-foreground">{row.name}</span> : null}
                          <span className="text-muted-foreground">{row.hypothesis || row.hypothesis_key}</span>
                          {row.status === 'pending' ? (
                            <span className="rounded bg-elevated px-1 text-[11px] text-muted-foreground">待确认</span>
                          ) : null}
                          {row.launch?.state === 'extended' ? (
                            <span className="rounded bg-amber-100 px-1 text-[11px] text-amber-700">启动中 · 已加速</span>
                          ) : row.launch?.state === 'launch' ? (
                            <span className="rounded bg-emerald-100 px-1 text-[11px] text-emerald-700">有启动痕迹</span>
                          ) : row.launch?.state === 'unknown' ? (
                            <span className="rounded bg-elevated px-1 text-[11px] text-muted-foreground">启动待确认</span>
                          ) : null}
                          {disclosure?.has_new_disclosure ? (
                            <span className="rounded bg-amber-100 px-1 text-[11px] text-amber-700">有新披露</span>
                          ) : disclosure?.status === 'not_tracked' ? (
                            <span className="rounded bg-elevated px-1 text-[11px] text-muted-foreground">关注池</span>
                          ) : disclosure?.status === 'pending' ? (
                            <span className="text-[11px] text-muted-foreground">尚无披露指纹</span>
                          ) : disclosure?.status === 'limited' || disclosure?.status === 'error' ? (
                            <span className="text-[11px] text-muted-foreground">数据待更新</span>
                          ) : (
                            <span className="text-[11px] text-muted-foreground">
                              {disclosure?.last_checked_at
                                ? `最近核验 ${checkedAt} · 本地披露记录未变化`
                                : checkedAt
                                  ? `指纹记录于 ${checkedAt} · 本地披露记录未变化`
                                  : '尚无披露核验记录'}
                            </span>
                          )}
                        </div>
                        {(row.review_tracks ?? []).map((track) => (
                          <div key={track.track_id} className="mt-1 flex flex-wrap items-center gap-2">
                            {(row.review_tracks?.length ?? 0) > 1 ? <span className="text-xs text-muted-foreground">{track.hypothesis_key}</span> : null}
                            <TrackReviewActions track={track} actions={trackActions} />
                          </div>
                        ))}
                        <div className="mt-0.5 break-words pl-0 text-[11px] text-muted-foreground">
                          {[
                            row.launch?.reason ? `启动：${row.launch.reason}` : null,
                            detail,
                            showReportPeriod ? `业绩报告期 ${row.earnings?.report_period}` : null,
                            row.earnings?.profit_yoy != null ? `净利同比 ${row.earnings.profit_yoy}%` : null,
                            row.next_review_at ? `下次复核 ${row.next_review_at.slice(0, 10)}` : null,
                          ]
                            .filter(Boolean)
                            .join(' · ') || '—'}
                        </div>
                      </li>
                    );
                  })}
                </ul>
                )}
              </>
            )}
          </ReviewSection>

          {/* ⑧ 原「今天待处理什么」按用户 2026-11-27 口径下线：人不可能逐只复盘，
              研究案复核动作挪到 ⑨ 的折叠区，主视图换成「最近涨得好的票」。 */}
          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="strong-watch"
            title="⑧ 强势观察"
            summary={listSummary(data.sections.strong_watch,
              `近 5 日 · 观察 ${data.sections.strong_watch?.rows?.length ?? 0} 只 · 领涨参照 ${data.sections.strong_watch?.leader_rows?.length ?? 0} 只`)}
          >
            {data.sections.strong_watch?.status !== 'ok' ? (
              <p className="text-sm text-muted-foreground">
                {data.sections.strong_watch?.reason ?? '还没有强势票快照，运行 scripts/build_strong_watch.py'}
              </p>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  按近 5 日涨幅排 · 扫描 {data.sections.strong_watch?.coverage?.scanned ?? 0} 只
                  （已剔除 ST / 北交所 / 科创板 / 成交额 &lt; 1.5 亿）· 观察{' '}
                  {data.sections.strong_watch?.rows?.length ?? 0} 只 · 其中今日涨停/炸板{' '}
                  {data.sections.strong_watch?.coverage?.with_limit_up ?? 0} 只
                  {data.sections.strong_watch?.as_of && data.sections.strong_watch.stale
                    ? ` · 快照为 ${data.sections.strong_watch.as_of}`
                    : ''}
                </p>
                {(data.sections.strong_watch?.leader_rows ?? []).length > 0 ? (
                  <p className="mt-1 text-xs text-amber-700">
                    另有 {(data.sections.strong_watch?.leader_rows ?? []).length} 只近 5 日也在涨，但 20 日涨幅已 ≥45%
                    或已从 20 日高点回落 8% 以上，不重复占主榜，列在下方「领涨参照」：
                    {(data.sections.strong_watch?.leader_rows ?? [])
                      .slice(0, 3)
                      .map((row) => `${row.name ?? row.code} ${pct(row.ret5, 1)}`)
                      .join(' / ')}
                    …
                  </p>
                ) : null}
                {(data.sections.strong_watch?.rows ?? []).length === 0 ? (
                  <p className="mt-2 text-sm text-muted-foreground">今天没有近 5 日涨幅 ≥8% 且还没走完的票。</p>
                ) : (
                  <table className="mt-2 w-full min-w-[52rem] text-left text-xs">
                    <thead>
                      <tr className="text-muted-foreground">
                        <th className="py-1">代码</th>
                        <th className="text-right">5 日</th>
                        <th className="text-right">20 日</th>
                        <th className="text-right">今日</th>
                        <th className="text-right">离 20 日高</th>
                        <th>位置</th>
                        <th>日K</th>
                        <th>为什么被看</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(data.sections.strong_watch?.rows ?? []).map((row) => (
                        <tr key={`strong-${row.code}`} className="border-t border-border/50">
                          <td className="py-1">
                            <Link
                              className="text-primary hover:underline"
                              to={`/workbench/stock/${row.code}?as_of=${data.as_of}&date=${contextDate}`}
                            >
                              {row.code}
                            </Link>
                            {row.name ? <span className="ml-1">{row.name}</span> : null}
                          </td>
                          <td className={`text-right font-medium ${changeTone(row.ret5)}`}>{pct(row.ret5, 1)}</td>
                          <td className="text-right">{pct(row.ret20, 1)}</td>
                          <td className={`text-right ${changeTone(row.pct_today)}`}>
                            {pct(row.pct_today, 1)}
                          </td>
                          <td className="text-right text-muted-foreground">{pct(row.gap_to_high20, 1)}</td>
                          <td>
                            <span className="text-muted-foreground">{row.stage ?? '—'}</span>
                          </td>
                          <td>
                            <CandleSparkline bars={row.spark_bars} />
                          </td>
                          <td className="text-muted-foreground">
                            {[
                              row.tag,
                              row.hot_board ? `${row.hot_board} #${row.hot_rank ?? '—'}` : null,
                              row.hot_keyword ?? null,
                            ]
                              .filter(Boolean)
                              .join(' · ') || '—'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
                {(data.sections.strong_watch?.leader_rows ?? []).length > 0 ? (
                  <details className="mt-2 border-t border-border/50 pt-1">
                    <summary className="cursor-pointer text-xs text-muted-foreground">
                      领涨参照（20 日已涨超 45% 或从高点回落 8% 以上，只看不追）：
                      {(data.sections.strong_watch?.leader_rows ?? []).length} 只
                    </summary>
                    <ul className="mt-1 space-y-1 text-xs">
                      {(data.sections.strong_watch?.leader_rows ?? []).map((row) => (
                        <li key={`leader-${row.code}`} className="flex flex-wrap items-baseline gap-2">
                          <Link className="text-primary hover:underline" to={`/workbench/stock/${row.code}?as_of=${data.as_of}&date=${contextDate}`}>
                            {row.code}
                          </Link>
                          <span>{row.name}</span>
                          <CandleSparkline bars={row.spark_bars} />
                          <span className="text-muted-foreground">
                            5 日 {pct(row.ret5, 1)} · 20 日 {pct(row.ret20, 1)} · 离高点{' '}
                            {pct(row.gap_to_high20, 1)}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </details>
                ) : null}
                <p className="mt-2 text-xs text-muted-foreground">
                  口径：只按价格排，不含基本面与消息面；「位置」按 20 日涨幅与离高点距离粗分（起步 / 刚突破 / 中段 / 高位）。
                  「为什么被看」只标客观事实（涨停 / 炸板 / 热榜排名 / 热度关键词），没标注不代表更差。
                </p>
              </>
            )}
          </ReviewSection>

          {/* ⑨ 研究案跨日观察已搬到独立页面 /workbench/research（2026-11-27 用户口径）：
              首页要回答「今天盯谁」，研究案按复核日推进、长期「本轮有变化 0 案」，
              留在首页只会挤掉真正要看的票。这里只留一个入口。 */}
          <Link
            className="flex min-h-12 items-center gap-2 rounded-md border-b border-border px-3 py-2 text-sm hover:bg-accent"
            to={`/workbench/research?date=${data.review_as_of ?? data.as_of}`}
          >
            <ArrowRight aria-hidden className="size-4 shrink-0 text-primary" />
            <span className="shrink-0 font-semibold text-foreground">⑨ 研究跟踪</span>
            <span className="ml-auto text-right text-xs text-muted-foreground tabular-nums">
              {listSummary(data.sections.research_observe,
                `观察 ${data.sections.research_observe?.observed ?? 0} 案 · 有变化 ${data.sections.research_observe?.changed ?? 0} 案`)}
              {data.sections.todos.length > 0 ? ` · 待确认 ${data.sections.todos.length} 条` : ''}
            </span>
          </Link>

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="trigger-scan"
            title="⑩ 今日触发扫描"
            summary={listSummary(data.sections.trigger_scan, '超跌 / 急涨回踩 / 横盘 / 走强 / 小涨连绵')}
          >
            {data.sections.trigger_scan?.status !== 'ok' ? (
              <p className="text-sm text-muted-foreground">
                {data.sections.trigger_scan?.reason ?? '还没有触发扫描快照，运行 scripts/scan_triggers.py --write'}
              </p>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  扫描日 {data.sections.trigger_scan?.as_of ?? '—'}
                  {' · '}覆盖 {data.sections.trigger_scan?.scanned ?? 0} 只
                  {data.sections.trigger_scan?.stale_skipped
                    ? ` · 停牌/退市跳过 ${data.sections.trigger_scan?.stale_skipped} 只`
                    : ''}
                </p>
                <nav aria-label="跳到触发分类" className="mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-xs">
                  {TRIGGER_GROUPS.map(({ name, title }) => {
                    const scan = data.sections.trigger_scan;
                    const extreme = name === 'slide_stall' ? scan?.extreme_counts?.slide_stall : null;
                    const text = `${title} ${scan?.counts?.[name] ?? '—'}${extreme ? `（极值 ${extreme}）` : ''}`;
                    if (!scan?.items?.[name]?.length) return <span key={name} className="text-muted-foreground">{text}</span>;
                    const id = `trigger-${name}`;
                    return (
                      <a key={name} className="text-primary hover:underline" href={`#${id}`} onClick={() => {
                        const group = document.getElementById(id);
                        if (group instanceof HTMLDetailsElement) group.open = true;
                      }}>{text}</a>
                    );
                  })}
                </nav>
                <p className="mt-1 text-xs text-muted-foreground">
                  各组先看前 {SCAN_PREVIEW_ROWS} 只。跌速 = 同一区间累计跌幅 ÷ 交易日数，不是反弹概率。
                  涨跌按收盘比较；横盘振幅另列。点开区间看入围依据。
                </p>
                {data.sections.trigger_scan?.stale ? (
                  <p className="mt-1 text-xs text-amber-600">
                    当天还没有新快照，上面是 {data.sections.trigger_scan?.as_of} 的结果（不是今日信号）
                  </p>
                ) : null}
                <p className="mt-1 text-xs text-muted-foreground">
                  走强次日复核：{data.sections.trigger_scan?.confirm?.status === 'ok'
                    ? `候选 ${data.sections.trigger_scan?.confirm?.candidates ?? 0} 只 · 确认 ${data.sections.trigger_scan?.confirm?.counts?.confirmed ?? 0} 只 · 大单不足 ${data.sections.trigger_scan?.confirm?.counts?.no_big_order ?? 0} 只 · 已走弱 ${data.sections.trigger_scan?.confirm?.counts?.faded ?? 0} 只`
                    : (data.sections.trigger_scan?.confirm?.reason ?? '当日未做走强确认')}
                </p>
                {(data.sections.trigger_scan?.confirm?.confirmed ?? []).length > 0 ? (
                  <ul className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs">
                    {(data.sections.trigger_scan?.confirm?.confirmed ?? []).map((item) => (
                      <li key={`confirm-${item.code}`} className="text-emerald-700">
                        <Link className="text-primary hover:underline" to={`/workbench/stock/${item.code}?as_of=${data.as_of}&date=${contextDate}`}>
                          {item.code}
                        </Link>
                        {item.name ? ` ${item.name}` : ''}
                        {` 续强 ${pctRaw(item.chg_pct)} · 净买入 ${item.lhb_net_wan ?? '—'} 万`}
                      </li>
                    ))}
                  </ul>
                ) : null}
                {data.sections.trigger_scan?.counts?.slow_climb === 0 ? (
                  <p className="mt-3 text-xs text-muted-foreground">
                    小涨连绵：本次扫描未列出候选，数据覆盖见口径说明。
                  </p>
                ) : null}
                {TRIGGER_GROUPS.map(({ name, title, period, order, decline }) => {
                  const rows = data.sections.trigger_scan?.items?.[name] ?? [];
                  if (rows.length === 0) return null;
                  const expanded = scanExpanded[name] ?? false;
                  // 用户口径（2026-11-30）：crash_stall 里反弹失败的默认折叠，
                  // 否则同一只票每天挂着，看不出「已经走坏了」。
                  const expiredRows = name === 'crash_stall' ? rows.filter((row) => row.bounce_state === '失效') : [];
                  const activeRows = expiredRows.length > 0 ? rows.filter((row) => row.bounce_state !== '失效') : rows;
                  const visible = expanded ? activeRows : activeRows.slice(0, SCAN_PREVIEW_ROWS);
                  const hits = data.sections.trigger_scan?.counts?.[name] ?? rows.length;
                  const label = `${title} · ${rows[0].move || name === 'quick_pullback' ? order : '按历史快照原序'}`;
                  const body = (
                    <>
                      <div className={expanded ? "mt-1 max-h-96 overflow-y-auto" : "mt-1"}>
                        <ul className="flex flex-col gap-y-0.5 text-xs text-muted-foreground">
                          {visible.map((item, index) => (
                            <li key={`${name}-${item.code}`} className="grid gap-x-3 border-b border-border/30 py-1 last:border-0 sm:grid-cols-[minmax(12rem,1fr)_2fr]">
                              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                                <span className="w-6 shrink-0 text-right text-[10px] text-muted-foreground">
                                  {index + 1}
                                </span>
                                <Link
                                  className="text-primary hover:underline"
                                  to={`/workbench/stock/${item.code}?as_of=${data.as_of}&date=${contextDate}`}
                                >
                                  {item.code}
                                </Link>
                                {item.name ? (
                                  <span className="shrink-0 text-foreground">{item.name}</span>
                                ) : null}
                                <span className="shrink-0 rounded bg-elevated px-1 text-[10px] text-muted-foreground">
                                  {boardLabel(item.board)}
                                </span>
                                {item.spark_bars ? (
                                  <CandleSparkline bars={item.spark_bars} />
                                ) : name === 'slow_climb' && item.spark ? (
                                  <Sparkline points={item.spark} />
                                ) : null}
                                {name !== 'flow_dip' && item.cross === 'flow+oversold' ? (
                                  <span className="shrink-0 text-[10px] font-medium text-rose-600" title="同期龙虎榜净买/机构净买达标：超跌 × 资金 交叉">
                                    ×资金
                                  </span>
                                ) : null}
                                {name === 'sharp_drop' && item.rebound_flags?.includes('failed_rebound') ? (
                                  <span
                                    className="shrink-0 text-[10px] font-medium text-rose-600"
                                    title={item.rebound_note || '反弹后次一交易日继续下跌'}
                                  >
                                    反弹失败
                                  </span>
                                ) : null}
                                {name === 'sharp_drop' && item.rebound_flags?.includes('small_yang_repair') ? (
                                  <span
                                    className="shrink-0 text-[10px] font-medium text-emerald-600"
                                    title={item.rebound_note || '下跌过程中连续小阳线'}
                                  >
                                    小阳修复
                                  </span>
                                ) : null}
                                {name === 'slow_climb' && (item.lhb_seat_days ?? 0) >= SLOW_RELAY_DAYS_MIN ? (
                                  <span className="shrink-0 text-[10px] font-medium text-emerald-600" title="同一游资营业部多日出现在买方：资金在来回接力">
                                    接力
                                  </span>
                                ) : null}
                                {name === 'slow_climb' && (item.lhb_net_wan ?? 0) < 0 ? (
                                  <span className="shrink-0 text-[10px] font-medium text-rose-600" title="近 20 日龙虎榜整体净卖出">
                                    净卖
                                  </span>
                                ) : null}
                                {name === 'stall' && item.today_limit_up ? (
                                  <span className="shrink-0 text-[10px] font-medium text-rose-600" title="横盘期间当天涨停：可能有资金开始做">
                                    涨停
                                  </span>
                                ) : null}
                                {name === 'stall' && !item.today_limit_up && item.today_strong ? (
                                  <span
                                    className="shrink-0 text-[10px] font-medium text-amber-600"
                                    title="横盘期间出现明显异动：涨幅 ≥3%，或阳线 + 涨幅 ≥1% + 成交额放大 1.2 倍"
                                  >
                                    今日异动
                                  </span>
                                ) : null}
                                {name === 'stall' && (item.streak_days ?? 0) > 1 ? (
                                  <span className="shrink-0 text-[10px] text-muted-foreground">
                                    连续 {item.streak_days} 天
                                  </span>
                                ) : null}
                                {name === 'crash_stall' && item.bounce_state === '二波启动' ? (
                                  <span className="shrink-0 text-[10px] font-medium text-emerald-600" title="反弹过、回踩过、又开始走：二波启动">
                                    二波启动
                                  </span>
                                ) : null}
                                {name === 'slide_stall' && item.severity === 'extreme' ? (
                                  <span className="shrink-0 text-[10px] text-rose-600">极值</span>
                                ) : null}
                              </div>
                              {item.move ? (
                                <details className="ml-8 text-xs leading-relaxed sm:ml-0">
                                  <summary className="cursor-pointer py-0.5 tabular-nums">
                                    <strong className={item.move.change_pct === 0 ? 'text-foreground' : changeTone(item.move.change_pct)}>
                                      {item.move.change_pct > 0 ? '+' : ''}{pctRaw(item.move.change_pct)}
                                    </strong>
                                    {' / '}{item.move.trading_days} 个交易日
                                    {decline ? ` · 跌速 ${pctRaw(Math.abs(item.move.pct_per_day))}/日` : ''}
                                    {name === 'stall' && item.range_pct != null ? ` · 振幅 ${pctRaw(item.range_pct)}` : ''}
                                    {(name === 'breakout' || name === 'breakout_pending') && item.volume_ratio != null ? ` · 量比 ${item.volume_ratio}` : ''}
                                    {name === 'slow_climb' && item.up_day_ratio != null ? ` · 其中上涨 ${Math.round(item.up_day_ratio * item.move.trading_days)} 天` : ''}
                                    {name === 'slow_climb' && item.grade ? ` · ${item.grade} 档` : ''}
                                    <span className="block pl-4 text-muted-foreground">
                                      {period}：{item.move.start_date ?? '日期缺失'} 至 {item.move.end_date ?? '日期缺失'}
                                      {name === 'sharp_drop' && item.move.end_date !== data.sections.trigger_scan?.as_of && item.drop_pct != null ? `；截至扫描日 ${pctRaw(item.drop_pct)}` : ''}
                                    </span>
                                  </summary>
                                  <div className="pl-4 text-muted-foreground">
                                    {triggerEvidence(item, name)}
                                  </div>
                                </details>
                              ) : (
                                <p className="ml-8 text-xs text-muted-foreground sm:ml-0">{triggerEvidence(item, name) || '旧快照未记录区间'}</p>
                              )}
                            </li>
                          ))}
                        </ul>
                      </div>
                      {expiredRows.length > 0 ? (
                        <details className="mt-1 border-t border-border/40 pt-1">
                          <summary className="cursor-pointer text-[10px] text-muted-foreground">
                            已失效 {expiredRows.length} 只（跌破信号日低点，不再当反弹候选）
                          </summary>
                          <ul className="mt-1 flex flex-col gap-y-0.5 text-[11px] text-muted-foreground">
                            {expiredRows.map((item) => (
                              <li key={`${name}-expired-${item.code}`} className="flex flex-wrap items-baseline gap-2">
                                <Link className="text-primary hover:underline" to={`/workbench/stock/${item.code}?as_of=${data.as_of}&date=${contextDate}`}>
                                  {item.code}
                                </Link>
                                {item.name ? <span className="text-foreground">{item.name}</span> : null}
                                {item.move ? <span>{item.move.start_date ?? '日期缺失'} 至 {item.move.end_date ?? '日期缺失'} · {item.move.trading_days} 个交易日 {pctRaw(item.move.change_pct)}</span> : null}
                                <span className="text-[10px]">
                                  进榜第 {item.age_days ?? 1} 天 · 最高反弹 {pctRaw(item.max_bounce_pct, 1)} · 相对信号日{' '}
                                  {pctRaw(item.ret_since_signal_pct, 1)}
                                </span>
                              </li>
                            ))}
                          </ul>
                        </details>
                      ) : null}
                      <p className="mt-1 text-[10px] text-muted-foreground">
                        显示 {visible.length} 只 · 扫描命中{' '}
                        {hits} 只
                        {activeRows.length > SCAN_PREVIEW_ROWS ? (
                          <button
                            type="button"
                            className="ml-2 text-primary hover:underline"
                            onClick={() => setScanExpanded((prev) => ({ ...prev, [name]: !expanded }))}
                          >
                            {expanded ? '收起' : `显示全部 ${activeRows.length} 只`}
                          </button>
                        ) : null}
                      </p>
                    </>
                  );
                  if (name === 'stall') {
                    // 用户口径（2026-12-04）：横盘一百来只，默认折成一张表，点开再看
                    return (
                      <details id={`trigger-${name}`} key={name} className="mt-3 scroll-mt-4">
                        <summary className="cursor-pointer text-xs font-medium">
                          {label} · 命中 {hits} 只{rows.length < hits ? `，名单保留 ${rows.length} 只` : ''}（点开看）
                        </summary>
                        {body}
                      </details>
                    );
                  }
                  return (
                    <div id={`trigger-${name}`} key={name} className="mt-3 scroll-mt-4">
                      <p className="text-xs font-medium">{label}</p>
                      {body}
                    </div>
                  );
                })}
                {/* 口径与回放说明默认收起（用户 2026-11-30：点进去看看就行，不要铺开） */}
                {(data.sections.trigger_scan?.limitations ?? []).length > 0 ? (
                  <details className="mt-2">
                    <summary className="cursor-pointer text-[11px] text-muted-foreground">
                      口径与回放说明（{data.sections.trigger_scan?.limitations?.length ?? 0} 条，点开看）
                    </summary>
                    <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[11px] leading-relaxed text-muted-foreground">
                      {(data.sections.trigger_scan?.limitations ?? []).map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  </details>
                ) : null}
              </>
            )}
          </ReviewSection>

          {data.limitations.length > 0 ? (
            <Card title="数据限制">
              <ul className="list-disc pl-5 text-xs text-muted-foreground">
                {data.limitations.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </Card>
          ) : null}
        </div>
      ) : null}
    </AppPage>
  );
};

export default WorkbenchPage;
