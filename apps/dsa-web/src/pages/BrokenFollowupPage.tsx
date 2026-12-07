import type React from 'react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { CalendarDays, RefreshCw } from 'lucide-react';
import { AppPage, Badge, Card, Loading, PageHeader, Tooltip } from '../components/common';
import {
  workbenchApi,
  type WorkbenchBrokenFollowup,
  type WorkbenchFollowupRow,
  type WorkbenchTrackProgress,
} from '../api/workbench';
import { useWorkbenchBack } from '../hooks/useWorkbenchBack';

// 逐日走势展示的列数（与后端观察窗口 OBSERVE_WINDOW_DAYS 对应）
const DAY_COLUMNS = 5;
const LOOKBACK_OPTIONS = [5, 10, 15, 20];
const DEFAULT_LOOKBACK = 10;

function money(value?: number | null): string {
  if (value === null || value === undefined) return '—';
  const yi = value / 1e8;
  if (Math.abs(yi) >= 1) return `${yi >= 0 ? '+' : ''}${yi.toFixed(2)}亿`;
  return `${(value / 1e4).toFixed(0)}万`;
}

// 成交额无方向，不加正负号（money() 是资金流用的，会带 +/-）
function amountText(value?: number | null): string {
  if (value === null || value === undefined) return '—';
  const yi = value / 1e8;
  return Math.abs(yi) >= 1 ? `${yi.toFixed(2)}亿` : `${(value / 1e4).toFixed(0)}万`;
}

function pct(value?: number | null, digits = 1): string {
  if (value === null || value === undefined) return '—';
  return `${(value * 100).toFixed(digits)}%`;
}

function retClass(value?: number | null): string {
  if (value === null || value === undefined) return 'text-muted-foreground';
  return value >= 0 ? 'text-rose-600' : 'text-emerald-600';
}

const TRACK_BADGE: Record<string, { label: string; variant: 'default' | 'success' | 'warning' | 'danger' }> = {
  pending: { label: '待观察', variant: 'default' },
  watching: { label: '观察中', variant: 'warning' },
  triggered: { label: '已触发', variant: 'success' },
  expired: { label: '不再观察', variant: 'default' },
  no_data: { label: '数据缺失', variant: 'danger' },
};

const TrackStatus: React.FC<{ track?: WorkbenchTrackProgress }> = ({ track }) => {
  if (!track) return <span className="text-muted-foreground">—</span>;
  const badge = TRACK_BADGE[track.status] ?? { label: track.status, variant: 'default' as const };
  return (
    <Tooltip content={track.reason}>
      <Badge variant={badge.variant}>
        {badge.label}
        {track.status === 'watching' ? `（剩 ${track.days_left} 日）` : ''}
      </Badge>
    </Tooltip>
  );
};

const DayCells: React.FC<{ row: WorkbenchFollowupRow }> = ({ row }) => (
  <>
    {Array.from({ length: DAY_COLUMNS }).map((_, index) => {
      const point = row.followup.series?.[index];
      return (
        <td
          key={`day-${index}`}
          className={retClass(point?.day_ret)}
          title={
            point
              ? `${point.date} 单日 ${pct(point.day_ret, 2)}，相对炸板日收盘累计 ${pct(point.cum_ret, 2)}`
              : '还没有第 ' + (index + 1) + ' 个交易日'
          }
        >
          {point ? pct(point.day_ret) : '—'}
        </td>
      );
    })}
  </>
);

