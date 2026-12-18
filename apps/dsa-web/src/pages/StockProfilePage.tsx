import type React from 'react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { RefreshCw } from 'lucide-react';
import { AppPage, Badge, Card, InlineAlert, Loading, PageHeader } from '../components/common';
import { StockAiPanel } from '../components/workbench/StockAiPanel';
import { StockKlineChart } from '../components/workbench/StockKlineChart';
import { normalizeKlineBars } from '../utils/kline';
import { TrackReviewActions, TrackReviewFeedback } from '../components/workbench/TrackReviewActions';
import { useTrackReviewActions } from '../hooks/useTrackReviewActions';
import { useWorkbenchBack } from '../hooks/useWorkbenchBack';
import {
  workbenchApi,
  type WorkbenchCardSection,
  type WorkbenchKline,
  type WorkbenchLongtermHypothesis,
  type WorkbenchProfile,
} from '../api/workbench';

const STATUS_TONE: Record<string, 'default' | 'success' | 'warning' | 'danger'> = {
  ok: 'success',
  limited: 'warning',
  pending: 'warning',
  missing: 'danger',
};

const STATUS_LABEL: Record<string, string> = {
  ok: '可用',
  limited: '受限',
  pending: '待补',
  missing: '缺失',
};

const SECTION_TITLES: Record<string, string> = {
  basic: '基本信息',
  valuation: '规模与估值',
  earnings: '业绩',
  holders: '股东户数',
  institution: '机构持股',
  sector: '板块强度',
  price: '价格',
};

/** 跟踪状态 / 周期 / 层级 / 事件类型：页面上不直接暴露内部枚举。 */
const TRACK_STATUS_LABEL: Record<string, string> = {
  pending: '待确认',
  tracking: '跟踪中',
  quiescent: '已降频',
  closed: '已结束',
  invalid: '已失效',
};
const HORIZON_LABEL: Record<string, string> = { long: '长线', short: '短线' };
const LAYER_LABEL: Record<string, string> = { longterm: '长线', review: '复盘', hotspot: '热点' };
const EVENT_LABEL: Record<string, string> = {
  created: '建案',
  evidence: '新增证据',
  review: '人工复核',
  revert: '撤销',
  observe: '跨日观察',
  evidence_fingerprint: '披露指纹',
};
const SOURCE_LABEL: Record<string, string> = {
  manual: '人工',
  auto_screen: '系统筛选',
  kline_signal_snapshot: 'K 线信号',
  evidence_fingerprint: '披露指纹',
};

const labelOf = (map: Record<string, string>, key?: string | null) => (key ? map[key] ?? key : '');

/** 「长线｜长线」重复时不拼第二段：只有周期与层级不同才显示层级。 */
function trackScopeLabel(track: { horizon: string; business_layer: string }): string {
  const horizon = labelOf(HORIZON_LABEL, track.horizon);
  const layer = labelOf(LAYER_LABEL, track.business_layer);
  return layer && layer !== horizon ? `${horizon}｜${layer}` : horizon;
}

type FieldKind = 'text' | 'num' | 'ratio' | 'pct' | 'yiYi' | 'yi' | 'yuan' | 'share';
type FieldMeta = { label: string; kind: FieldKind; hint?: string };

/**
 * 字段 → 中文名 + 单位。单位以 `profile_card_service` 的实际换算为准，不靠猜：
 * - `market_cap` / `float_cap` 是 Tushare `total_mv`/`circ_mv`（万元）÷1e4 → **亿元**
 * - `turnover` 是 `turnover_rate` 原值 → **%**
 * - 同比 / 占比 / ROE / 毛利率都是百分数原值
 * - 户数、股数、市值（元）按量级换算展示
 */
