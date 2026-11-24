import type React from 'react';
import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertTriangle, ArrowRight, CalendarDays, RefreshCw } from 'lucide-react';
import { AppPage, Badge, Card, InlineAlert, Loading, PageHeader } from '../components/common';
import { workbenchApi, type WorkbenchHome } from '../api/workbench';

const STATUS_TONE: Record<string, 'default' | 'success' | 'warning' | 'danger'> = {
  ok: 'success',
  limited: 'warning',
  pending: 'warning',
  missing: 'danger',
};

// 转折信号按三态上色：确认=绿、初现=黄、出清=红
const TURN_TONE: Record<string, 'success' | 'warning' | 'danger'> = {
  confirmed: 'success',
  emerging: 'warning',
  flushing: 'danger',
};

function money(value?: number | null): string {
  if (value === null || value === undefined) return '—';
  const yi = value / 1e8;
  if (Math.abs(yi) >= 1) return `${yi >= 0 ? '+' : ''}${yi.toFixed(2)}亿`;
  return `${(value / 1e4).toFixed(0)}万`;
}

function pct(value?: number | null, digits = 1): string {
  if (value === null || value === undefined) return '—';
  return `${(value * 100).toFixed(digits)}%`;
}

// observe 产物里的收益已是百分数（11.61 表示 11.61%），不要再乘 100
function pctRaw(value?: number | null, digits = 2): string {
  if (value === null || value === undefined) return '—';
  return `${value.toFixed(digits)}%`;
}