const FollowupTable: React.FC<{
  asOf: string;
  rows: WorkbenchFollowupRow[];
  showExpired: boolean;
}> = ({ asOf, rows, showExpired }) => {
  const visible = showExpired ? rows : rows.filter((row) => !row.followup.track?.expired);
  // 同组所有票共用同一批交易日，表头直接标出每个 T+n 对应的日期
  const seriesDates = rows.find((row) => (row.followup.series ?? []).length > 0)?.followup.series ?? [];
  if (visible.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">
        {rows.length > 0 ? `这组 ${rows.length} 只都已到期（不再观察），可勾选上方「显示已到期」查看。` : '没有记录。'}
      </p>
    );
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[1560px] text-left text-xs">
        <thead className="text-muted-foreground">
          <tr>
            <th className="py-1">代码</th>
            <th>名称</th>
            <th title="模型分数：量比权重最大，用于排序，不是买入信号">分数</th>
            {Array.from({ length: DAY_COLUMNS }).map((_, index) => (
              <th key={`head-day-${index}`} title="相对前一交易日收盘的单日涨跌，不是累计">
                T+{index + 1}
                <span className="ml-1 text-[10px] font-normal">
                  {seriesDates[index]?.date?.slice(5) ?? ''}
                </span>
              </th>
            ))}
            <th title="相对炸板日收盘的累计涨跌">至今（累计）</th>
            <th title="观察窗口内有没有出现过像样反弹">状态</th>
            <th title="近 10 个交易日触板天数（封板 + 炸板，同日只算 1 次）">试盘10</th>
            <th title="炸板日该行业封板家数；≥7 只属板块过热">板块涨停</th>
            <th title="当日成交额 ÷ 前 20 个交易日均额">量比</th>
            <th title="首次跌破涨停价后 5 分钟成交额占全天比例">炸板瞬间5m</th>
            <th title="开板后超大单 + 大单净买卖额（仅当日有逐笔方向）">炸板后大单净</th>
            <th>炸板次数</th>
            <th>成交额</th>
            <th>换手</th>
            <th title="东财资金流：主力净额（超大单 + 大单）">主力</th>
            <th>大单</th>
            <th>小单</th>
            <th>判定</th>
          </tr>
        </thead>
        <tbody>
          {visible.map((row) => (
            <tr
              key={`${row.break_date}-${row.code}`}
              className={`border-t border-border/50 ${row.followup.track?.expired ? 'opacity-60' : ''}`}
            >
              <td className="py-1">
                <Link
                  className="text-primary hover:underline"
                  to={`/workbench/stock/${row.code}?as_of=${asOf}`}
                >
                  {row.code}
                </Link>
              </td>
              <td>
                <span className="inline-flex flex-wrap items-center gap-1">
                  <span>{row.name ?? '—'}</span>
                  {row.reseal?.sealed_again ? (
                    <span
                      className={`rounded px-1 text-[10px] ${
                        row.reseal.within_window
                          ? 'bg-amber-100 text-amber-700'
                          : 'bg-elevated text-muted-foreground'
                      }`}
                      title={`炸板后 ${row.reseal.days_after ?? '—'} 个交易日再次收盘涨停（${row.reseal.first_date ?? '—'}${
                        (row.reseal.times ?? 1) > 1 ? `，共 ${row.reseal.times} 次` : ''
                      }）`}
                    >
                      {row.reseal.days_after ?? '—'} 日后涨停
                    </span>
                  ) : null}
                </span>
              </td>
              <td title={(row.score_reasons ?? []).join('；')}>
                {row.grade === '重点观察' ? (
                  <Badge variant="success">{row.score ?? '—'} 重点</Badge>
                ) : row.grade === '观察' ? (
                  <Badge variant="warning">{row.score ?? '—'} 观察</Badge>
                ) : (
                  <Badge>{row.score ?? '—'} 不跟</Badge>
                )}
              </td>
              <DayCells row={row} />
              <td className={retClass(row.followup.latest_ret)}>{pct(row.followup.latest_ret)}</td>
              <td>
                <TrackStatus track={row.followup.track} />
              </td>
              <td
                className="text-muted-foreground"
                title={`近 10 个交易日触板 ${row.touch10 ?? 0} 次（封 ${row.seal10 ?? 0} / 炸 ${row.break10 ?? 0}）`}
              >
                {(row.touch10 ?? 0) >= 3 ? <b className="text-foreground">{row.touch10} 次</b> : `${row.touch10 ?? 0} 次`}
              </td>
              <td
                className={(row.industry_limit ?? 0) >= 7 ? 'text-amber-600' : 'text-muted-foreground'}
                title="炸板日该行业封板家数；≥7 只属板块过热（历史后续表现最差）"
              >
                {row.industry_limit ?? 0}
              </td>
              <td className="text-muted-foreground">
                {row.amount_ratio == null ? '—' : `${row.amount_ratio.toFixed(1)}x`}
              </td>
              <td className="text-muted-foreground">
                {row.break_window?.moment_ratio == null ? (
                  '—'
                ) : (
                  <Tooltip
                    content={`炸板瞬间 5 分钟成交占全天 ${(row.break_window.moment_ratio * 100).toFixed(1)}%；开板至收盘累计 ${
                      row.break_window.open_ratio == null
                        ? '—'
                        : `${(row.break_window.open_ratio * 100).toFixed(1)}%`
                    }（仅参考）· 口径 ${row.break_window.method === 'min5' ? '5 分钟线' : '3 秒分笔'}${
                      row.break_window.break_time ? ` · 跌破涨停 ${row.break_window.break_time}` : ''
                    }`}
                  >
                    {(row.break_window.moment_ratio * 100).toFixed(1)}%
                  </Tooltip>
                )}
              </td>
              <td className="text-muted-foreground">
                {row.break_window?.big_net == null ? (
                  '—'
                ) : (
                  <Tooltip
                    content={`炸板后 超大单净 ${money(row.break_window.super_net)} / 大单净 ${money(row.break_window.big_net)}`}
                  >
                    <span
                      className={
                        (row.break_window.super_net ?? 0) + row.break_window.big_net >= 0
                          ? 'text-rose-600'
                          : 'text-emerald-600'
                      }
                    >
                      {money((row.break_window.super_net ?? 0) + row.break_window.big_net)}
                    </span>
                  </Tooltip>
                )}
              </td>
              <td>{row.break_count ?? 1}</td>
              <td className={(row.amount ?? 0) >= 5e8 ? 'font-medium' : 'text-muted-foreground'}>
                {amountText(row.amount)}
              </td>
              <td className="text-muted-foreground">
                {row.turnover == null ? '—' : `${row.turnover.toFixed(1)}%`}
              </td>
              <td
                className={retClass(row.funds.main)}
                title={row.funds.source === 'ths' ? '同花顺主动买卖净额（东财资金流不可用时的兜底，口径不同）' : '东财资金流：主力净额（超大单 + 大单）'}
              >
                {money(row.funds.main)}
                {row.funds.source === 'ths' ? (
                  <span className="ml-1 text-[10px] text-muted-foreground">THS</span>
                ) : null}
              </td>
              <td className="text-muted-foreground">{money(row.funds.big)}</td>
              <td className="text-muted-foreground">{money(row.funds.small)}</td>
              <td className="text-muted-foreground">{row.label}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};

export const BrokenFollowupPage: React.FC = () => {
  const [params, setParams] = useSearchParams();
  const goBack = useWorkbenchBack();
  const initialDate = params.get('date') ?? '';
  const initialDays = Number(params.get('days')) || DEFAULT_LOOKBACK;
  const [date, setDate] = useState(initialDate);
  const [days, setDays] = useState(initialDays);
  const [data, setData] = useState<WorkbenchBrokenFollowup | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // 到期（不再观察）默认折叠：这些票就是「没人回来做」，不用占视线
  const [showExpired, setShowExpired] = useState(false);

  const load = useCallback(
    async (force = false) => {
      setLoading(true);
      setError(null);
      try {
        setData(await workbenchApi.getBrokenFollowup(date || undefined, days, undefined, force));
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : String(exc));
      } finally {
        setLoading(false);
      }
    },
    [date, days],
  );

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const next = new URLSearchParams();
    if (date) next.set('date', date);
    if (days !== DEFAULT_LOOKBACK) next.set('days', String(days));
    setParams(next, { replace: true });
  }, [date, days, setParams]);

  const expiredTotal = useMemo(
    () => (data?.groups ?? []).reduce((sum, group) => sum + (group.expired_count ?? 0), 0),
    [data],
  );

  return (
    <AppPage>
      <PageHeader
        eyebrow="炸板后跟踪"
        title="炸板之后还有没有资金回来"
        description="按炸板日分组，看当天资金分档与之后逐日走势；观察窗口内一直没有像样反弹就到期，不用再盯"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Link
              to="/workbench"
              onClick={goBack}
              className="inline-flex items-center gap-1 rounded-md border border-input px-2 py-1 text-sm hover:bg-accent"
            >
              ← 返回每日复盘
            </Link>
            <CalendarDays className="h-4 w-4 text-muted-foreground" />
            <input
              type="date"
              value={date}
              onChange={(event) => setDate(event.target.value)}
              className="rounded-md border border-input bg-background px-2 py-1 text-sm"
              aria-label="切换交易日"
            />
            <select
              value={days}
              onChange={(event) => setDays(Number(event.target.value))}
              className="rounded-md border border-input bg-background px-2 py-1 text-sm"
              aria-label="回看交易日数"
            >
              {LOOKBACK_OPTIONS.map((option) => (
                <option key={option} value={option}>
                  回看 {option} 个交易日
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => void load(true)}
              className="inline-flex items-center gap-1 rounded-md border border-input px-2 py-1 text-sm hover:bg-accent"
            >
              <RefreshCw className="h-3.5 w-3.5" /> 重算
            </button>
          </div>
        }
      />

      {loading ? (
        <Loading />
      ) : error ? (
        <Card title="加载失败">
          <p className="text-sm text-rose-600">{error}</p>
        </Card>
      ) : !data || data.status !== 'ok' ? (
        <Card title="暂无炸板跟踪">
          <p className="text-sm text-muted-foreground">{data?.reason ?? '近几个交易日没有炸板记录。'}</p>
        </Card>
      ) : (
        <>
          <Card title={`近 ${data.days} 个交易日炸板后跟踪`}>
            <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-sm">
              <span>
                炸板事件 <b>{data.summary.events ?? 0}</b> 个（
                {(data.per_day ?? 0) > 0 ? `每日按模型分数取前 ${data.per_day} 只，重点观察全留` : '全部列出，按模型分数排序'}
                ）
              </span>
              <span className="text-muted-foreground">观察中 {data.summary.watching ?? 0}</span>
              <span className="text-rose-600">已触发 {data.summary.triggered ?? 0}</span>
              <span className="text-muted-foreground">已到期 {data.summary.expired ?? 0}</span>
              <span className="text-muted-foreground">待观察 {data.summary.pending ?? 0}</span>
              {(data.summary.no_data ?? 0) > 0 ? (
                <span className="text-rose-600">数据缺失 {data.summary.no_data}</span>
              ) : null}
              <span className="text-rose-600">大单承接 {data.summary.supported ?? 0}</span>
              <span className="text-emerald-600">大单出货 {data.summary.dumped ?? 0}</span>
              {(data.summary.resealed ?? 0) > 0 ? (
                <span className="text-amber-700">
                  后来又涨停 {data.summary.resealed} 个（其中 {data.summary.resealed_within_window ?? 0} 个在{
                    data.summary.observe_window_days ?? 5
                  }{' '}
                  个交易日内）
                </span>
              ) : null}
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              观察窗口 {DAY_COLUMNS} 个交易日：窗口内任一日涨幅 ≥5% 或相对炸板日收盘累计 ≥3% 记「已触发」；
              满窗口都没出现就标「不再观察」并从默认视图里收起。逐日列是单日涨跌，最后一列才是累计。
            </p>
            <div className="mt-3 flex flex-wrap items-center gap-3 text-xs">
              <label className="inline-flex items-center gap-1 text-muted-foreground">
                <input
                  type="checkbox"
                  checked={showExpired}
                  onChange={(event) => setShowExpired(event.target.checked)}
                />
                显示已到期 {expiredTotal} 只
              </label>
              {(data.hot_industries ?? [])
                .filter((item) => item.count >= 4)
                .slice(0, 5)
                .map((item) => (
                  <Tooltip
                    key={item.industry}
                    content={item.count >= 7 ? '板块过热：该行业炸板票历史后续表现最差' : '板块有一定扩散'}
                  >
                    <span className={item.count >= 7 ? 'text-amber-600' : 'text-muted-foreground'}>
                      当日炸板行业：{item.industry} {item.count}
                    </span>
                  </Tooltip>
                ))}
            </div>
          </Card>

          {data.groups.map((group) => (
            <Card
              key={group.break_date}
              title={`炸板日 ${group.break_date}（${group.count} 只${
                !showExpired && (group.expired_count ?? 0) > 0
                  ? `，隐藏已到期 ${group.expired_count} 只`
                  : ''
              }，成交额 ≥5 亿 ${group.big_amount} 只）`}
            >
              <FollowupTable asOf={data.as_of} rows={group.rows} showExpired={showExpired} />
            </Card>
          ))}

          {(data.watchlist ?? []).length > 0 ? (
            <Card title="近 10 日连续试盘榜（触板 ≥2 次，含封板与炸板）">
              <p className="text-xs text-muted-foreground">
                这些票是「资金反复回来做」的池子：历史上近 10 日试盘 ≥3 次的炸板票，3 日内再涨停率 28%，
                首次触板只有 7.9%。看「下次窗口」：红色=已过窗口，黄色=明天，其余按天数排队；
                反复试盘但封板率低（&lt;30%）说明只是试压。
              </p>
              <div className="mt-2 overflow-x-auto">
                <table className="w-full min-w-[760px] text-left text-xs">
                  <thead className="text-muted-foreground">
                    <tr>
                      <th className="py-1">代码</th>
                      <th>名称</th>
                      <th>行业</th>
                      <th>试盘</th>
                      <th>封/炸</th>
                      <th>封板率</th>
                      <th title="近 10 日均间隔（交易日）">平均间隔</th>
                      <th title="距上次触板几天了">距上次</th>
                      <th title="按平均间隔推算的下一次试盘窗口（负数=已过窗口）">下次窗口</th>
                      <th>最近一次</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(data.watchlist ?? []).map((item) => (
                      <tr key={item.code} className="border-t border-border/50">
                        <td className="py-1">
                          <Link
                            className="text-primary hover:underline"
                            to={`/workbench/stock/${item.code}?as_of=${data.as_of}`}
                          >
                            {item.code}
                          </Link>
                        </td>
                        <td>{item.name ?? '—'}</td>
                        <td className="text-muted-foreground">{item.industry ?? '—'}</td>
                        <td>{item.touch} 次</td>
                        <td className="text-muted-foreground">
                          {item.seal} / {item.break}
                        </td>
                        <td className="text-muted-foreground">
                          {item.seal_rate == null ? '—' : `${(item.seal_rate * 100).toFixed(0)}%`}
                        </td>
                        <td className="text-muted-foreground">
                          {item.avg_gap_days == null ? '—' : `${item.avg_gap_days} 日`}
                        </td>
                        <td className="text-muted-foreground">
                          {item.days_since_last == null ? '—' : `${item.days_since_last} 日`}
                        </td>
                        <td
                          className={
                            item.stale
                              ? 'text-muted-foreground'
                              : (item.next_window_in ?? 99) <= 0
                                ? 'text-rose-600'
                                : (item.next_window_in ?? 99) <= 1
                                  ? 'text-amber-600'
                                  : 'text-muted-foreground'
                          }
                        >
                          {item.next_window_in == null
                            ? '样本不足'
                            : item.stale
                              ? `超期 ${item.days_since_last ?? '—'} 日没回来`
                              : item.next_window_in <= 0
                                ? '窗口内'
                                : `还有 ${item.next_window_in} 日`}
                        </td>
                        <td className="text-muted-foreground">
                          {item.last_date ?? '—'}{' '}
                          {item.last_kind === 'seal' ? (
                            <span className="text-rose-600">封</span>
                          ) : (
                            <span className="text-emerald-600">炸</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          ) : null}

          <Card title="口径与限制">
            <p className="text-xs text-muted-foreground">
              分数 = 用 25 个交易日、709 个炸板事件拟合的逻辑回归概率（AUC 0.63，基准 T+1 胜率 37.7%）：
              量比（成交额 ÷ 20 日均额）权重最大，其次炸板时段成交占比、换手、炸板次数、散户净额；悬停分数看理由。
              「炸板瞬间5m」= 首次跌破涨停价后 5 分钟内的成交额 / 当日成交额；「炸板后大单净」= 开板后超大单 + 大单的净买卖额，
              只有当日炸板有逐笔方向，历史日期显示「—」。大单净卖且资金净流出会被硬规则压到 30 分以下。
              主力列标 THS 表示东财资金流不可用、改用同花顺主动买卖净额兜底（无分档）。
              「试盘10」= 近 10 个交易日里该票封板或炸板的天数（同日多次开板只算 1 次）。
              它只是排序工具，不是买入信号。
            </p>
            <ul className="mt-2 list-disc pl-5 text-xs text-muted-foreground">
              {(data.limitations ?? []).map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </Card>
        </>
      )}
    </AppPage>
  );
};

export default BrokenFollowupPage;