const FIELD_META: Record<string, FieldMeta> = {
  code: { label: '代码', kind: 'text' },
  name: { label: '名称', kind: 'text' },
  market: { label: '市场', kind: 'text' },
  industry: { label: '行业', kind: 'text' },
  board: { label: '行业分组', kind: 'text' },
  area: { label: '地区', kind: 'text' },
  list_date: { label: '上市日', kind: 'text' },
  concepts: { label: '概念板块', kind: 'text', hint: '来源未接入' },
  market_cap: { label: '总市值', kind: 'yiYi', hint: '亿元' },
  float_cap: { label: '流通市值', kind: 'yiYi', hint: '亿元' },
  pe_ttm: { label: 'PE（TTM）', kind: 'ratio' },
  pb: { label: 'PB', kind: 'ratio' },
  turnover: { label: '换手率', kind: 'pct' },
  close: { label: '收盘价', kind: 'yuan', hint: '元' },
  revenue_yoy: { label: '营收同比', kind: 'pct' },
  profit_yoy: { label: '净利同比', kind: 'pct' },
  roe: { label: 'ROE', kind: 'pct' },
  gross_margin: { label: '毛利率', kind: 'pct' },
  ocf_ps: { label: '每股经营现金流', kind: 'yuan', hint: '元' },
  holders: { label: '股东户数', kind: 'num', hint: '户' },
  prev_holders: { label: '上期股东户数', kind: 'num', hint: '户' },
  chg_pct: { label: '户数变化', kind: 'pct' },
  holders_percentile: { label: '户数分位', kind: 'num', hint: '分位 0–100，越低越集中' },
  drop_periods: { label: '连降期数', kind: 'num', hint: '期' },
  avg_holder_value: { label: '户均持股市值', kind: 'yi', hint: '元' },
  total_share: { label: '总股本', kind: 'share' },
  fund_count: { label: '基金家数', kind: 'num', hint: '家' },
  private_fund_count: { label: '私募家数', kind: 'num', hint: '家' },
  social_security_count: { label: '社保家数', kind: 'num', hint: '家' },
  qfii_count: { label: 'QFII 家数', kind: 'num', hint: '家' },
  insurance_count: { label: '保险家数', kind: 'num', hint: '家' },
  broker_count: { label: '券商家数', kind: 'num', hint: '家' },
  inst_share: { label: '机构持股', kind: 'share' },
  inst_ratio: { label: '机构持股占比', kind: 'pct' },
  inst_chg_pct: { label: '机构持股变动', kind: 'pct' },
  holder_rows: { label: '股东行数', kind: 'num', hint: '行' },
  industry_pct: { label: '行业涨幅', kind: 'pct' },
  peer_count: { label: '同行业家数', kind: 'num', hint: '只' },
};

function formatByKind(value: number, kind: FieldKind): string {
  switch (kind) {
    case 'pct':
      return `${value.toFixed(2)}%`;
    case 'ratio':
      return value.toFixed(2);
    case 'yuan':
      return `${value.toFixed(2)} 元`;
    case 'num':
      return Math.round(value).toLocaleString('zh-CN');
    case 'yi':
      return value >= 1e8 ? `${(value / 1e8).toFixed(2)} 亿元` : `${(value / 1e4).toFixed(1)} 万元`;
    case 'share':
      return `${(value / 1e8).toFixed(2)} 亿股`;
    case 'yiYi':
      return `${value.toFixed(2)} 亿元`;
    default:
      return String(value);
  }
}

function renderValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'number') return Number.isInteger(value) ? String(value) : value.toFixed(4).replace(/0+$/, '').replace(/\.$/, '');
  if (typeof value === 'boolean') return value ? '是' : '否';
  return String(value);
}

/** 按字段元数据渲染：有中文名就用中文名，有单位就带单位，未知字段仍显示原键（不隐藏）。 */
function renderField(key: string, value: unknown): { label: string; text: string } {
  const meta = FIELD_META[key];
  if (!meta) return { label: key, text: renderValue(value) };
  if (typeof value === 'number') return { label: meta.label, text: formatByKind(value, meta.kind) };
  return { label: meta.label, text: renderValue(value) };
}

