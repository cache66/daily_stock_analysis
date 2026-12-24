import type React from 'react';
import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigationType, useSearchParams } from 'react-router-dom';
import { ArrowRight, CalendarDays, RefreshCw } from 'lucide-react';
import { AppPage, Badge, Card, InlineAlert, Loading, PageHeader, Tooltip } from '../components/common';
import {
  workbenchApi,
  type WorkbenchFocusRow,
  type WorkbenchHome,
  type WorkbenchReviewItem,
  type WorkbenchSourceHealth,
  type WorkbenchStockNews,
  type WorkbenchTriggerItem,
} from '../api/workbench';
import { CompanyClueFacts, CompanyClueMore, CompanyClues } from '../components/workbench/CompanyClues';
import { ListPager } from '../components/workbench/ListPager';
import { SlowClimbMerged } from '../components/workbench/SlowClimbMerged';
import { EventPulseSummary } from '../components/workbench/EventPulseSummary';
import { StockEventNews } from '../components/workbench/StockEventNews';
import { StockRiskBadge } from '../components/workbench/StockRiskBadge';
import { ReviewSection } from '../components/workbench/ReviewSection';
import { ReviewShortlist } from '../components/workbench/ReviewShortlist';
import { StockCatalysts } from '../components/workbench/StockCatalysts';
import { ImportantEvents } from '../components/workbench/ImportantEvents';
import { CandleSparkline } from '../components/workbench/Sparklines';
import { SectorPersistence } from '../components/workbench/SectorPersistence';
import { focusReasonText, isStStockName, lhbTag, limitStatText, wanText } from './workbenchDisplay';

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
  if (section?.status === 'degraded') {
    return section.stale ? `${summary} · 降级 · ${section.as_of ?? '旧'} 快照` : `${summary} · 降级`;
  }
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
function focusEvidenceDims(
  row: WorkbenchFocusRow,
): Array<{ label: string; value: string; ok: boolean; title: string }> {
  const reasons = row.reasons ?? [];
  const capital = Boolean(row.in_lhb || row.in_limit_up);
  const structureOk = Boolean(row.in_structure ?? reasons.some((reason) => reason.includes('站稳 MA20')));
  const structureMissing = row.structure_missing_ma20 === true
    || row.structure_state === 'missing_ma20'
    || reasons.some((reason) => reason.includes('MA20 数据缺失'));
  let structure: { value: string; ok: boolean; title: string };
  if (structureOk) {
    const bits: string[] = [];
    if (row.excess20_pp != null) {
      bits.push(`20 日超额 ${row.excess20_pp >= 0 ? '+' : ''}${row.excess20_pp.toFixed(1)}pp`);
    }
    if (row.dist_ma20 != null) bits.push(`高于 MA20 ${(row.dist_ma20 * 100).toFixed(1)}%`);
    structure = {
      value: '✓',
      ok: true,
      title: bits.length ? `20 日跑赢且站稳 MA20（${bits.join('，')}）` : '结构有证据',
    };
  } else if (structureMissing) {
    structure = {
      value: 'MA20缺失',
      ok: false,
      title: '超额为正但 MA20 数据缺失：结构未确认，也不计结构分',
    };
  } else if (row.structure_state === 'below_ma20' && row.dist_ma20 != null) {
    const excess = row.excess20_pp != null
      ? `20 日超额 ${row.excess20_pp >= 0 ? '+' : ''}${row.excess20_pp.toFixed(1)}pp，`
      : '';
    structure = {
      value: `低于MA20 ${Math.abs(row.dist_ma20 * 100).toFixed(1)}%`,
      ok: false,
      title: `${excess}收盘低于 MA20：结构未确认，不计结构分`,
    };
  } else if (row.structure_state === 'underperform' && row.excess20_pp != null) {
    structure = {
      value: `超额${row.excess20_pp >= 0 ? '+' : ''}${row.excess20_pp.toFixed(1)}pp`,
      ok: false,
      title: '20 日未跑赢全市场中位：结构未确认，不计结构分',
    };
  } else if (row.structure_state === 'missing') {
    structure = {
      value: '数据缺失',
      ok: false,
      title: '本地日线不足或结构指标缺失：不能确认结构，也不计结构分',
    };
  } else if (row.in_structure === false) {
    structure = { value: '未确认', ok: false, title: '结构暂无完整确认证据' };
  } else {
    structure = { value: '—', ok: false, title: '结构暂无证据' };
  }
  return [
    {
      label: '热度',
      value: row.in_hot ? '✓' : '—',
      ok: Boolean(row.in_hot),
      title: row.in_hot ? '人气榜/飙升榜命中' : '热度榜未命中',
    },
    {
      label: '资金',
      value: capital ? '✓' : '—',
      ok: capital,
      title: capital ? '龙虎榜或涨停主动性有证据' : '资金维度暂无证据',
    },
    { label: '结构', ...structure },
  ];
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

type PeerListKey = 'focus_pool' | 'strong_watch' | 'slow_climb' | 'hundred_day_high' | 'longterm_pool';
type PeerSets = Record<PeerListKey, Set<string>>;

const PEER_BADGES: Record<PeerListKey, { label: string; title: string }> = {
  focus_pool: { label: '也在聚焦池', title: '同时出现在 ⑥ 聚焦池' },
  strong_watch: { label: '也在强势观察', title: '同时出现在 ⑧ 强势观察' },
  slow_climb: { label: '也在小涨池', title: '同时出现在「小涨连绵 · 逆势慢牛」' },
  hundred_day_high: { label: '也在百日新高', title: '同时出现在「百日新高」' },
  longterm_pool: { label: '也在长线池', title: '同时出现在 ⑦ 长线观察池' },
};

function PeerBadges({
  code,
  current,
  peers,
}: {
  code: string;
  current: PeerListKey;
  peers: PeerSets;
}) {
  const matches = (Object.keys(PEER_BADGES) as PeerListKey[]).filter(
    (key) => key !== current && peers[key].has(code),
  );
  if (matches.length === 0) return null;
  return (
    <>
      {matches.map((key) => (
        <Badge key={`peer-${key}`} title={PEER_BADGES[key].title}>
          {PEER_BADGES[key].label}
        </Badge>
      ))}
    </>
  );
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

const SCAN_PAGE_SIZE = 5;
const LIMIT_UP_PAGE_SIZE = 15;
const NEWS_PAGE_SIZE = 10;
const LONGTERM_POOL_PAGE_SIZE = 10;

function paginateRows<T>(rows: T[], page: number, pageSize: number) {
  const pageCount = Math.max(1, Math.ceil(rows.length / pageSize));
  const safePage = Math.min(Math.max(1, page), pageCount);
  return {
    page: safePage,
    pageCount,
    rows: rows.slice((safePage - 1) * pageSize, safePage * pageSize),
  };
}

function limitUpSortValue(row: WorkbenchReviewItem, key: string): number | string | null | undefined {
  const init = row.initiative ?? {};
  switch (key) {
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
}

function patternRowsCount(
  rankRows: Array<{ pattern?: { key: string } | null }>,
  upRows: Array<{ pattern?: { key: string } | null }>,
): number {
  return [...rankRows, ...upRows].filter((row) => row.pattern?.key === 'base_pullback').length;
}
const TRIGGER_GROUPS = [
  { name: 'sharp_drop', title: '短期急跌榜', period: '局部高点 → 扫描日收盘', order: '当前平均日跌幅多的靠前，今日反弹靠后', decline: true },
  { name: 'quick_pullback', title: '急涨短回踩再涨', period: '底部 → 波段高 → 回踩低点 → 今天', order: '前面涨势优先，再看今日反弹', decline: false },
  { name: 'crash_stall', title: '急涨急跌后止跌', period: '高点 → 谷底', order: '短期跌幅多的靠前，再看跌速，已失效单列', decline: true },
  { name: 'flow_dip', title: '资金逆势接', period: '高点 → 谷底', order: '跌速优先，已见净买、不要求企稳', decline: true },
  { name: 'slide_stall', title: '深跌后跌不动', period: '区间高点 → 扫描日', order: '跌速优先', decline: true },
  { name: 'stall', title: '横盘跌不动', period: '横盘首尾收盘', order: '当日涨停、异动优先', decline: false },
  { name: 'breakout', title: '走强', period: '前收 → 扫描日', order: '量比高的在前', decline: false },
  { name: 'breakout_pending', title: '走强待确认', period: '前收 → 扫描日', order: '仍需次日复核', decline: false },
] as const;

function triggerEvidence(item: WorkbenchTriggerItem): string {
  return item.why || '';
}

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
  // 快讯 / 涨停 / 触发扫描长名单统一分页，不展开整页
  const [newsPage, setNewsPage] = useState(1);
  const [limitUpPage, setLimitUpPage] = useState(1);
  const [longtermPoolPage, setLongtermPoolPage] = useState(1);
  const [scanPages, setScanPages] = useState<Record<string, number>>({});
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

  const load = useCallback(async (force = false, silent = false) => {
    if (!silent) {
      setLoading(true);
      setError(null);
    }
    try {
      setData(await workbenchApi.getHome(date || undefined, force));
    } catch (exc) {
      if (!silent) setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      if (!silent) setLoading(false);
    }
  }, [date]);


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
  const handleStockNewsUpdated = useCallback((next: WorkbenchStockNews) => {
    setData((prev) => prev ? { ...prev, sections: { ...prev.sections, stock_news: next } } : prev);
  }, []);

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
        setNewsPage(1);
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

  // 复盘产物还在生成 / 缓存 key 变化后后台重算时不要干等：每 3 秒静默重试一次，最多 20 次（约 1 分钟）
  const waitingForRebuild = Boolean(data?.pending || (data?.stale && data?.rebuilding));
  useEffect(() => {
    if (!waitingForRebuild) {
      setPendingTries(0);
      return;
    }
    if (pendingTries >= 20) return;
    const timer = globalThis.setTimeout(() => {
      setPendingTries((count) => count + 1);
      void load(false, true);
    }, 3000);
    return () => globalThis.clearTimeout(timer);
  }, [waitingForRebuild, pendingTries, load]);

  const review = data?.sections.market_review ?? null;
  const brief = data?.sections.broken_followup_brief ?? null;
  const recentBreaks = data?.sections.recent_breaks ?? null;
  // ④ 涨停榜里标出「近 N 日炸过板」：炸板→再涨停是炸板跟踪最常被问的链路
  const recentBreakMap = new Map((recentBreaks?.rows ?? []).map((item) => [item.code, item]));
  // 行业列带上当天该行业涨停家数：用复盘里的完整行业计数（sector_counts），
  // 旧快照没有该字段时退回截前 8 的 industry_limit_up
  const industryLimitUp = new Map(
    Object.entries(review?.sector_counts ?? {}).map(([industry, stat]) => [industry, stat.limit_up]),
  );
  if (industryLimitUp.size === 0) {
    for (const item of review?.industry_limit_up ?? []) industryLimitUp.set(item.industry, item.count);
  }
  const contextDate = date || data?.review_as_of || data?.as_of || '';
  const riskCodes = Object.fromEntries(
    Object.entries(data?.sections.stock_news?.risk_codes ?? {})
      .filter(([, risk]) => !isStStockName(risk.name)),
  );
  const peerSets: PeerSets = {
    focus_pool: new Set((data?.sections.focus_pool?.rows ?? []).map((row) => row.code)),
    strong_watch: new Set([
      ...(data?.sections.strong_watch?.rows ?? []),
      ...(data?.sections.strong_watch?.leader_rows ?? []),
    ].map((row) => row.code)),
    slow_climb: new Set((data?.sections.slow_climb?.rows ?? []).map((row) => row.code)),
    hundred_day_high: new Set((data?.sections.hundred_day_high?.rows ?? []).map((row) => row.code)),
    longterm_pool: new Set((data?.sections.longterm_pool?.rows ?? []).map((row) => row.code)),
  };
  const riskBadge = (code?: string | null) => (
    <StockRiskBadge risk={code ? riskCodes[code] : undefined} className="ml-1 align-middle" />
  );
  const limitUpPaged = paginateRows(
    review ? sortRows(review.limit_up, limitUpSort, (row) => limitUpSortValue(row, limitUpSort.key)) : [],
    limitUpPage,
    LIMIT_UP_PAGE_SIZE,
  );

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
        <div key={`${location.key}:${data.review_as_of ?? data.as_of}`} className="workbench-page mt-4 space-y-4">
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
                issues.push(`${name} ${section.status === 'degraded' ? '降级' : `未就绪（${section.status}）`}`);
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
                <ReviewShortlist data={data} contextDate={contextDate} risks={riskCodes} />
                <EventPulseSummary section={data.sections.stock_news} asOf={data.as_of} day={contextDate} />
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
            id="broken"
            title="③ 炸板"
            summary={listSummary(
              review,
              `${review.broken.length} 只 · 默认按炸板次数排序${
                brief?.summary?.watching != null ? ` · 跟踪观察中 ${brief.summary.watching} 只` : ''
              }`,
            )}
          >
            {review.broken.length === 0 ? (
              <p className="text-sm text-muted-foreground">当日无炸板记录（或取数缺失，见下方口径）。</p>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  炸板 = 封上又打开：首封越早、炸得越晚越强。「封板成交额」= 首次封板后在涨停价成交的累计金额
                  （只统计涨停价上的成交，不含炸板回落成交；买卖双边，不是未成交封单，也不是主力净流入）；
                  「占全天」= 封板成交额 ÷ 当日成交额；「封板大单买」= 封板期间主动买盘中 ≥20 万的 3 秒快照成交额
                  （3 秒聚合只作大资金方向参考，历史 5 分钟线无方向显示「—」）。窗口按当日分笔 / 历史 5 分钟线计算，没取到的显示「—」。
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
                          label="首次炸板"
                          sortKey="break_time"
                          state={brokenSort}
                          onChange={setBrokenSort}
                          title="首封后第一次跌破涨停价的时间；升序=炸得早的在前"
                        />
                        <SortHeader
                          label="封板成交额"
                          sortKey="seal_trade_amount"
                          state={brokenSort}
                          onChange={setBrokenSort}
                          title="首次封板后在涨停价成交的累计金额；不是未成交封单，也不是净流入"
                        />
                        <SortHeader
                          label="占全天"
                          sortKey="seal_trade_ratio"
                          state={brokenSort}
                          onChange={setBrokenSort}
                          title="封板成交额 ÷ 当日成交额"
                        />
                        <SortHeader
                          label="封板大单买"
                          sortKey="seal_big_buy_amount"
                          state={brokenSort}
                          onChange={setBrokenSort}
                          title="封板期间主动买盘（买盘方向）中 ≥20 万的 3 秒快照成交额；只作大单方向参考，历史 5 分钟线无方向"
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
                          case 'seal_trade_amount':
                            return window.seal_trade_amount ?? null;
                          case 'seal_trade_ratio':
                            return window.seal_trade_ratio ?? null;
                          case 'seal_big_buy_amount':
                            return window.seal_big_buy_amount ?? null;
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
                        const sealAmount = window.seal_trade_amount;
                        const sealRatio = window.seal_trade_ratio;
                        const sealBigBuy = window.seal_big_buy_amount;
                        const sealHint = [
                          sealAmount != null
                            ? `封板成交额 ${amountText(sealAmount)}（首次封板后在涨停价成交的累计金额，不含炸板回落成交；不是未成交封单，也不是净流入）`
                            : '旧快照未统计封板成交额',
                          window.seal_buy_amount != null ? `主动买盘 ${amountText(window.seal_buy_amount)}` : '',
                          window.seal_sell_amount != null ? `主动卖盘 ${amountText(window.seal_sell_amount)}` : '',
                          window.seal_big_buy_amount != null
                            ? `大单及以上买盘 ${amountText(window.seal_big_buy_amount)}（≥20 万快照）`
                            : '',
                          window.break_time ? `首次炸板 ${window.break_time}` : '',
                          window.method ? `口径 ${window.method === 'min5' ? '5 分钟线（无方向）' : '3 秒分笔'}` : '',
                        ].filter(Boolean).join('；');
                        return (
                          <tr key={row.code} className="border-t border-border/50">
                            <td className="py-1">
                              <Link className="text-primary hover:underline" to={`/workbench/stock/${row.code}?as_of=${review.as_of}&date=${contextDate}`}>
                                {row.code}
                              </Link>
                            </td>
                            <td>
                              {row.name}{riskBadge(row.code)}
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
                            <td title={sealHint}>{sealAmount == null ? '—' : amountText(sealAmount)}</td>
                            <td className="text-muted-foreground" title={sealHint}>
                              {sealRatio == null ? '—' : pct(sealRatio, 1)}
                            </td>
                            <td title={sealHint}>{sealBigBuy == null ? '—' : amountText(sealBigBuy)}</td>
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
            <div className="mt-4 border-t border-border/60 pt-3">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="text-sm font-medium text-foreground">炸板后跟踪</span>
                <span className="text-xs text-muted-foreground">
                  逐只拉资金流、炸板时段与分笔放在独立页面，避免拖慢首页；观察窗口 {brief?.window_days ?? 5} 个交易日内
                  没有单次 ≥5% 或累计 ≥3% 的反弹就标记「不再观察」。
                </span>
                <Link
                  className="ml-auto inline-flex items-center gap-1 rounded-md border border-input px-3 py-1 text-xs text-primary hover:bg-accent"
                  to={`/workbench/broken-followup?date=${data.review_as_of ?? data.as_of}`}
                >
                  打开炸板后跟踪 <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </div>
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
            </div>
          </ReviewSection>

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="limit-up"
            title="④ 涨停"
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
                          onChange={(next) => { setLimitUpSort(next); setLimitUpPage(1); }}
                          title="主动性 = 5 日量比 40% + 成交额占流通市值 30% + 封板时间 20% + 首板 10%"
                        />
                        <SortHeader
                          label="首板/连板"
                          sortKey="boards"
                          state={limitUpSort}
                          onChange={(next) => { setLimitUpSort(next); setLimitUpPage(1); }}
                          title="按连板数排：首板=1 板"
                        />
                        <SortHeader
                          label="封板时间"
                          sortKey="seal_time"
                          state={limitUpSort}
                          onChange={(next) => { setLimitUpSort(next); setLimitUpPage(1); }}
                          title="首次封板时间，越早越强（09:25 集合竞价最强）；升序=最早在前"
                        />
                        <SortHeader
                          label="5 日量比"
                          sortKey="amount_ratio"
                          state={limitUpSort}
                          onChange={(next) => { setLimitUpSort(next); setLimitUpPage(1); }}
                          title="当日成交额 ÷ 前 5 个交易日均额"
                        />
                        <SortHeader
                          label="占流通市值"
                          sortKey="amount_to_float"
                          state={limitUpSort}
                          onChange={(next) => { setLimitUpSort(next); setLimitUpPage(1); }}
                          title="成交额 ÷ 流通市值：小盘股 15% 以上说明资金真金白银在换手"
                        />
                        <SortHeader
                          label="成交额"
                          sortKey="amount"
                          state={limitUpSort}
                          onChange={(next) => { setLimitUpSort(next); setLimitUpPage(1); }}
                        />
                        <SortHeader
                          label="封单(亿)"
                          sortKey="seal_amount"
                          state={limitUpSort}
                          onChange={(next) => { setLimitUpSort(next); setLimitUpPage(1); }}
                          title="封单资金（亿元）"
                        />
                        <th>行业</th>
                      </tr>
                    </thead>
                    <tbody>
                      {limitUpPaged.rows.map((row) => {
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
                                  <span>{row.name}</span>{riskBadge(row.code)}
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
                <ListPager
                  page={limitUpPaged.page}
                  pageCount={limitUpPaged.pageCount}
                  total={review.limit_up.length}
                  unit="只"
                  onPageChange={setLimitUpPage}
                />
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
                                      <span className="ml-1 text-[11px] text-muted-foreground">{row.code}</span>{riskBadge(row.code)}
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
                                        <span className="text-[11px] text-muted-foreground">{row.code}</span>{riskBadge(row.code)}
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



          {/* 策略矩阵观察按用户 2026-12-18 口径从每日复盘隐藏：与⑥聚焦池/⑧强势观察/百日新高重复，
              且多数为「质检偏弱」；完整卡片仍在 /personal-strategies 页面，后台优先核查来源不变。 */}

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="slow-climb"
            title="小涨连绵 · 逆势慢牛"
            summary={listSummary(
              data.sections.slow_climb,
              `合并 ${data.sections.slow_climb?.counts?.total ?? 0} 只 · 双重重合 ${
                data.sections.slow_climb?.counts?.both ?? 0
              } · 有业绩 ${data.sections.slow_climb?.counts?.qualified ?? 0}`,
            )}
          >
            <SlowClimbMerged
              section={data.sections.slow_climb}
              asOf={data.as_of}
              day={contextDate}
              risks={riskCodes}
              peerBadges={(code) => <PeerBadges code={code} current="slow_climb" peers={peerSets} />}
            />
          </ReviewSection>

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="stock-news"
            title="个股快讯"
            summary={(() => {
              const stockNews = data.sections.stock_news;
              const events = (stockNews?.collected_events ?? []).filter((event) => !isStStockName(event.name));
              if (events.length > 0) {
                const critical = events.filter((event) => event.event_type === 'risk_critical').length;
                const catalyst = events.filter((event) => event.event_type === 'catalyst').length;
                const extra = [
                  critical ? `重大风险 ${critical}` : '',
                  catalyst ? `利好催化 ${catalyst}` : '',
                ].filter(Boolean).join(' · ');
                return `事件 ${events.length} 条${extra ? ` · ${extra}` : ''} · 市场快讯 ${stockNews?.matched ?? 0} 条`;
              }
              if (stockNews?.status === 'no_watchlist') return '暂无关注对象';
              if (stockNews?.status === 'empty') return `已抓取 ${stockNews?.market_total ?? 0} 条 · 暂无相关`;
              return listSummary(stockNews, `相关 ${stockNews?.matched ?? 0} 条 · 精选 ${stockNews?.items?.length ?? 0} 条`);
            })()}
          >
            <StockEventNews
              section={data.sections.stock_news}
              asOf={data.as_of}
              day={contextDate}
              onUpdated={handleStockNewsUpdated}
            />
            <details className="mt-3 rounded-md border border-border/60">
              <summary className="flex cursor-pointer flex-wrap items-baseline gap-x-2 gap-y-0.5 px-2.5 py-2 text-sm">
                <span className="font-medium">市场快讯</span>
                <span className="text-xs text-muted-foreground">
                  补充：市场新闻里提到关注票的消息（命中 {data.sections.stock_news?.matched ?? 0} 条 · 精选 {data.sections.stock_news?.items?.length ?? 0} 条）
                </span>
              </summary>
              <div className="border-t border-border/50 px-2.5 pb-2.5 pt-2">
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
                    if ((stockNews.merged_into_events ?? 0) > 0) {
                      return (
                        <p className="text-sm text-muted-foreground">
                          今天市场快讯命中 {stockNews.matched ?? 0} 条，全部与同股同日采集事件重复，已并入上方采集事件（{stockNews.merged_note ?? `合并 ${stockNews.merged_into_events} 条`}）。
                        </p>
                      );
                    }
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
                  const newsPaged = paginateRows(filtered, newsPage, NEWS_PAGE_SIZE);
                  const visible = newsPaged.rows;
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
                          {(stockNews.merged_into_events ?? 0) > 0
                            ? `，${stockNews.merged_into_events} 条与同股同日采集事件重复已并入事件`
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
                                setNewsPage(1);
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
                              {(item.codes ?? []).map((code) => <span key={`risk-${code}`}>{riskBadge(code)}</span>)}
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
                      <ListPager
                        page={newsPaged.page}
                        pageCount={newsPaged.pageCount}
                        total={filtered.length}
                        unit="条"
                        onPageChange={setNewsPage}
                      />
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
              </div>
            </details>
          </ReviewSection>

          {/* 龙虎榜不再单独出卡片（2026-11-27 用户口径：只作证据，不当清单）：
              资金证据用于 ⑥ 聚焦池的净买分、⑩ 触发扫描的「×资金」交叉与个股页。 */}

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="hundred-day-high"
            title="百日新高"
            summary={listSummary(data.sections.hundred_day_high,
              `${data.sections.hundred_day_high?.rows?.length ?? 0} 只 · 创近${data.sections.hundred_day_high?.window ?? 80}日新高`)}
          >
            {data.sections.hundred_day_high?.status !== 'ok' ? (
              <p className="text-sm text-muted-foreground">
                {data.sections.hundred_day_high?.reason ?? '还没有当日百日新高快照'}
              </p>
            ) : (() => {
              const hh = data.sections.hundred_day_high;
              const rows = hh?.rows ?? [];
              return (
                <>
                  <p className="text-xs text-muted-foreground">
                    {hh?.as_of ?? '—'} 收盘 · 共 {rows.length} 只创近 {hh?.window ?? 80} 日新高 ·
                    按突破质量分排序（当日快照，不是历史验证样本）
                  </p>
                  {rows.length === 0 ? (
                    <p className="mt-2 text-sm text-muted-foreground">当日没有命中百日新高的股票。</p>
                  ) : (
                    <ul className="mt-2 space-y-2 text-sm">
                      {rows.map((row) => (
                        <li key={row.code} className="border-b border-border/30 pb-2 last:border-0">
                          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                            <Link
                              className="font-medium text-primary hover:underline"
                              to={`/workbench/stock/${row.code}?as_of=${data.as_of}&date=${contextDate}`}
                            >
                              {row.code}
                            </Link>
                            <span className="text-foreground">{row.name}</span>{riskBadge(row.code)}
                            <PeerBadges code={row.code} current="hundred_day_high" peers={peerSets} />
                            {row.industry ? <span className="text-muted-foreground">{row.industry}</span> : null}
                            {row.chart_pattern_summary ? <Badge>{row.chart_pattern_summary}</Badge> : null}
                            {row.theme ? (
                              <span className="rounded bg-elevated px-1 text-[11px] text-muted-foreground">{row.theme}</span>
                            ) : null}
                            <span className="text-xs text-muted-foreground">突破质量 {row.breakout_quality_score ?? '—'}</span>
                            <span className={`text-xs ${changeTone(row.day_pct)}`}>{pct(row.day_pct, 2)}</span>
                            {row.close != null ? <span className="text-xs text-muted-foreground">收 {row.close}</span> : null}
                          </div>
                          <div className="mt-0.5 text-[11px] text-muted-foreground">
                            {[
                              row.market_cap_yi != null ? `市值 ${row.market_cap_yi} 亿` : null,
                              row.window_high != null ? `近${row.new_high_window ?? 80}日高 ${row.window_high}` : null,
                              row.distance_to_new_high_pct != null ? `距高点 ${row.distance_to_new_high_pct.toFixed(1)}%` : null,
                              row.breakout_volume_ratio != null ? `量比 ${row.breakout_volume_ratio.toFixed(2)}` : null,
                              row.previous_hit_count != null ? `此前 ${row.previous_hit_count} 次` : null,
                              row.latest_previous_hit_date ? `上次 ${row.latest_previous_hit_date}` : null,
                            ].filter(Boolean).join(' · ') || '—'}
                          </div>
                          {row.reason ? (
                            <details className="mt-0.5 text-[11px] text-muted-foreground">
                              <summary className="cursor-pointer">为什么在榜（快照理由）</summary>
                              <div className="mt-0.5 break-words">{row.reason}</div>
                            </details>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  )}
                  <p className="mt-2 text-xs text-muted-foreground">
                    {hh?.limitation ?? '百日新高只看价格位置，不等于业绩或买点。'}
                  </p>
                </>
              );
            })()}
          </ReviewSection>

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="focus-pool"
            title="⑥ 聚焦池"
            summary={listSummary(data.sections.focus_pool, `${data.sections.focus_pool?.rows?.length ?? 0} 只 · 热度 / 资金 / 结构`)}
          >
            {(() => {
              const focus = data.sections.focus_pool;
              if (!focus || (focus.status !== 'ok' && focus.status !== 'degraded')) {
                return <p className="text-sm text-muted-foreground">{focus?.reason ?? '还没有聚焦池快照'}</p>;
              }
              const rows = focus.rows ?? [];
              const evidenceLine = (row: WorkbenchFocusRow) => (
                <span className="flex flex-wrap gap-x-2 text-[11px]">
                  {focusEvidenceDims(row).map((dim) => (
                    <span
                      key={`${row.code}-${dim.label}`}
                      className={dim.ok ? 'text-muted-foreground' : 'text-amber-600'}
                      title={dim.title}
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
                  {focus.degraded && focus.degraded.length > 0 ? (
                    <p className="mt-1 text-xs text-amber-600">
                      降级：缺 {focus.degraded.map((dim) => ({ lhb: '龙虎榜', limit_up: '涨停池', structure: '结构指标' }[dim] ?? dim)).join('、')}
                      ，当前排名只反映剩余维度（如注意力），不能当作完整聚焦池。
                    </p>
                  ) : null}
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
                              </Link>{riskBadge(row.code)}
                              <PeerBadges code={row.code} current="focus_pool" peers={peerSets} />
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
                              <th className="py-1" title="结构 30 + 龙虎榜 20 + 人气榜 14 + 飙升榜 14 + 涨停 14 + 主线概念 8，归一化到 100">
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
                                <td>
                                  {row.name}{riskBadge(row.code)}
                                  <PeerBadges code={row.code} current="focus_pool" peers={peerSets} />
                                </td>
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
                    短板：热榜是注意力不是资金；龙虎榜盘后披露只能用于次日；结构按本地复权日线计算，
                    必须「20 日跑赢全市场中位 + 站稳 MA20」同时成立才计 30 分（权重最高），未满足时标出具体缺口
                    （MA20 缺失不当作负分）；缺龙虎榜/涨停池/结构指标时只按剩余维度排序并标「降级」。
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
            id="longterm-pool"
            title="⑦ 长线观察"
            summary={listSummary(data.sections.longterm_pool,
              `长线池 ${data.sections.longterm_pool?.rows?.length ?? 0} 只 · 月度复核`)}
          >
            {data.sections.longterm_pool?.status !== 'ok' ? (
              <>
                <p className="text-sm text-muted-foreground">
                  {data.sections.longterm_pool?.reason ?? '还没有长线池快照'}
                </p>
                <p className="mt-2 text-xs text-muted-foreground">
                  长线池按月复核：业绩连续3期正增长 + ROE≥8% + 股东户数下降 + 慢牛趋势；池子固定{data.sections.longterm_pool?.pool_size ?? 20}只、同行业最多2只，老成员未破硬门槛不因单日排名换股。
                </p>
              </>
            ) : (() => {
              const pool = data.sections.longterm_pool;
              const rows = pool?.rows ?? [];
              const visibleRows = paginateRows(rows, longtermPoolPage, LONGTERM_POOL_PAGE_SIZE).rows;
              return (
                <>
                  <p className="text-xs text-muted-foreground">
                    {pool?.rule_version ?? 'longterm-pool'} · 月度复核（选区日 {pool?.as_of ?? '—'}
                    {pool?.next_review_month ? ` · 下次复核 ${pool.next_review_month}` : ''}）·
                    合格候选 {pool?.qualified_count ?? '—'} 只 · 入池 {rows.length}/{pool?.pool_size ?? 20} 只
                  </p>
                  {(pool?.rule_texts ?? []).length > 0 ? (
                    <details className="mt-1 text-[11px] text-muted-foreground">
                      <summary className="cursor-pointer">选股规则（点击展开）</summary>
                      <ul className="mt-1 list-disc space-y-0.5 pl-4">
                        {(pool?.rule_texts ?? []).map((text) => <li key={text}>{text}</li>)}
                      </ul>
                    </details>
                  ) : null}
                  {pool?.needs_review ? (
                    <p className="mt-1 text-xs text-amber-600">
                      已到新的月度复核窗口，运行 scripts/build_longterm_pool.py --as-of {data.as_of} --force 更新池子。
                    </p>
                  ) : null}
                  {rows.length === 0 ? (
                    <p className="mt-2 text-sm text-muted-foreground">本期没有满足全部硬门槛的股票。</p>
                  ) : (
                    <>
                      <ul className="mt-2 space-y-2 text-sm">
                        {visibleRows.map((row) => {
                          const m = row.metrics ?? {};
                          const live = row.live ?? {};
                          return (
                            <li key={row.code} className="border-b border-border/30 pb-2 last:border-0">
                              <div className="flex items-start gap-3">
                                <div className="min-w-0 flex-1">
                                  <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                                    <span className="text-xs text-muted-foreground">#{row.rank ?? '—'}</span>
                                    <Link
                                      className="font-medium text-primary hover:underline"
                                      to={`/workbench/stock/${row.code}?as_of=${data.as_of}&date=${contextDate}`}
                                    >
                                      {row.code}
                                    </Link>
                                    <span className="text-foreground">{row.name}</span>{riskBadge(row.code)}
                                    {row.industry ? <span className="text-muted-foreground">{row.industry}</span> : null}
                                    <span className="text-xs text-muted-foreground">评分 {row.score ?? '—'}</span>
                                    {row.status === 'new' ? (
                                      <span className="rounded bg-emerald-100 px-1 text-[11px] text-emerald-700">本次新入池</span>
                                    ) : (
                                      <span className="rounded bg-elevated px-1 text-[11px] text-muted-foreground">
                                        在池 {row.months_in_pool ?? 1} 个月
                                      </span>
                                    )}
                                    {(row.tags ?? []).map((tag) => (
                                      <Badge key={`${row.code}-${tag}`}>{tag}</Badge>
                                    ))}
                                    <PeerBadges code={row.code} current="longterm_pool" peers={peerSets} />
                                  </div>
                                  <details className="mt-0.5 text-[11px] text-muted-foreground">
                                    <summary className="cursor-pointer">
                                      净利同比 {pct(m.net_profit_yoy)} · 营收 {pct(m.revenue_yoy)} · ROE{' '}
                                      {m.roe == null ? '—' : `${m.roe.toFixed(1)}%`} · 股东户数 {pct(m.holder_change_pct)} · 12月涨幅{' '}
                                      {pct(m.return_12m_pct)} · 最大回撤{' '}
                                      {m.max_drawdown_250d_pct == null ? '—' : `${m.max_drawdown_250d_pct.toFixed(1)}%`}
                                    </summary>
                                    <div className="mt-0.5 break-words">{row.thesis}</div>
                                    <div className="mt-0.5">
                                      首次入选 {row.first_selected ?? '—'} · 已观察 {row.days_in_pool ?? 1} 天
                                      {live.close != null
                                        ? ` · 最新收盘 ${live.close}${live.day_pct != null ? `（${live.day_pct >= 0 ? '+' : ''}${live.day_pct.toFixed(2)}%）` : ''}`
                                        : ''}
                                      {m.institution_change_pct != null
                                        ? ` · 前十流通机构 ${m.institution_change_pct >= 0 ? '+' : ''}${m.institution_change_pct.toFixed(1)}%（${m.institution_holder_count ?? 0} 家）`
                                        : ''}
                                    </div>
                                  </details>
                                </div>
                                {(row.spark_bars?.length ?? 0) > 1 ? (
                                  <div className="hidden shrink-0 sm:block">
                                    <CandleSparkline bars={row.spark_bars} testId="longterm-pool-candle-spark" />
                                  </div>
                                ) : null}
                              </div>
                            </li>
                          );
                        })}
                      </ul>
                      <ListPager
                        page={paginateRows(rows, longtermPoolPage, LONGTERM_POOL_PAGE_SIZE).page}
                        pageCount={paginateRows(rows, longtermPoolPage, LONGTERM_POOL_PAGE_SIZE).pageCount}
                        total={rows.length}
                        unit="只"
                        onPageChange={setLongtermPoolPage}
                      />
                    </>
                  )}
                  {(pool?.exits ?? []).length > 0 ? (
                    <details className="mt-2 border-t border-border/50 pt-2 text-[11px] text-muted-foreground">
                      <summary className="cursor-pointer">本次退出 {pool?.exits?.length} 只（硬门槛失效）</summary>
                      <ul className="mt-1 space-y-0.5 pl-4">
                        {(pool?.exits ?? []).map((item) => (
                          <li key={item.code}>{item.code} {item.name} — {item.reason}</li>
                        ))}
                      </ul>
                    </details>
                  ) : null}
                  {(pool?.alternatives ?? []).length > 0 ? (
                    <details className="mt-2 text-[11px] text-muted-foreground">
                      <summary className="cursor-pointer">备选 {pool?.alternatives?.length} 只（只有池内退出才递补，不每天换股）</summary>
                      <ul className="mt-1 space-y-0.5 pl-4">
                        {(pool?.alternatives ?? []).map((item) => (
                          <li key={item.code}>{item.code} {item.name} {item.industry} 评分 {item.score}</li>
                        ))}
                      </ul>
                    </details>
                  ) : null}
                  {(pool?.limitations ?? []).length > 0 ? (
                    <div className="mt-2 text-[11px] text-muted-foreground">
                      {(pool?.limitations ?? []).map((text) => <div key={text}>· {text}</div>)}
                    </div>
                  ) : null}
                </>
              );
            })()}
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
                            {row.name ? <span className="ml-1">{row.name}</span> : null}{riskBadge(row.code)}
                            <PeerBadges code={row.code} current="strong_watch" peers={peerSets} />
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
                          <span>{row.name}</span>{riskBadge(row.code)}
                          <PeerBadges code={row.code} current="strong_watch" peers={peerSets} />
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

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="sector-persistence"
            title="持续强板块跟踪"
            defaultOpen={false}
            remember={false}
            summary={
              data.sections.sector_persistence?.status === 'ok'
                ? `持续强 ${(data.sections.sector_persistence?.industries ?? []).filter((row) => row.status === '持续强').length} · 持续活跃概念 ${(data.sections.sector_persistence?.concepts ?? []).filter((row) => row.status === '持续活跃').length} · ${data.sections.sector_persistence?.as_of ?? '—'}`
                : '待生成'
            }
          >
            <SectorPersistence
              section={data.sections.sector_persistence}
              asOf={data.as_of}
            />
          </ReviewSection>

          {/* ⑨ 研究案跟踪入口自 2026-12-14 起从每日复盘隐藏；/workbench/research 页面与后端数据保留，可直接访问。 */}

          <ReviewSection
            day={data.review_as_of ?? data.as_of}
            id="trigger-scan"
            title="⑩ 今日触发扫描"
            summary={listSummary(data.sections.trigger_scan, '超跌 / 急涨回踩 / 横盘 / 走强')}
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
                    const rows = scan?.items?.[name] ?? [];
                    const hitCount = scan?.counts?.[name] ?? rows.length;
                    if (hitCount <= 0 && rows.length === 0) return null;
                    const extreme = name === 'slide_stall' ? scan?.extreme_counts?.slide_stall : null;
                    const text = `${title} ${hitCount}${extreme ? `（极值 ${extreme}）` : ''}`;
                    if (!rows.length) return <span key={name} className="text-muted-foreground" title="当日有命中计数，但名单未保存或已截断">{text}</span>;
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
                  只显示当日有命中的分组；每组每页 {SCAN_PAGE_SIZE} 只。跌速 = 同一区间累计跌幅 ÷ 交易日数；短期急跌榜按当前自高点以来的平均日跌幅排序，今日反弹靠后。都不是反弹概率。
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
                        {riskBadge(item.code)}
                        {` 续强 ${pctRaw(item.chg_pct)} · 净买入 ${item.lhb_net_wan ?? '—'} 万`}
                      </li>
                    ))}
                  </ul>
                ) : null}
                {TRIGGER_GROUPS.map(({ name, title, period, order, decline }) => {
                  const rows = data.sections.trigger_scan?.items?.[name] ?? [];
                  if (rows.length === 0) return null;
                  // 用户口径（2026-11-30）：crash_stall 里反弹失败的默认折叠，
                  // 否则同一只票每天挂着，看不出「已经走坏了」。
                  const expiredRows = name === 'crash_stall' ? rows.filter((row) => row.bounce_state === '失效') : [];
                  const activeRows = expiredRows.length > 0 ? rows.filter((row) => row.bounce_state !== '失效') : rows;
                  const totalPages = Math.max(1, Math.ceil(activeRows.length / SCAN_PAGE_SIZE));
                  const safePage = Math.min(Math.max(1, scanPages[name] ?? 1), totalPages);
                  const visible = activeRows.slice((safePage - 1) * SCAN_PAGE_SIZE, safePage * SCAN_PAGE_SIZE);
                  const hits = data.sections.trigger_scan?.counts?.[name] ?? rows.length;
                  const label = `${title} · ${rows[0].move || name === 'quick_pullback' ? order : '按历史快照原序'}`;
                  const body = (
                    <>
                      <div className="mt-1">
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
                                {riskBadge(item.code)}
                                <span className="shrink-0 rounded bg-elevated px-1 text-[10px] text-muted-foreground">
                                  {boardLabel(item.board)}
                                </span>
                                {item.spark_bars ? <CandleSparkline bars={item.spark_bars} /> : null}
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
                                    {name === 'sharp_drop' && item.drop_pct != null ? (
                                      <>
                                        <strong className={item.drop_pct === 0 ? 'text-foreground' : changeTone(item.drop_pct)}>
                                          {item.drop_pct > 0 ? '+' : ''}{pctRaw(item.drop_pct)}
                                        </strong>
                                        {' / '}{item.peak_age_days ?? item.move.trading_days} 个交易日
                                        {` · 平均日跌幅 ${pctRaw(Math.abs(item.drop_pct) / Math.max(1, item.peak_age_days ?? item.move.trading_days))}/日`}
                                        {item.today_pct != null ? (
                                          <> · 今日 <span className={changeTone(item.today_pct)}>{item.today_pct > 0 ? '+' : ''}{pctRaw(item.today_pct)}</span></>
                                        ) : null}
                                      </>
                                    ) : (
                                      <>
                                        <strong className={item.move.change_pct === 0 ? 'text-foreground' : changeTone(item.move.change_pct)}>
                                          {item.move.change_pct > 0 ? '+' : ''}{pctRaw(item.move.change_pct)}
                                        </strong>
                                        {' / '}{item.move.trading_days} 个交易日
                                        {decline ? ` · 跌速 ${pctRaw(Math.abs(item.move.pct_per_day))}/日` : ''}
                                      </>
                                    )}
                                    {name === 'stall' && item.range_pct != null ? ` · 振幅 ${pctRaw(item.range_pct)}` : ''}
                                    {(name === 'breakout' || name === 'breakout_pending') && item.volume_ratio != null ? ` · 量比 ${item.volume_ratio}` : ''}
                                    <span className="block pl-4 text-muted-foreground">
                                      {name === 'sharp_drop' && item.peak_date
                                        ? `局部高点 → 扫描日：${item.peak_date} 至 ${data.sections.trigger_scan?.as_of ?? item.move.end_date ?? '日期缺失'}`
                                        : `${period}：${item.move.start_date ?? '日期缺失'} 至 ${item.move.end_date ?? '日期缺失'}`}
                                    </span>
                                  </summary>
                                  <div className="pl-4 text-muted-foreground">
                                    {triggerEvidence(item)}
                                  </div>
                                </details>
                              ) : (
                                <p className="ml-8 text-xs text-muted-foreground sm:ml-0">{triggerEvidence(item) || '旧快照未记录区间'}</p>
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
                                {riskBadge(item.code)}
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
                        本页 {visible.length} 只 · 有效 {activeRows.length} 只 · 扫描命中{' '}
                        {hits} 只
                      </p>
                      <ListPager
                        page={safePage}
                        pageCount={totalPages}
                        total={activeRows.length}
                        unit="只"
                        onPageChange={(next) => setScanPages((prev) => ({ ...prev, [name]: next }))}
                      />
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