export const WorkbenchPage: React.FC = () => {
  const [date, setDate] = useState('');
  const [data, setData] = useState<WorkbenchHome | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // 快讯默认只显示 12 条，可展开全部（用户要看得到 60 条）
  const [newsExpanded, setNewsExpanded] = useState(false);
  // 账本按分档展开明细（哪几只票、后来多少）
  const [ledgerOpen, setLedgerOpen] = useState<string | null>(null);
  // 案动作：处置中 / 最近一次动作（可撤销）
  const [actingCase, setActingCase] = useState<number | null>(null);
  const [lastAction, setLastAction] = useState<
    { caseId: number; actionId: string; label: string; count: number } | null
  >(null);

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

  const runCaseAction = useCallback(
    async (caseId: number, action: 'track' | 'close' | 'snooze', label: string) => {
      setActingCase(caseId);
      try {
        const result = await workbenchApi.caseAction(caseId, action);
        setLastAction({ caseId, actionId: result.action_id, label, count: result.applied });
        await load(true);
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : String(exc));
      } finally {
        setActingCase(null);
      }
    },
    [load],
  );

  const undoLastAction = useCallback(async () => {
    if (!lastAction) return;
    try {
      await workbenchApi.caseUndo(lastAction.caseId, lastAction.actionId);
      setLastAction(null);
      await load(true);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    }
  }, [lastAction, load]);

  useEffect(() => {
    void load();
  }, [load]);

  const review = data?.sections.market_review ?? null;
  const followup = data?.sections.broken_followup ?? null;

  return (
    <AppPage>
      <PageHeader
        title="每日复盘"
        description="先看今天谁封住、谁炸了、板块怎么走，再看各短线方法进展，最后看长线变化与待办"
        actions={
          <div className="flex items-center gap-2">
            <CalendarDays className="h-4 w-4 text-muted-foreground" />
            <input
              type="date"
              value={date}
              onChange={(event) => setDate(event.target.value)}
              className="rounded-md border border-input bg-background px-2 py-1 text-sm"
              aria-label="切换交易日"
            />
            <button
              type="button"
              onClick={() => void load(true)}
              title="强制重算（默认直接读缓存）"
              className="inline-flex items-center gap-1 rounded-md border border-input px-2 py-1 text-sm hover:bg-accent"
            >
              <RefreshCw className="h-3.5 w-3.5" /> 重算
            </button>
          </div>
        }
      />

      {loading ? <Loading /> : null}
      {error ? <InlineAlert variant="danger" title="加载失败" message={error} /> : null}

      {data && review ? (
        <div className="space-y-4">
          <Card>
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <Badge variant={STATUS_TONE[data.market.status] ?? 'default'}>
                市场：{data.market.status === 'ok' ? '已计算' : data.market.status}
              </Badge>
              <span className="text-muted-foreground">
                个股/横截面 {data.as_of} · 复盘 {data.review_as_of ?? data.as_of}
              </span>
              {data.generated_at ? (
                <span className="text-xs text-muted-foreground">
                  生成 {data.generated_at.slice(11, 19)}
                  {data.cached ? '（缓存）' : '（刚重算）'}
                </span>
              ) : null}
              <span>{data.market.evidence ?? data.market.reason ?? '—'}</span>
            </div>
            {data.market.turn_signal ? (
              <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
                <Badge variant={TURN_TONE[data.market.turn_signal.verdict ?? ''] ?? 'default'}>
                  转折：{data.market.turn_signal.verdict_label}
                </Badge>
                {data.market.turn_signal.conditions
                  .filter((item) => item.state)
                  .map((item) => (
                    <span key={item.key} className="text-muted-foreground">
                      {item.label} {item.display}（{item.state_label}）
                    </span>
                  ))}
                <span className="text-muted-foreground">
                  {data.market.turn_signal.baseline}
                </span>
              </div>
            ) : null}
            {data.review_as_of && data.review_as_of !== data.as_of ? (
              <p className="mt-2 text-xs text-amber-600">
                {data.review_as_of} 日线只同步到 {data.data_coverage?.bars ?? 0}/{data.data_coverage?.peak ?? 0} 只，
                涨幅与横截面指标按 {data.as_of} 收盘计算；涨停/炸板复盘用 {data.review_as_of} 收盘数据。
              </p>
            ) : null}
          </Card>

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
              <div className="mt-3 flex flex-wrap gap-2">
                {review.ladder.map((tier) => (
                  <span key={tier.boards} className="rounded-md border border-border px-2 py-1 text-xs">
                    <b>{tier.label}</b> {tier.count} 家
                    <span className="ml-1 text-muted-foreground">{tier.names.slice(0, 3).join('、')}</span>
                  </span>
                ))}
              </div>
            ) : null}
            {review.status !== 'ok' ? (
              <p className="mt-2 text-xs text-muted-foreground">{review.limitations[0] ?? review.reason}</p>
            ) : null}
          </Card>

          <Card title="② 板块：谁在带，谁在崩">
            {review.sectors.length === 0 ? (
              <p className="text-sm text-muted-foreground">今日没有可统计的涨停板块。</p>
            ) : (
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
            )}
            <p className="mt-2 text-xs text-muted-foreground">
              口径：涨停家数来自东财涨停池「所属行业」（截断名），板块涨幅/涨跌家数/领涨股来自东财行业板块当日行情，按名称最长前缀匹配；两者分类不完全一致。
            </p>
          </Card>

          <Card title={review.broken.length > 0 ? `③ 今天炸板的 ${review.broken.length} 只` : '③ 今天没有炸板'}>
            {review.broken.length === 0 ? (
              <p className="text-sm text-muted-foreground">当日无炸板记录（或取数缺失，见下方口径）。</p>
            ) : (
              <table className="w-full text-left text-xs">
                <thead className="text-muted-foreground">
                  <tr>
                    <th className="py-1">代码</th>
                    <th>名称</th>
                    <th>炸板次数</th>
                    <th>现价 / 涨停价</th>
                    <th>涨幅</th>
                    <th>行业</th>
                  </tr>
                </thead>
                <tbody>
                  {review.broken.slice(0, 12).map((row) => (
                    <tr key={row.code} className="border-t border-border/50">
                      <td className="py-1">
                        <Link className="text-primary hover:underline" to={`/workbench/stock/${row.code}?as_of=${review.as_of}`}>
                          {row.code}
                        </Link>
                      </td>
                      <td>{row.name}</td>
                      <td className="text-amber-600">{row.break_count ?? 0}</td>
                      <td className="text-muted-foreground">
                        {row.price ?? '—'} / {row.limit_price ?? '—'}
                      </td>
                      <td className={(row.change_pct ?? 0) >= 0 ? 'text-rose-600' : 'text-emerald-600'}>
                        {row.change_pct == null ? '—' : `${row.change_pct.toFixed(2)}%`}
                      </td>
                      <td className="text-muted-foreground">{row.industry ?? '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>

          <Card title={`④ 涨停 ${review.limit_up.length} 只（按连板数排序）`}>
            {review.limit_up.length === 0 ? (
              <p className="text-sm text-muted-foreground">当日涨停池为空或取数失败。</p>
            ) : (
              <table className="w-full text-left text-xs">
                <thead className="text-muted-foreground">
                  <tr>
                    <th className="py-1">代码</th>
                    <th>名称</th>
                    <th>连板</th>
                    <th>封单(亿)</th>
                    <th>首封</th>
                    <th>涨停统计</th>
                    <th>行业</th>
                  </tr>
                </thead>
                <tbody>
                  {review.limit_up.slice(0, 15).map((row) => (
                    <tr key={row.code} className="border-t border-border/50">
                      <td className="py-1">
                        <Link className="text-primary hover:underline" to={`/workbench/stock/${row.code}?as_of=${review.as_of}`}>
                          {row.code}
                        </Link>
                      </td>
                      <td>{row.name}</td>
                      <td className="text-rose-600">{row.boards ?? 1}</td>
                      <td>{row.seal_amount == null ? '—' : (row.seal_amount / 1e8).toFixed(2)}</td>
                      <td className="text-muted-foreground">{row.first_seal ?? '—'}</td>
                      <td className="text-muted-foreground">{row.limit_stat ?? '—'}</td>
                      <td className="text-muted-foreground">{row.industry ?? '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {review.limitations.length > 0 ? (
              <ul className="mt-2 list-disc pl-5 text-xs text-muted-foreground">
                {review.limitations.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            ) : null}
          </Card>

          <Card title="⑤ 炸板后跟踪（按炸板日 → 之后走势）">
            {!followup ? (
              <p className="text-sm text-muted-foreground">暂无炸板跟踪数据。</p>
            ) : followup.groups.length === 0 ? (
              <p className="text-sm text-muted-foreground">{followup.reason ?? '近 5 日没有炸板记录。'}</p>
            ) : (
              <div className="space-y-4">
                <div className="flex flex-wrap gap-x-5 gap-y-1 text-sm">
                  <span>
                    炸板事件 <b>{followup.summary.events ?? 0}</b> 个（每日按模型分数取前 {followup.per_day ?? '—'} 只，重点观察全留）
                  </span>
                  <span className="text-rose-600">大单承接 {followup.summary.supported ?? 0}</span>
                  <span className="text-emerald-600">大单出货 {followup.summary.dumped ?? 0}</span>
                  <span className="text-muted-foreground">已收复 {followup.summary.recovered ?? 0}</span>
                  <span className="text-muted-foreground">待观察 {followup.summary.pending ?? 0}</span>
                  <span className="text-muted-foreground">
                    评分：重点观察 {followup.summary.grades?.['重点观察'] ?? 0} / 观察{' '}
                    {followup.summary.grades?.['观察'] ?? 0} / 不跟 {followup.summary.grades?.['不跟'] ?? 0}
                  </span>
                  <span className="text-muted-foreground">
                    首次触板 {followup.summary.first_touch ?? 0} / 连续试盘{' '}
                    {followup.summary.repeat_touch ?? 0}
                  </span>
                  {(followup.hot_industries ?? [])
                    .filter((item) => item.count >= 4)
                    .slice(0, 4)
                    .map((item) => (
                      <span
                        key={item.industry}
                        className={item.count >= 7 ? 'text-amber-600' : 'text-muted-foreground'}
                        title={item.count >= 7 ? '板块过热：该行业炸板票历史后续表现最差' : '板块有一定扩散'}
                      >
                        {item.industry} {item.count}
                      </span>
                    ))}
                </div>

                {followup.groups.map((group) => (
                  <div key={group.break_date} className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2 text-sm">
                      <span className="font-medium">炸板日 {group.break_date}</span>
                      <span className="text-muted-foreground">
                        {group.count} 只 · 成交额 ≥5 亿 {group.big_amount} 只
                      </span>
                    </div>
                    <div className="overflow-x-auto">
                      <table className="w-full min-w-[1220px] text-left text-xs">
                        <thead className="text-muted-foreground">
                          <tr>
                            <th className="py-1">代码</th>
                            <th>名称</th>
                            <th>试盘10</th>
                            <th>板块涨停</th>
                            <th>分数</th>
                            <th>量比</th>
                            <th>炸板瞬间5m</th>
                            <th>炸板后大单净</th>
                            <th>炸板</th>
                            <th>成交额</th>
                            <th>换手</th>
                            <th>主力</th>
                            <th>大单</th>
                            <th>小单</th>
                            <th title="相对炸板日收盘的当日涨跌（T+1 = 炸板次日）">T+1</th>
                            <th title="相对 T+1 收盘的当日涨跌，不是两天累计">T+2（单日）</th>
                            <th title="相对炸板日收盘的累计涨幅">至今（累计）</th>
                            <th>状态</th>
                            <th>判定</th>
                          </tr>
                        </thead>
                        <tbody>
                          {group.rows.map((row) => (
                            <tr key={`${row.break_date}-${row.code}`} className="border-t border-border/50">
                              <td className="py-1">
                                <Link
                                  className="text-primary hover:underline"
                                  to={`/workbench/stock/${row.code}?as_of=${followup.as_of}`}
                                >
                                  {row.code}
                                </Link>
                              </td>
                              <td>{row.name ?? '—'}</td>
                              <td
                                className="text-muted-foreground"
                                title={`近 10 个交易日触板 ${row.touch10 ?? 0} 次（封 ${row.seal10 ?? 0} / 炸 ${row.break10 ?? 0}），同日多次开板只算 1 次`}
                              >
                                {(row.touch10 ?? 0) >= 3 ? (
                                  <b className="text-foreground">{row.touch10} 次</b>
                                ) : (
                                  `${row.touch10 ?? 0} 次`
                                )}
                              </td>
                              <td
                                className={(row.industry_limit ?? 0) >= 7 ? 'text-amber-600' : 'text-muted-foreground'}
                                title="炸板日该行业封板家数；≥7 只属板块过热（历史后续表现最差）"
                              >
                                {row.industry_limit ?? 0}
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
                              <td className="text-muted-foreground">
                                {row.amount_ratio == null ? '—' : `${row.amount_ratio.toFixed(1)}x`}
                              </td>
                              <td className="text-muted-foreground">
                                {row.break_window?.moment_ratio == null ? (
                                  '—'
                                ) : (
                                  <span
                                    title={`炸板瞬间 5 分钟成交占全天 ${(row.break_window.moment_ratio * 100).toFixed(1)}%；开板至收盘累计 ${
                                      row.break_window.open_ratio == null
                                        ? '—'
                                        : `${(row.break_window.open_ratio * 100).toFixed(1)}%`
                                    }（仅参考）· 口径 ${
                                      row.break_window.method === 'min5' ? '5 分钟线' : '3 秒分笔'
                                    }${row.break_window.break_time ? ` · 跌破涨停 ${row.break_window.break_time}` : ''}`}
                                  >
                                    {(row.break_window.moment_ratio * 100).toFixed(1)}%
                                  </span>
                                )}
                              </td>
                              <td className="text-muted-foreground">
                                {row.break_window?.big_net == null ? (
                                  '—'
                                ) : (
                                  <span
                                    className={
                                      (row.break_window.super_net ?? 0) + row.break_window.big_net >= 0
                                        ? 'text-rose-600'
                                        : 'text-emerald-600'
                                    }
                                    title={`炸板后 超大单净 ${money(row.break_window.super_net)} / 大单净 ${money(
                                      row.break_window.big_net,
                                    )}（大单净卖 + 资金净流出 = 散户接盘，直接降级）`}
                                  >
                                    {money((row.break_window.super_net ?? 0) + row.break_window.big_net)}
                                  </span>
                                )}
                              </td>
                              <td>{row.break_count ?? 1}</td>
                              <td className={(row.amount ?? 0) >= 5e8 ? 'font-medium' : 'text-muted-foreground'}>
                                {money(row.amount)}
                              </td>
                              <td className="text-muted-foreground">
                                {row.turnover == null ? '—' : `${row.turnover.toFixed(1)}%`}
                              </td>
                              <td
                                className={(row.funds.main ?? 0) >= 0 ? 'text-rose-600' : 'text-emerald-600'}
                                title={row.funds.source === 'ths' ? '同花顺主动买卖净额（东财资金流不可用时的兜底，口径不同）' : '东财资金流：主力净额（超大单+大单）'}
                              >
                                {money(row.funds.main)}
                                {row.funds.source === 'ths' ? <span className="ml-1 text-[10px] text-muted-foreground">THS</span> : null}
                              </td>
                              <td className="text-muted-foreground">{money(row.funds.big)}</td>
                              <td className="text-muted-foreground">{money(row.funds.small)}</td>
                              <td className="text-muted-foreground">{pct(row.followup.t1_day_ret ?? row.followup.t1_ret)}</td>
                              <td className="text-muted-foreground">{pct(row.followup.t2_day_ret)}</td>
                              <td className={(row.followup.latest_ret ?? 0) >= 0 ? 'text-rose-600' : 'text-emerald-600'}>
                                {pct(row.followup.latest_ret)}
                              </td>
                              <td>
                                {row.followup.held ? (
                                  <Badge variant="success">已站稳</Badge>
                                ) : row.followup.recovered ? (
                                  <Badge variant="warning">冲高回落</Badge>
                                ) : row.followup.days.length === 0 ? (
                                  <Badge>待观察</Badge>
                                ) : (
                                  <Badge variant="danger">未修复</Badge>
                                )}
                              </td>
                              <td className="text-muted-foreground">{row.label}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                ))}

                {(followup.watchlist ?? []).length > 0 ? (
                  <div className="space-y-1">
                    <div className="text-sm font-medium">
                      近 10 日连续试盘榜（触板 ≥2 次，含封板与炸板）
                    </div>
                    <div className="text-xs text-muted-foreground">
                      这些票是「资金反复回来做」的池子：历史上近 10 日试盘 ≥3 次的炸板票，3 日内再涨停率 28%，
                      首次触板只有 7.9%。看「下次窗口」：红色=已过窗口（随时可能再试），
                      黄色=明天，其余按天数排队；同一只票反复试盘但封板率低（&lt;30%）说明只是试压、别当真。
                    </div>
                    <div className="overflow-x-auto">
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
                          {(followup.watchlist ?? []).map((item) => (
                            <tr key={item.code} className="border-t border-border/50">
                              <td className="py-1">
                                <Link
                                  className="text-primary hover:underline"
                                  to={`/workbench/stock/${item.code}?as_of=${followup.as_of}`}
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
                  </div>
                ) : null}

                <p className="text-xs text-muted-foreground">
                  分数 = 用 25 个交易日、709 个炸板事件拟合的逻辑回归概率（AUC 0.63，基准 T+1 胜率 37.7%）：
                  量比（成交额 ÷ 20 日均额）权重最大，其次炸板时段成交占比、换手、炸板次数、散户净额；悬停分数看理由。
                  「炸板瞬间5m」= 首次跌破涨停价后 5 分钟内的成交额 / 当日成交额（悬停可看开板至收盘的累计口径，仅参考）；「炸板后大单净」= 开板后超大单 + 大单的净买卖额，只有当日炸板有逐笔方向，历史日期显示「—」（此时打分改用当日资金流分档）。炸板瞬间占比只展示不计分；大单净卖且资金净流出会被硬规则压到 30 分以下。
                  主力列标 THS 表示东财资金流不可用、改用同花顺主动买卖净额兜底（无分档，不可与东财数字相减）。
                  「试盘10」= 近 10 个交易日里该票封板或炸板的天数（同日多次开板只算 1 次），
                  反映「资金有没有反复回来做」；「板块涨停」= 炸板日该行业封板家数，≥7 只属板块过热（兑现）。
                  它只是排序工具，不是买入信号。
                </p>
                <ul className="list-disc pl-5 text-xs text-muted-foreground">
                  {followup.limitations.map((line) => (
                    <li key={line}>{line}</li>
                  ))}
                </ul>
              </div>
            )}
          </Card>

          <Card
            title={
              data.sections.news?.status === 'ok'
                ? `快讯：今天发生了什么（有效 ${data.sections.news.shown ?? data.sections.news.items.length} / 抓取 ${data.sections.news.raw_total ?? data.sections.news.total ?? 0} 条）`
                : '快讯：今天发生了什么'
            }
          >
            {data.sections.news?.status !== 'ok' ? (
              <p className="text-sm text-muted-foreground">
                {data.sections.news?.reason ?? '当日快讯未抓取'}
              </p>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  已过滤 {data.sections.news.noise_dropped ?? 0} 条（回购/增持/减持、人事、会晤等），
                  按 政策 &gt; 行业 &gt; 资金面 &gt; 公司经营 排序
                  {(() => {
                    const by: Record<string, number | undefined> = data.sections.news.by_category ?? {};
                    const labels: Array<[string, number | undefined]> = [
                      ['政策', by.policy],
                      ['行业', by.industry],
                      ['资金面', by.market],
                      ['公司', by.company],
                      ['其他', by.other],
                    ];
                    const parts = labels
                      .filter(([, value]) => (value ?? 0) > 0)
                      .map(([label, value]) => `${label} ${value}`);
                    return parts.length > 0 ? `（${parts.join(' · ')}）` : '';
                  })()}
                </p>
                <ul className="mt-2 space-y-2 text-sm">
                  {data.sections.news.items
                    .slice(0, newsExpanded ? 80 : 12)
                    .map((item) => (
                      <li
                        key={`${item.source}-${item.published_at}-${item.title}`}
                        className="flex items-start gap-2"
                      >
                        <span className="shrink-0 text-xs text-muted-foreground">
                          {item.published_at ? item.published_at.slice(11, 16) : '—'}
                        </span>
                        <Badge
                          variant={
                            item.category === 'policy'
                              ? 'success'
                              : item.category === 'industry'
                                ? 'default'
                                : 'warning'
                          }
                        >
                          {item.category === 'policy'
                            ? '政策'
                            : item.category === 'industry'
                              ? '行业'
                              : item.category === 'market'
                                ? '资金面'
                                : item.category === 'company'
                                  ? '公司'
                                  : item.source_label ?? item.source}
                        </Badge>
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
                {data.sections.news.items.length > 12 ? (
                  <button
                    type="button"
                    className="mt-2 text-xs text-primary hover:underline"
                    onClick={() => setNewsExpanded((value) => !value)}
                  >
                    {newsExpanded
                      ? '收起'
                      : `展开全部 ${data.sections.news.items.length} 条`}
                  </button>
                ) : null}
              </>
            )}
          </Card>

          <Card
            title={
              data.sections.source_health?.status === 'ok'
                ? '数据源健康'
                : '数据源健康（有降级）'
            }
          >
            {!data.sections.source_health || data.sections.source_health.status === 'pending' ? (
              <p className="text-sm text-muted-foreground">
                {data.sections.source_health?.reason ?? '当日未做数据源体检'}
              </p>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  探针 {data.sections.source_health.ok ?? '—'}/
                  {data.sections.source_health.total ?? '—'} 正常 · 生成{' '}
                  {data.sections.source_health.generated_at ?? '—'}
                </p>
                <div className="mt-2 flex flex-wrap gap-2 text-xs">
                  {(data.sections.source_health.core_groups ?? []).map((group) => (
                    <Badge key={group.key} variant={group.ok ? 'success' : 'danger'}>
                      {group.name}
                      {group.ok ? '' : ' 不可用'}
                    </Badge>
                  ))}
                </div>
                {(data.sections.source_health.degraded ?? []).length > 0 ? (
                  <p className="mt-2 text-xs text-amber-600">
                    降级接口：{(data.sections.source_health.degraded ?? []).join('、')}
                  </p>
                ) : null}
              </>
            )}
          </Card>

          <Card
            title={
              data.sections.lhb?.status === 'ok'
                ? `龙虎榜席位质量（观察，${data.sections.lhb.today?.length ?? 0} 条）`
                : '龙虎榜席位质量（观察）'
            }
          >
            {data.sections.lhb?.status !== 'ok' ? (
              <p className="text-sm text-muted-foreground">
                {data.sections.lhb?.reason ?? '当日未做龙虎榜席位统计'}
              </p>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  近 {data.sections.lhb.window ?? '—'} 个交易日 · 事件{' '}
                  {data.sections.lhb.coverage?.events ?? '—'} · 买入席位{' '}
                  {data.sections.lhb.coverage?.buy_seats ?? '—'} · 可算标签{' '}
                  {data.sections.lhb.coverage?.label_ready ?? '—'}
                </p>
                {(data.sections.lhb.seat_view ?? []).length > 0 ? (
                  <div className="mt-2">
                    <p className="text-xs font-medium">今天哪些席位在买（按净买入排序）</p>
                    <ul className="mt-1 space-y-1 text-xs">
                      {(data.sections.lhb.seat_view ?? []).slice(0, 5).map((seat) => (
                        <li key={seat.seat}>
                          <span className="text-foreground">{seat.seat}</span>
                          {seat.institution ? '（机构）' : ''}
                          <span className="ml-2 text-muted-foreground">
                            净买入 {money(seat.net_buy_total)}
                          </span>
                          <span className="ml-2 text-muted-foreground">
                            历史 {seat.samples ?? 0} 次 / 胜率{' '}
                            {seat.win_rate === null || seat.win_rate === undefined
                              ? '—'
                              : `${(seat.win_rate * 100).toFixed(0)}%`}
                          </span>
                          <span className="ml-2">
                            {seat.stocks.map((stock, index) => (
                              <span key={`${seat.seat}-${stock.code}`}>
                                {index > 0 ? '、' : ''}
                                <Link
                                  className="text-primary hover:underline"
                                  to={`/workbench/stock/${stock.code}?as_of=${data.as_of}`}
                                >
                                  {stock.name ?? stock.code}
                                </Link>
                                <span className="text-muted-foreground">
                                  （{money(stock.net_buy)}）
                                </span>
                              </span>
                            ))}
                            {(seat.stock_count ?? 0) > seat.stocks.length
                              ? ` 等 ${seat.stock_count} 只`
                              : ''}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
                <div className="mt-3 overflow-x-auto">
                <table className="w-full min-w-[560px] text-left text-xs">
                  <thead>
                    <tr className="text-muted-foreground">
                      <th className="py-1">个股</th>
                      <th>上榜原因</th>
                      <th className="text-right">净买入</th>
                      <th className="text-right">当日涨幅</th>
                      <th>买入席位</th>
                      <th className="text-right">席位胜率</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(data.sections.lhb.today ?? []).slice(0, 10).map((row) => (
                      <tr key={row.code} className="border-t border-border/50">
                        <td className="py-1">
                          <Link
                            className="text-primary hover:underline"
                            to={`/workbench/stock/${row.code}?as_of=${data.as_of}`}
                          >
                            {row.name ?? row.code}
                          </Link>
                          <span className="ml-1 text-muted-foreground">{row.code}</span>
                        </td>
                        <td className="text-muted-foreground">{row.reason ?? '—'}</td>
                        <td className="text-right">{money(row.net_buy)}</td>
                        <td className="text-right">
                          {row.change_pct === null || row.change_pct === undefined
                            ? '—'
                            : `${row.change_pct.toFixed(2)}%`}
                        </td>
                        <td className="text-muted-foreground">
                          {row.main_seat ?? '—'}
                          {(row.seat_count ?? 0) > 1 ? `（另 ${(row.seat_count ?? 1) - 1} 个席位）` : ''}
                        </td>
                        <td className="text-right">
                          {row.main_seat_win_rate === null || row.main_seat_win_rate === undefined
                            ? '—'
                            : `${(row.main_seat_win_rate * 100).toFixed(0)}%（${row.main_seat_samples ?? 0}）`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                </div>
                <p className="mt-2 text-xs text-muted-foreground">
                  观察层：龙虎榜盘后披露，只能用于次日及以后；席位=营业部，不代表游资身份；
                  样本 &lt;3 的席位仅展示，不进入方法候选（`lhb_seat`）。
                </p>
              </>
            )}
          </Card>

          <Card title="复盘账本（各档后来赚没赚）">
            {data.sections.review_ledger?.status !== 'ok' ? (
              <p className="text-sm text-muted-foreground">
                {data.sections.review_ledger?.reason ?? '还没有账本，运行 scripts/build_review_ledger.py'}
              </p>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  近 {data.sections.review_ledger.window ?? '—'} 个交易日 · 真实前向样本{' '}
                  {data.sections.review_ledger.coverage?.samples ?? 0} · 补录样本{' '}
                  {data.sections.review_ledger.coverage?.replay_samples ?? 0} · 退潮日{' '}
                  {data.sections.review_ledger.coverage?.cold_days ?? 0} 天
                </p>
                <div className="mt-2 space-y-1">
                  {[...(data.sections.review_ledger.forward ?? []), ...(data.sections.review_ledger.replay ?? [])]
                    .slice(0, 8)
                    .map((row) => {
                      const key = `${row.label}-${row.bucket ?? ''}`;
                      const open = ledgerOpen === key;
                      return (
                        <div key={key} className="border-t border-border/50 pt-1">
                          <button
                            type="button"
                            className="flex w-full flex-wrap items-baseline justify-between gap-2 text-left"
                            onClick={() => setLedgerOpen(open ? null : key)}
                          >
                            <span className="text-sm">
                              {row.label}
                              {row.bucket ? (
                                <span className="ml-1 text-xs text-muted-foreground">{row.bucket}</span>
                              ) : null}
                            </span>
                            <span className="text-xs text-muted-foreground">
                              样本 {row.n} · 已到期 {row.matured} · T+3{' '}
                              <b className={(row.ret3 ?? 0) >= 0 ? 'text-emerald-600' : 'text-rose-600'}>
                                {pct(row.ret3, 2)}
                              </b>{' '}
                              · 胜率{' '}
                              {row.ret3_win === null || row.ret3_win === undefined
                                ? '—'
                                : `${(row.ret3_win * 100).toFixed(0)}%`}
                              {' · '}
                              {open ? '收起' : `看明细 ${row.details_total ?? 0} 只`}
                            </span>
                          </button>
                          {open ? (
                            (row.details ?? []).length === 0 ? (
                              <p className="mt-1 text-xs text-muted-foreground">这一档没有可展示的明细</p>
                            ) : (
                              <div className="mt-1 overflow-x-auto">
                              <table className="w-full min-w-[360px] text-left text-xs">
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
                                  {(row.details ?? []).map((detail) => (
                                    <tr key={`${key}-${detail.code}-${detail.signal_date}`}>
                                      <td className="py-0.5">
                                        <Link
                                          className="text-primary hover:underline"
                                          to={`/workbench/stock/${detail.code}?as_of=${data.as_of}`}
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
                            )
                          ) : null}
                        </div>
                      );
                    })}
                </div>
                <p className="mt-2 text-xs text-muted-foreground">
                  口径：T+1 开盘进场；T+3 未到期不计入均值。点分档可展开具体是哪几只、哪天入选、后来多少。
                  「补录」是事后用同一套规则回溯历史名单，用来判断分档有没有区分度，不是实盘成绩。
                </p>
              </>
            )}
          </Card>

          <Card title="⑥ 我的短线研究（按方法）">
            <div className="grid gap-3 md:grid-cols-2">
              {data.sections.shortline.map((method) => (
                <Link
                  key={method.id}
                  to={`/workbench/shortline?method=${method.id}`}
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
          </Card>

          <Card title="⑦ 长线公司有什么新变化">
            {data.sections.longterm_changes.status !== 'ok' ? (
              <p className="text-sm text-muted-foreground">{data.sections.longterm_changes.reason}</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {data.sections.longterm_changes.rows.slice(0, 8).map((row) => (
                  <li key={`${row.code}-${row.hypothesis_key}`}>
                    <Link className="text-primary hover:underline" to={`/workbench/stock/${row.code}?as_of=${data.as_of}`}>
                      {row.code}
                    </Link>
                    {row.name ? <span className="ml-1 text-foreground">{row.name}</span> : null}
                    <span className="ml-2 text-muted-foreground">{row.hypothesis || row.hypothesis_key}</span>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card title="⑧ 今天待处理什么">
            {(data.sections.research_observe?.overdue_summary?.cases ?? 0) > 0 ? (
              <p className="mb-2 text-xs text-rose-600">
                到期未复核 {data.sections.research_observe?.overdue_summary?.cases} 案，
                最老到期日 {data.sections.research_observe?.overdue_summary?.oldest_due ?? '—'}
                {data.sections.research_observe?.overdue_summary?.note
                  ? `（${data.sections.research_observe.overdue_summary.note}）`
                  : ''}
              </p>
            ) : null}
            {(data.sections.research_observe?.overdue_summary?.pending_due ?? 0) > 0 ? (
              <p className="mb-2 text-xs text-amber-600">
                另有 {data.sections.research_observe?.overdue_summary?.pending_due} 案是发现后还没确认要不要跟（pending），
                不计入逾期
              </p>
            ) : null}
            {lastAction ? (
              <div className="mb-2 flex items-center gap-2 rounded border border-emerald-200 bg-emerald-50 px-2 py-1 text-xs text-emerald-800">
                <span>已对案 {lastAction.caseId} 执行「{lastAction.label}」（{lastAction.count} 条样本）</span>
                <button type="button" className="underline" onClick={() => void undoLastAction()}>
                  撤销
                </button>
                <button type="button" className="ml-auto text-muted-foreground" onClick={() => setLastAction(null)}>
                  忽略
                </button>
              </div>
            ) : null}
            {data.sections.todos.length === 0 ? (
              <p className="text-sm text-muted-foreground">没有到期的复核事项。</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {data.sections.todos.map((todo) => (
                  <li
                    key={`${todo.track_id ?? todo.code}-${todo.hypothesis_key}`}
                    className="flex flex-wrap items-center gap-2"
                  >
                    <AlertTriangle
                      className={`h-3.5 w-3.5 ${todo.pinned ? 'text-rose-500' : 'text-amber-500'}`}
                    />
                    <Link className="text-primary hover:underline" to={`/workbench/stock/${todo.code}?as_of=${data.as_of}`}>
                      {todo.code}
                    </Link>
                    {todo.name ? <span className="text-foreground">{todo.name}</span> : null}
                    <span className="text-muted-foreground">{todo.hypothesis_key}</span>
                    <span className="text-xs text-muted-foreground">到期 {todo.due ?? '未设置'}</span>
                    {todo.pending_decision ? (
                      <span className="text-xs text-amber-600">待确认要不要跟</span>
                    ) : todo.overdue_days ? (
                      <span className="text-xs text-rose-600">逾期 {todo.overdue_days} 天</span>
                    ) : null}
                    {todo.overdue_count ? (
                      <span className="text-xs text-muted-foreground">已记 {todo.overdue_count} 次</span>
                    ) : null}
                    {todo.pinned ? <Badge variant="warning">已降频</Badge> : null}
                    {todo.case_id ? (
                      <span className="ml-auto flex shrink-0 items-center gap-1">
                        <button
                          type="button"
                          className="rounded border border-emerald-300 px-1.5 py-0.5 text-xs text-emerald-700 hover:bg-emerald-50 disabled:opacity-40"
                          disabled={actingCase === todo.case_id}
                          onClick={() => void runCaseAction(todo.case_id as number, 'track', '确认跟')}
                        >
                          跟
                        </button>
                        <button
                          type="button"
                          className="rounded border border-border px-1.5 py-0.5 text-xs hover:bg-accent disabled:opacity-40"
                          disabled={actingCase === todo.case_id}
                          onClick={() => void runCaseAction(todo.case_id as number, 'snooze', '延后 7 天')}
                        >
                          延后
                        </button>
                        <button
                          type="button"
                          className="rounded border border-rose-300 px-1.5 py-0.5 text-xs text-rose-700 hover:bg-rose-50 disabled:opacity-40"
                          disabled={actingCase === todo.case_id}
                          onClick={() => void runCaseAction(todo.case_id as number, 'close', '关闭')}
                        >
                          关
                        </button>
                      </span>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card title="⑨ 研究案跨日观察（旧案变化 / 结果 / 在等什么）">
            {data.sections.research_observe?.status === 'pending' ? (
              <p className="text-sm text-muted-foreground">
                {data.sections.research_observe?.reason ?? '还没有观察产物，运行 scripts/observe_research_tracks.py'}
              </p>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  观察日 {data.sections.research_observe?.as_of ?? '—'}
                  {data.sections.research_observe?.previous_as_of
                    ? ` · 对比 ${data.sections.research_observe.previous_as_of}`
                    : ' · 首次观察'}
                  {' · '}观察 {data.sections.research_observe?.observed ?? 0} 案
                  {' · '}跑满 T+20 {data.sections.research_observe?.matured ?? 0} 案
                  {' · '}本轮有变化 {data.sections.research_observe?.changed ?? 0} 案
                  {(data.sections.research_observe?.quiescent_total ?? 0) > 0
                    ? ` · 已降频 ${data.sections.research_observe?.quiescent_total} 案（周查）`
                    : ''}
                </p>
                {(data.sections.research_observe?.rows ?? []).length === 0 ? (
                  <p className="mt-2 text-sm text-muted-foreground">
                    本轮没有可观察的案（新案建好后，下一次后处理才会进观察）。
                  </p>
                ) : (
                  <table className="mt-2 w-full text-left text-xs">
                    <thead>
                      <tr className="text-muted-foreground">
                        <th className="py-1">代码</th>
                        <th>事件日</th>
                        <th className="text-right">T+5</th>
                        <th className="text-right">较上轮</th>
                        <th className="text-right">T+20</th>
                        <th className="text-right">回撤</th>
                        {data.sections.research_observe?.external_comment?.status === 'ok' ? (
                          <th className="text-right">关注</th>
                        ) : null}
                        <th>质量</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(data.sections.research_observe?.rows ?? []).slice(0, 8).map((row) => (
                        <tr key={`${row.code}-${row.event_date}`} className="border-t border-border/50">
                          <td className="py-1">
                            <Link
                              className="text-primary hover:underline"
                              to={`/workbench/stock/${row.code}?as_of=${data.as_of}`}
                            >
                              {row.code}
                            </Link>
                            {row.name ? <span className="ml-1">{row.name}</span> : null}
                          </td>
                          <td>{row.event_date ?? '—'}</td>
                          <td className="text-right">{pctRaw(row.ret5_pct)}</td>
                          <td className="text-right">
                            {row.delta_ret5_pct === null || row.delta_ret5_pct === undefined
                              ? '—'
                              : pctRaw(row.delta_ret5_pct)}
                          </td>
                          <td className="text-right">{pctRaw(row.ret20_pct)}</td>
                          <td className="text-right">{pctRaw(row.max_drawdown_pct)}</td>
                          {data.sections.research_observe?.external_comment?.status === 'ok' ? (
                            <td className="text-right" title={`机构参与度 ${row.inst_participation ?? '—'}`}>
                              {row.attention === null || row.attention === undefined ? '—' : row.attention.toFixed(0)}
                            </td>
                          ) : null}
                          <td className="text-muted-foreground">{row.quality ?? '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
                {(data.sections.research_observe?.waiting ?? []).length > 0 ? (
                  <div className="mt-3">
                    <p className="text-xs font-medium">在等什么（还没到复核日）</p>
                    <ul className="mt-1 space-y-1 text-xs text-muted-foreground">
                      {(data.sections.research_observe?.waiting ?? []).slice(0, 5).map((item) => (
                        <li key={`${item.track_id}-${item.hypothesis_key}`}>
                          <span className="text-foreground">{item.code}</span>
                          {item.name ? <span className="ml-1">{item.name}</span> : null} 下次看 {item.due ?? '未设置'}
                          {item.invalidation ? ` · 失效条件：${item.invalidation}` : ''}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
                <p className="mt-2 text-xs text-muted-foreground">{data.sections.research_observe?.limitation}</p>
                {data.sections.research_observe?.external_comment?.status === 'ok' ? (
                  <p className="mt-1 text-xs text-muted-foreground">
                    关注度来自千股千评 {data.sections.research_observe.external_comment.trade_date ?? ''}，
                    只作参照，不参与判定（机构参与度见悬停）。
                  </p>
                ) : null}
              </>
            )}
          </Card>

          <Card title="⑩ 今日触发扫描（超跌 / 横盘 / 走强）">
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
                  {' · '}资金逆势接 {data.sections.trigger_scan?.counts?.flow_dip ?? 0}
                  {' · '}急涨急跌止跌 {data.sections.trigger_scan?.counts?.crash_stall ?? 0}
                  {' · '}深跌跌不动 {data.sections.trigger_scan?.counts?.slide_stall ?? 0}
                  {(data.sections.trigger_scan?.extreme_counts?.slide_stall ?? 0) > 0
                    ? `（极值 ${data.sections.trigger_scan?.extreme_counts?.slide_stall}）`
                    : ''}
                  {' · '}横盘 {data.sections.trigger_scan?.counts?.stall ?? 0}
                  {' · '}走强 {data.sections.trigger_scan?.counts?.breakout ?? 0}
                  {' · '}待确认 {data.sections.trigger_scan?.counts?.breakout_pending ?? 0}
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
                        <Link className="text-primary hover:underline" to={`/workbench/stock/${item.code}?as_of=${data.as_of}`}>
                          {item.code}
                        </Link>
                        {item.name ? ` ${item.name}` : ''}
                        {` 续强 ${pctRaw(item.chg_pct)} · 净买入 ${item.lhb_net_wan ?? '—'} 万`}
                      </li>
                    ))}
                  </ul>
                ) : null}
                {(['breakout', 'breakout_pending', 'flow_dip', 'crash_stall', 'slide_stall', 'stall'] as const).map((name) => {
                  const rows = data.sections.trigger_scan?.items?.[name] ?? [];
                  if (rows.length === 0) return null;
                  const label =
                    name === 'breakout'
                      ? '走强（大票/有业绩）'
                      : name === 'breakout_pending'
                        ? '走强待确认（次日须续强+大单）'
                        : name === 'flow_dip'
                          ? '资金逆势接（观察池：龙虎榜在买但还没企稳，等次日不破前低再做）'
                          : name === 'crash_stall'
                            ? '急涨急跌后止跌（10 日级超跌，次日博反弹）'
                          : name === 'slide_stall'
                            ? '跌太多后跌不动（3-5 日看反弹）'
                            : '横盘跌不动';
                  return (
                    <div key={name} className="mt-3">
                      <p className="text-xs font-medium">{label}</p>
                      <div className="mt-1 max-h-60 overflow-y-auto">
                        <ul className="flex flex-col gap-y-0.5 text-xs text-muted-foreground">
                          {rows.slice(0, 100).map((item, index) => (
                            <li key={`${name}-${item.code}`} className="flex items-baseline gap-2">
                              <span className="w-6 shrink-0 text-right text-[10px] text-muted-foreground">
                                {index + 1}
                              </span>
                              <Link
                                className="text-primary hover:underline"
                                to={`/workbench/stock/${item.code}?as_of=${data.as_of}`}
                              >
                                {item.code}
                              </Link>
                              {item.name ? (
                                <span className="shrink-0 text-foreground">{item.name}</span>
                              ) : null}
                              <span className="shrink-0 text-[10px] text-muted-foreground">{item.board}</span>
                              {name !== 'flow_dip' && item.cross === 'flow+oversold' ? (
                                <span className="shrink-0 text-[10px] font-medium text-rose-600" title="同期龙虎榜净买/机构净买达标：超跌 × 资金 交叉">
                                  ×资金
                                </span>
                              ) : null}
                              {name === 'flow_dip'
                                ? ` 起涨 +${item.run_up_pct ?? '—'}% → 跌 ${pctRaw(item.drop_pct)}（${item.drop_days ?? '—'} 日）· 榜净 ${item.lhb_net_wan ?? '—'} 万 · 机构 ${item.lhb_inst_wan ?? '—'} 万 · ${item.lhb_days ?? '—'} 次上榜 · 市值 ${item.nmc_yi ?? '—'} 亿`
                                : null}
                              {name === 'crash_stall'
                                ? ` 起涨 +${item.run_up_pct ?? '—'}% → 峰后 ${pctRaw(item.drop_pct)}（${item.drop_days ?? '—'} 日）· 昨 ${pctRaw(item.stall_pct)} · 市值 ${item.nmc_yi ?? '—'} 亿 · 换手 ${item.turn20_pct ?? '—'}%`
                                : null}
                              {name === 'slide_stall'
                                ? ` 40 日 ${pctRaw(item.drawdown_pct)} · 20 日 ${pctRaw(item.chg20_pct)} · 阴跌 ${item.up_days20 ?? '—'}/20 · 市值 ${item.nmc_yi ?? '—'} 亿 · 换手 ${item.turn20_pct ?? '—'}%${item.severity === 'extreme' ? ' · 极值' : ''}`
                                : null}
                              {name === 'stall' ? ` 振幅 ${pctRaw(item.range_pct)}` : null}
                              {name === 'breakout' || name === 'breakout_pending'
                                ? ` 量比 ${item.volume_ratio ?? '—'} / 涨 ${pctRaw(item.chg_pct)} / 均额 ${item.amt20_wan ?? '—'} 万`
                                : null}
                            </li>
                          ))}
                        </ul>
                      </div>
                      <p className="mt-1 text-[10px] text-muted-foreground">
                        显示前 {Math.min(rows.length, 100)} / 共 {data.sections.trigger_scan?.counts?.[name] ?? rows.length} 只
                      </p>
                    </div>
                  );
                })}
                {(data.sections.trigger_scan?.limitations ?? []).map((item) => (
                  <p key={item} className="mt-2 text-xs text-muted-foreground">
                    {item}
                  </p>
                ))}
              </>
            )}
          </Card>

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