function SectionBlock({ name, section }: { name: string; section: WorkbenchCardSection }) {
  const entries = Object.entries(section.data ?? {});
  return (
    <div className="rounded-lg border border-border p-3">
      <div className="flex items-center gap-2">
        <span className="font-medium">{SECTION_TITLES[name] ?? name}</span>
        <Badge variant={STATUS_TONE[section.status] ?? 'default'}>{STATUS_LABEL[section.status] ?? section.status}</Badge>
        {section.report_period ? <span className="text-xs text-muted-foreground">报告期 {section.report_period}</span> : null}
        {section.holder_asof ? <span className="text-xs text-muted-foreground">截至 {section.holder_asof}</span> : null}
      </div>
      {entries.length > 0 ? (
        <dl className="mt-2 grid gap-x-6 gap-y-1 text-sm md:grid-cols-3">
          {entries.map(([key, value]) => {
            const field = renderField(key, value);
            const meta = FIELD_META[key];
            return (
              <div key={key} className="flex justify-between gap-2 md:block" title={meta?.hint ?? undefined}>
                <dt className="text-xs text-muted-foreground">{field.label}</dt>
                <dd>{field.text}</dd>
              </div>
            );
          })}
        </dl>
      ) : null}
      {section.reason ? <p className="mt-2 text-xs text-amber-600">{section.reason}</p> : null}
      {section.available_rule && section.available_rule !== 'ann_date' ? (
        <p className="mt-1 text-xs text-muted-foreground">可获取判定：{section.available_rule}</p>
      ) : null}
    </div>
  );
}

const SECTION_ORDER = ['basic', 'valuation', 'earnings', 'holders', 'institution', 'sector', 'price'];
const PERIOD_OPTIONS = [
  { value: 'daily', label: '日线' },
  { value: 'weekly', label: '周线' },
  { value: 'monthly', label: '月线' },
] as const;
const KLINE_LIMIT_OPTIONS = [
  { value: 60, label: '近 60 交易日' },
  { value: 120, label: '近 120 交易日' },
  { value: 250, label: '近 250 交易日' },
  { value: 500, label: '近 500 交易日' },
];
const KEY_METRIC_KEYS = ['market_cap', 'pe_ttm', 'pb', 'roe', 'revenue_yoy', 'profit_yoy', 'turnover'];

function collectProfileFields(sections: Record<string, WorkbenchCardSection>): Record<string, unknown> {
  const merged: Record<string, unknown> = {};
  Object.values(sections).forEach((section) => {
    Object.entries(section.data ?? {}).forEach(([key, value]) => {
      if (value !== null && value !== undefined && merged[key] === undefined) {
        merged[key] = value;
      }
    });
  });
  return merged;
}

function formatQuotePrice(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(2) : '—';
}

function formatQuoteVolume(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  if (value >= 1e8) return `${(value / 1e8).toFixed(2)} 亿`;
  if (value >= 1e4) return `${(value / 1e4).toFixed(2)} 万`;
  return Math.round(value).toLocaleString('zh-CN');
}

/** 建长线跟踪：长线区（首页 ⑦）的建案入口，写入 horizon=long 的跟踪记录。 */function LongtermTrackForm({
  code,
  options,
  defaultReviewDays,
  onCreated,
}: {
  code: string;
  options: WorkbenchLongtermHypothesis[];
  defaultReviewDays: number;
  onCreated: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [hypothesisKey, setHypothesisKey] = useState(options[0]?.key ?? '');
  const [hypothesis, setHypothesis] = useState('');
  const [invalidation, setInvalidation] = useState('');
  const [reviewDays, setReviewDays] = useState(defaultReviewDays);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const selected = options.find((item) => item.key === hypothesisKey);

  const submit = async () => {
    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const result = await workbenchApi.createLongtermTrack({
        code,
        hypothesis_key: hypothesisKey,
        ...(hypothesis.trim() ? { hypothesis: hypothesis.trim() } : {}),
        ...(invalidation.trim() ? { invalidation: invalidation.trim() } : {}),
        review_days: reviewDays,
      });
      const next = result.track.next_review_at?.slice(0, 10) ?? '—';
      setNotice(
        result.status === 'created'
          ? `已建长线跟踪：${result.track.hypothesis_key}，下次复核 ${next}。首页 ⑦ 会显示这条，有新披露才会标记。`
          : `${result.reason || '已存在同一条长线跟踪'}（下次复核 ${next}）`,
      );
      setOpen(false);
      setHypothesis('');
      setInvalidation('');
      onCreated();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setSubmitting(false);
    }
  };

  if (options.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        没有可用的长线假设分类：`config/longterm_hypotheses.json` 未配置或读取失败，先补配置再建案。
      </p>
    );
  }

  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        长线跟踪按季度复核（默认 {defaultReviewDays} 天），建成后出现在首页 ⑦；只有报告期 / 公告日变化才会标「有新披露」，
        没变化就保留最近核验日期。
      </p>
      {notice ? <InlineAlert variant="success" title="已处理" message={notice} /> : null}
      {error ? <InlineAlert variant="danger" title="建案失败" message={error} /> : null}
      {!open ? (
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="inline-flex items-center gap-1 rounded-md border border-input px-2 py-1 text-sm hover:bg-accent"
        >
          + 建长线跟踪
        </button>
      ) : (
        <div className="space-y-2 rounded-lg border border-border p-3">
          <label className="block text-xs text-muted-foreground">
            假设分类
            <select
              value={hypothesisKey}
              onChange={(event) => setHypothesisKey(event.target.value)}
              className="mt-1 w-full rounded-md border border-input bg-background px-2 py-1 text-sm text-foreground"
            >
              {options.map((item) => (
                <option key={item.key} value={item.key}>
                  {item.label}（{item.key}）
                </option>
              ))}
            </select>
            {selected?.hint ? <span className="mt-1 block text-[11px]">{selected.hint}</span> : null}
          </label>
          <label className="block text-xs text-muted-foreground">
            假设（留空用分类说明）
            <textarea
              value={hypothesis}
              onChange={(event) => setHypothesis(event.target.value)}
              rows={2}
              placeholder={selected?.hint ?? ''}
              className="mt-1 w-full rounded-md border border-input bg-background px-2 py-1 text-sm text-foreground"
            />
          </label>
          <label className="block text-xs text-muted-foreground">
            失效条件
            <input
              value={invalidation}
              onChange={(event) => setInvalidation(event.target.value)}
              placeholder="例如：净利同比再次转负 / 跌破 20 月线"
              className="mt-1 w-full rounded-md border border-input bg-background px-2 py-1 text-sm text-foreground"
            />
          </label>
          <label className="block text-xs text-muted-foreground">
            复核间隔（天）
            <input
              type="number"
              min={1}
              max={365}
              value={reviewDays}
              onChange={(event) => setReviewDays(Number(event.target.value) || defaultReviewDays)}
              className="mt-1 w-24 rounded-md border border-input bg-background px-2 py-1 text-sm text-foreground"
            />
          </label>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => void submit()}
              disabled={submitting}
              className="rounded-md border border-primary px-3 py-1 text-sm text-primary disabled:opacity-50"
            >
              {submitting ? '提交中…' : '确认建案'}
            </button>
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                setError(null);
              }}
              className="rounded-md border border-input px-3 py-1 text-sm hover:bg-accent"
            >
              取消
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export const StockProfilePage: React.FC = () => {
  const { code = '' } = useParams();
  const [searchParams] = useSearchParams();
  const goBack = useWorkbenchBack();
  const asOf = searchParams.get('as_of') ?? undefined;
  const returnDate = searchParams.get('date') ?? asOf;
  const [profile, setProfile] = useState<WorkbenchProfile | null>(null);
  const [kline, setKline] = useState<WorkbenchKline | null>(null);
  const [period, setPeriod] = useState<'daily' | 'weekly' | 'monthly'>('daily');
  const [limit, setLimit] = useState(250);
  const [activeSection, setActiveSection] = useState('basic');
  const [loadingProfile, setLoadingProfile] = useState(true);
  const [loadingKline, setLoadingKline] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [klineError, setKlineError] = useState<string | null>(null);
  const [hypotheses, setHypotheses] = useState<WorkbenchLongtermHypothesis[]>([]);
  const [defaultReviewDays, setDefaultReviewDays] = useState(90);

  const loadProfile = useCallback(async () => {
    setLoadingProfile(true);
    setError(null);
    try {
      setProfile(await workbenchApi.getProfile(code, asOf));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setLoadingProfile(false);
    }
  }, [code, asOf]);

  const loadKline = useCallback(async () => {
    setLoadingKline(true);
    setKlineError(null);
    try {
      setKline(await workbenchApi.getKline(code, period, limit, asOf));
    } catch (exc) {
      setKlineError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setLoadingKline(false);
    }
  }, [code, period, limit, asOf]);

  const reload = useCallback(async () => {
    await Promise.all([loadProfile(), loadKline()]);
  }, [loadProfile, loadKline]);

  useEffect(() => {
    void loadProfile();
  }, [loadProfile]);

  useEffect(() => {
    void loadKline();
  }, [loadKline]);

  useEffect(() => {
    let alive = true;
    workbenchApi
      .getLongtermHypotheses()
      .then((result) => {
        if (!alive) return;
        setHypotheses(result.items ?? []);
        if (result.default_review_days) setDefaultReviewDays(result.default_review_days);
      })
      .catch(() => {
        if (alive) setHypotheses([]);
      });
    return () => {
      alive = false;
    };
  }, []);

  const basic = profile?.sections.basic?.data as { name?: string; industry?: string } | undefined;
  const trackActions = useTrackReviewActions(() => reload());

  const normalizedBars = useMemo(() => normalizeKlineBars(kline?.bars ?? []), [kline]);
  const quote = useMemo(() => {
    if (normalizedBars.length === 0) return null;
    const last = normalizedBars[normalizedBars.length - 1];
    const previous = normalizedBars.length > 1 ? normalizedBars[normalizedBars.length - 2] : null;
    const changePct = previous && previous.close !== 0 ? ((last.close - previous.close) / previous.close) * 100 : null;
    return { bar: last, prevClose: previous?.close ?? null, changePct };
  }, [normalizedBars]);
  const changePct = quote?.changePct ?? null;
  const changeTone = changePct === null || Math.abs(changePct) < 1e-9
    ? 'text-muted-foreground'
    : changePct > 0
      ? 'text-rose-500'
      : 'text-emerald-500';

  const detailRows = useMemo(
    () => normalizedBars
      .map((bar, index) => {
        const previous = index > 0 ? normalizedBars[index - 1].close : null;
        return {
          ...bar,
          changePct: previous && previous !== 0 ? ((bar.close - previous) / previous) * 100 : null,
        };
      })
      .slice(-60)
      .reverse(),
    [normalizedBars],
  );

  const availableSections = useMemo(() => {
    if (!profile) return [];
    const known = SECTION_ORDER.filter((name) => profile.sections[name]);
    const extra = Object.keys(profile.sections).filter((name) => !SECTION_ORDER.includes(name));
    return [...known, ...extra];
  }, [profile]);

  const effectiveSection = profile?.sections[activeSection] ? activeSection : availableSections[0];
  const activeSectionData = effectiveSection ? profile?.sections[effectiveSection] : undefined;

  const keyMetrics = useMemo(() => {
    if (!profile) return [];
    const fields = collectProfileFields(profile.sections);
    return KEY_METRIC_KEYS.flatMap((key) => {
      const value = fields[key];
      if (value === null || value === undefined || value === '') return [];
      const rendered = renderField(key, value);
      return [{ key, label: rendered.label, text: rendered.text, hint: FIELD_META[key]?.hint }];
    });
  }, [profile]);

  return (
    <AppPage>
      <PageHeader
        title={`${code} ${basic?.name ?? ''}`}
        description={`${basic?.industry ? `行业：${basic.industry}｜` : ''}${asOf ? `截至 ${asOf}｜` : ''}行情、资料与 AI 分析`}
        actions={
          <div className="flex items-center gap-2">
            <Link
              to={`/workbench${returnDate ? `?date=${returnDate}` : ''}`}
              onClick={goBack}
              className="inline-flex items-center gap-1 rounded-md border border-input px-2 py-1 text-sm hover:bg-accent"
            >
              ← 返回工作台
            </Link>
            <button
              type="button"
              onClick={() => void reload()}
              className="inline-flex items-center gap-1 rounded-md border border-input px-2 py-1 text-sm hover:bg-accent"
            >
              <RefreshCw className="h-3.5 w-3.5" /> 刷新
            </button>
          </div>
        }
      />

      {loadingProfile && !profile ? <Loading /> : null}
      {error ? <InlineAlert variant="danger" title="加载失败" message={error} /> : null}

      {profile || normalizedBars.length > 0 ? (
        <div className="space-y-4">
          <Card padding="sm">
            <div className="flex flex-wrap items-end justify-between gap-4">
              <div>
                <div className="flex flex-wrap items-baseline gap-3">
                  <span className="text-3xl font-semibold tabular-nums text-foreground">
                    {quote ? formatQuotePrice(quote.bar.close) : '—'}
                  </span>
                  {changePct !== null ? (
                    <span className={`text-sm font-medium tabular-nums ${changeTone}`}>
                      {`${changePct > 0 ? '+' : ''}${changePct.toFixed(2)}%`}
                      {quote?.prevClose !== null && quote?.prevClose !== undefined ? (
                        <span className="ml-1 text-xs font-normal text-muted-foreground">
                          较上期 {formatQuotePrice(quote.prevClose)}
                        </span>
                      ) : null}
                    </span>
                  ) : null}
                </div>
                <p className="mt-1 text-xs text-muted-foreground">
                  {quote ? (
                    <>
                      {quote.bar.date} · 开 {formatQuotePrice(quote.bar.open)} · 高 {formatQuotePrice(quote.bar.high)} · 低 {formatQuotePrice(quote.bar.low)} · 量 {formatQuoteVolume(quote.bar.volume)}
                    </>
                  ) : '暂无行情数据'}
                  {basic?.industry ? ` · ${basic.industry}` : ''}
                </p>
              </div>
              {keyMetrics.length > 0 ? (
                <dl className="grid grid-cols-2 gap-x-5 gap-y-2 text-sm sm:grid-cols-3 lg:grid-cols-4">
                  {keyMetrics.map((metric) => (
                    <div key={metric.key} title={metric.hint}>
                      <dt className="text-[11px] text-muted-foreground">{metric.label}</dt>
                      <dd className="mt-0.5 font-medium tabular-nums text-foreground">{metric.text}</dd>
                    </div>
                  ))}
                </dl>
              ) : null}
            </div>
          </Card>

          <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
            <Card className="min-w-0">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="text-base font-semibold text-foreground">K 线走势</h3>
                  <p className="mt-0.5 text-xs text-muted-foreground">复权：{kline?.adjusted ?? '—'} · 成交量与均线</p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="inline-flex items-center rounded-md border border-border p-0.5">
                    {PERIOD_OPTIONS.map((option) => (
                      <button
                        key={option.value}
                        type="button"
                        onClick={() => setPeriod(option.value)}
                        className={`rounded px-2.5 py-1 text-xs transition-colors ${period === option.value ? 'bg-primary/10 font-medium text-primary' : 'text-muted-foreground hover:bg-accent hover:text-foreground'}`}
                      >
                        {option.label}
                      </button>
                    ))}
                  </div>
                  <select
                    aria-label="K 线区间"
                    value={limit}
                    onChange={(event) => setLimit(Number(event.target.value))}
                    className="rounded-md border border-input bg-background px-2 py-1 text-xs text-foreground"
                  >
                    {KLINE_LIMIT_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>{option.label}</option>
                    ))}
                  </select>
                </div>
              </div>

              {klineError ? (
                <div className="mt-3">
                  <InlineAlert variant="warning" title="K 线加载失败" message={klineError} />
                </div>
              ) : null}

              <div className="mt-3">
                <StockKlineChart bars={kline?.bars ?? []} period={period} loading={loadingKline} />
              </div>

              {kline?.limitation ? (
                <p className="mt-2 text-[11px] leading-4 text-muted-foreground">{kline.limitation}</p>
              ) : null}

              {detailRows.length > 0 ? (
                <details className="mt-3 text-xs text-muted-foreground">
                  <summary className="cursor-pointer select-none hover:text-foreground">
                    行情数据明细（最近 {detailRows.length} 条）
                  </summary>
                  <div className="mt-2 max-h-64 overflow-auto rounded-md border border-border/60">
                    <table className="w-full text-left text-xs">
                      <thead className="sticky top-0 bg-background text-muted-foreground">
                        <tr>
                          <th className="px-2 py-1.5">日期</th>
                          <th className="px-2 py-1.5 text-right">开</th>
                          <th className="px-2 py-1.5 text-right">高</th>
                          <th className="px-2 py-1.5 text-right">低</th>
                          <th className="px-2 py-1.5 text-right">收</th>
                          <th className="px-2 py-1.5 text-right">涨跌</th>
                          <th className="px-2 py-1.5 text-right">成交量</th>
                        </tr>
                      </thead>
                      <tbody>
                        {detailRows.map((bar) => (
                          <tr key={bar.date} className="border-t border-border/50">
                            <td className="px-2 py-1">{bar.date}</td>
                            <td className="px-2 py-1 text-right tabular-nums">{formatQuotePrice(bar.open)}</td>
                            <td className="px-2 py-1 text-right tabular-nums">{formatQuotePrice(bar.high)}</td>
                            <td className="px-2 py-1 text-right tabular-nums">{formatQuotePrice(bar.low)}</td>
                            <td className="px-2 py-1 text-right tabular-nums">{formatQuotePrice(bar.close)}</td>
                            <td className={`px-2 py-1 text-right tabular-nums ${bar.changePct === null ? 'text-muted-foreground' : bar.changePct > 0 ? 'text-rose-500' : bar.changePct < 0 ? 'text-emerald-500' : 'text-muted-foreground'}`}>
                              {bar.changePct === null ? '—' : `${bar.changePct > 0 ? '+' : ''}${bar.changePct.toFixed(2)}%`}
                            </td>
                            <td className="px-2 py-1 text-right tabular-nums">{formatQuoteVolume(bar.volume)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </details>
              ) : null}
            </Card>

            <div className="xl:sticky xl:top-4">
              <StockAiPanel key={code} code={code} stockName={basic?.name} />
            </div>
          </div>

          {profile ? (
            <>
              <Card>
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <h3 className="text-base font-semibold text-foreground">个股资料</h3>
                    <p className="mt-0.5 text-xs text-muted-foreground">固定信息卡 · 截至 {profile.as_of}</p>
                  </div>
                </div>
                {availableSections.length > 0 ? (
                  <div className="mt-3 flex flex-wrap gap-1.5 border-b border-border/60 pb-2">
                    {availableSections.map((name) => (
                      <button
                        key={name}
                        type="button"
                        onClick={() => setActiveSection(name)}
                        className={`rounded-md px-2.5 py-1 text-xs transition-colors ${effectiveSection === name ? 'bg-primary/10 font-medium text-primary' : 'text-muted-foreground hover:bg-accent hover:text-foreground'}`}
                      >
                        {SECTION_TITLES[name] ?? name}
                        {profile.sections[name]?.status ? (
                          <span className="ml-1 opacity-70">
                            {STATUS_LABEL[profile.sections[name].status] ?? profile.sections[name].status}
                          </span>
                        ) : null}
                      </button>
                    ))}
                  </div>
                ) : null}
                <div className="mt-3">
                  {effectiveSection && activeSectionData ? (
                    <SectionBlock name={effectiveSection} section={activeSectionData} />
                  ) : null}
                </div>
                {profile.limitations.length > 0 ? (
                  <details className="mt-3 text-xs text-muted-foreground">
                    <summary className="cursor-pointer select-none hover:text-foreground">
                      口径与限制（{profile.limitations.length}）
                    </summary>
                    <ul className="mt-2 list-disc space-y-0.5 pl-5">
                      {profile.limitations.map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  </details>
                ) : null}
              </Card>

              <div className="grid items-start gap-4 lg:grid-cols-2">
                <Card title="长线跟踪（horizon=long）">
                  <LongtermTrackForm
                    code={code}
                    options={hypotheses}
                    defaultReviewDays={defaultReviewDays}
                    onCreated={() => void reload()}
                  />
                </Card>

                <Card title={`研究过程（${profile.tracks.length} 条假设）`}>
                  <TrackReviewFeedback actions={trackActions} />
                  {profile.tracks.length === 0 ? (
                    <p className="text-sm text-muted-foreground">该票还没有跟踪记录；方法发现后会自动建跟踪。</p>
                  ) : (
                    <ul className="space-y-3">
                      {profile.tracks.map((track) => (
                        <li key={track.track_id} className="rounded-lg border border-border p-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant={track.status === 'tracking' ? 'success' : 'default'}>
                              {labelOf(TRACK_STATUS_LABEL, track.status)}
                            </Badge>
                            <span className="text-sm font-medium">{track.hypothesis_key}</span>
                            <span className="text-xs text-muted-foreground">
                              {trackScopeLabel(track)}
                            </span>
                            {track.next_review_at ? <span className="text-xs text-muted-foreground">复核 {track.next_review_at.slice(0, 10)}</span> : null}
                          </div>
                          {track.hypothesis ? <p className="mt-1 text-sm">{track.hypothesis}</p> : null}
                          {track.invalidation ? <p className="mt-1 text-xs text-rose-600">失效条件：{track.invalidation}</p> : null}
                          {['pending', 'tracking', 'quiescent'].includes(track.status) ? (
                            <div className="mt-2">
                              <TrackReviewActions
                                track={{
                                  track_id: track.track_id,
                                  hypothesis_key: track.hypothesis_key,
                                  status: track.status,
                                  revision: track.revision,
                                }}
                                actions={trackActions}
                              />
                            </div>
                          ) : null}
                          <ol className="mt-2 space-y-0.5 text-xs text-muted-foreground">
                            {track.events.map((event, index) => (
                              <li key={`${track.track_id}-${index}`}>
                                {event.observed_at?.slice(0, 19).replace('T', ' ') ?? '—'}{' '}
                                {labelOf(EVENT_LABEL, event.event_type)}
                                {event.source_type ? `（${labelOf(SOURCE_LABEL, event.source_type)}）` : ''}
                                {event.summary ? `｜${event.summary}` : ''}
                              </li>
                            ))}
                          </ol>
                        </li>
                      ))}
                    </ul>
                  )}
                </Card>
              </div>
            </>
          ) : null}
        </div>
      ) : null}
    </AppPage>
  );
};

export default StockProfilePage;
