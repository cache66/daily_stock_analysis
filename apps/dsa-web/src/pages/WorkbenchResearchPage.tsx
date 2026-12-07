import type React from 'react';
import { useCallback, useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { CalendarDays, RefreshCw } from 'lucide-react';
import { AppPage, Badge, Card, Loading, PageHeader } from '../components/common';
import { workbenchApi, type WorkbenchHome } from '../api/workbench';
import { useTrackReviewActions } from '../hooks/useTrackReviewActions';
import { useWorkbenchBack } from '../hooks/useWorkbenchBack';
import { TrackReviewActions, TrackReviewFeedback } from '../components/workbench/TrackReviewActions';

function pctRaw(value?: number | null, digits = 2): string {
  if (value === null || value === undefined) return '—';
  return `${value.toFixed(digits)}%`;
}

/**
 * 研究案跟踪（原工作台 ⑨ 卡片）。
 *
 * 2026-11-27 从每日复盘页搬出来：首页要回答「今天盯谁」，研究案回答的是
 * 「我之前的假设现在怎么样了」，两者节奏不同（前者每天变，后者按复核日推进）。
 * 放在首页时它长期显示「本轮有变化 0 案」，反而挤掉真正要看的票。
 */
const WorkbenchResearchPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const goBack = useWorkbenchBack();
  const date = searchParams.get('date') ?? '';
  const [data, setData] = useState<WorkbenchHome | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actingCase, setActingCase] = useState<number | null>(null);
  const [lastAction, setLastAction] = useState<
    { caseId: number; actionId: string; label: string; count: number } | null
  >(null);

  const load = useCallback(
    async (force = false) => {
      setLoading(true);
      setError(null);
      try {
        setData(await workbenchApi.getHome(date || undefined, force));
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : String(exc));
      } finally {
        setLoading(false);
      }
    },
    [date],
  );

  useEffect(() => {
    void load();
  }, [load]);

  const trackActions = useTrackReviewActions(() => load(true));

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

  const observe = data?.sections.research_observe;
  const todos = data?.sections.todos ?? [];
  const rows = observe?.rows ?? [];
  const changed = observe?.changed_rows ?? [];
  const contextDate = date || data?.review_as_of || data?.as_of || '';

  return (
    <AppPage>
      <PageHeader
        title="研究案跟踪"
        description="我之前的假设现在怎么样了：只看有变化的，其它按复核日排队"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <CalendarDays className="h-4 w-4 shrink-0 text-muted-foreground" />
            <input
              type="date"
              value={date || data?.review_as_of || data?.as_of || ''}
              onChange={(event) => {
                const next = event.target.value;
                setSearchParams(next ? { date: next } : {});
              }}
              className="rounded-md border border-input bg-background px-2 py-1 text-sm"
              aria-label="切换交易日"
            />
            <button
              type="button"
              onClick={() => void load(true)}
              className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-input px-2 py-1 text-sm hover:bg-accent"
            >
              <RefreshCw className="h-3.5 w-3.5" /> 重算
            </button>
            <Link
              className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-input px-2 py-1 text-sm text-primary hover:bg-accent"
              to={`/workbench${contextDate ? `?date=${contextDate}` : ''}`}
              onClick={goBack}
            >
              返回每日复盘
            </Link>
          </div>
        }
      />

      {loading ? (
        <Loading />
      ) : error ? (
        <Card title="加载失败">
          <p className="text-sm text-rose-600">{error}</p>
        </Card>
      ) : (
        <>
          {observe?.status === 'pending' ? (
            <Card title="还没有观察产物">
              <p className="text-sm text-muted-foreground">
                {observe?.reason ?? '运行 scripts/observe_research_tracks.py'}
              </p>
            </Card>
          ) : (
            <>
              <Card title="收益有变化的样本">
                <p className="text-xs text-muted-foreground">
                  观察日 {observe?.as_of ?? '—'}
                  {observe?.previous_as_of ? ` · 对比 ${observe.previous_as_of}` : ' · 首次观察'}
                  {' · '}本轮观察覆盖 {observe?.total ?? 0} 条样本
                  {' · '}跑满 T+20 {observe?.matured ?? 0} 条
                  {' · '}较上轮有变化 {observe?.changed ?? 0} 条（T+5／T+20 任一收益变化）
                  {(observe?.quiescent_total ?? 0) > 0
                    ? ` · 已降频 ${observe?.quiescent_total} 案（周查）`
                    : ''}
                </p>
                {changed.length === 0 ? (
                  <p className="mt-2 text-sm text-muted-foreground">
                    {(observe?.changed ?? 0) > 0
                      ? '变化统计已返回，明细暂未返回，请重算刷新。'
                      : observe?.previous_as_of
                        ? '本轮观察覆盖的样本没有收益变化；假设是否仍成立，按复核日核验。'
                        : '首次观察，尚无上一轮可比较。'}
                  </p>
                ) : (
                  <>
                    <p className="mt-1 text-xs text-muted-foreground">变化明细展示 {changed.length} / {observe?.changed ?? 0} 条；差值单位为百分点。</p>
                    <div className="overflow-x-auto">
                      <table className="mt-2 w-full min-w-[640px] text-left text-xs">
                        <thead>
                          <tr className="text-muted-foreground">
                            <th className="py-1">代码</th>
                            <th>事件日</th>
                            <th className="text-right">T+5</th>
                            <th className="text-right">T+5 变化</th>
                            <th className="text-right">T+20</th>
                            <th className="text-right">T+20 变化</th>
                            <th>质量</th>
                          </tr>
                        </thead>
                        <tbody>
                          {changed.map((row) => (
                            <tr key={`changed-${row.code}-${row.event_date}`} className="border-t border-border/50">
                              <td className="py-1">
                                <Link
                                  className="text-primary hover:underline"
                                  to={`/workbench/stock/${row.code}?as_of=${data?.as_of ?? ''}&date=${contextDate}`}
                                >
                                  {row.code}
                                </Link>
                                {row.name ? <span className="ml-1">{row.name}</span> : null}
                              </td>
                              <td className="text-muted-foreground">{row.event_date ?? '—'}</td>
                              <td className="text-right">{pctRaw(row.ret5_pct)}</td>
                              <td
                                className={`text-right ${(row.delta_ret5_pct ?? 0) >= 0 ? 'text-rose-600' : 'text-emerald-600'}`}
                              >
                                {row.delta_ret5_pct?.toFixed(2) ?? '—'}
                              </td>
                              <td className="text-right">{pctRaw(row.ret20_pct)}</td>
                              <td className="text-right">{row.delta_ret20_pct?.toFixed(2) ?? '—'}</td>
                              <td className="text-muted-foreground">{row.quality ?? '—'}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </>
                )}
              </Card>

              <Card title={`观察明细（展示 ${rows.length} / ${observe?.total ?? 0} 条）`}>
                {rows.length === 0 ? (
                  <p className="text-sm text-muted-foreground">
                    本轮没有可观察的样本（新建跟踪后，下一次后处理才会进观察）。
                  </p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[720px] text-left text-xs">
                      <thead>
                        <tr className="text-muted-foreground">
                          <th className="py-1">代码</th>
                          <th>事件日</th>
                          <th className="text-right">T+5</th>
                          <th className="text-right">较上轮（百分点）</th>
                          <th className="text-right">T+20</th>
                          <th className="text-right">回撤</th>
                          <th className="text-right">关注</th>
                          <th>质量</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((row) => (
                          <tr key={`${row.code}-${row.event_date}`} className="border-t border-border/50">
                            <td className="py-1">
                              <Link
                                className="text-primary hover:underline"
                                to={`/workbench/stock/${row.code}?as_of=${data?.as_of ?? ''}&date=${contextDate}`}
                              >
                                {row.code}
                              </Link>
                              {row.name ? <span className="ml-1">{row.name}</span> : null}
                            </td>
                            <td className="text-muted-foreground">{row.event_date ?? '—'}</td>
                            <td className="text-right">{pctRaw(row.ret5_pct)}</td>
                            <td className="text-right">{row.delta_ret5_pct?.toFixed(2) ?? '—'}</td>
                            <td className="text-right">{pctRaw(row.ret20_pct)}</td>
                            <td className="text-right">{pctRaw(row.max_drawdown_pct)}</td>
                            <td className="text-right">
                              {row.attention === null || row.attention === undefined
                                ? '—'
                                : row.attention.toFixed(0)}
                            </td>
                            <td className="text-muted-foreground">{row.quality ?? '—'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                <p className="mt-2 text-xs text-muted-foreground">{observe?.limitation}</p>
                {observe?.external_comment?.status === 'ok' ? (
                  <p className="mt-1 text-xs text-muted-foreground">
                    关注度来自千股千评 {observe.external_comment.trade_date ?? ''}，只作参照，不参与判定。
                  </p>
                ) : null}
              </Card>
            </>
          )}
          <Card title={`待确认／到期复核（${todos.length} 只）`}>
            <TrackReviewFeedback actions={trackActions} />
            {(observe?.overdue_summary?.cases ?? 0) > 0 ? (
              <p className="mb-2 text-xs text-rose-600">
                到期未复核 {observe?.overdue_summary?.cases} 案，最老到期日{' '}
                {observe?.overdue_summary?.oldest_due ?? '—'}
                {observe?.overdue_summary?.note ? `（${observe.overdue_summary.note}）` : ''}
              </p>
            ) : null}
            {lastAction ? (
              <div className="mb-2 flex items-center gap-2 rounded border border-emerald-200 bg-emerald-50 px-2 py-1 text-xs text-emerald-800">
                <span>
                  已对案 {lastAction.caseId} 执行「{lastAction.label}」（{lastAction.count} 条样本）
                </span>
                <button type="button" className="underline" onClick={() => void undoLastAction()}>
                  撤销
                </button>
                <button
                  type="button"
                  className="ml-auto text-muted-foreground"
                  onClick={() => setLastAction(null)}
                >
                  忽略
                </button>
              </div>
            ) : null}
            {todos.length === 0 ? (
              <p className="text-sm text-muted-foreground">没有到期的复核事项。</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {todos.map((todo) => (
                  <li
                    key={`${todo.track_id ?? todo.code}-${todo.hypothesis_key}`}
                    className="flex flex-wrap items-center gap-2"
                  >
                    <Link
                      className="text-primary hover:underline"
                      to={`/workbench/stock/${todo.code}?as_of=${data?.as_of ?? ''}&date=${contextDate}`}
                    >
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
                    {(todo.review_tracks ?? []).map((track) => (
                      <span key={track.track_id} className="flex w-full flex-wrap items-center gap-2 pl-3">
                        <span className="text-xs text-muted-foreground">这条假设：{track.hypothesis_key}</span>
                        <TrackReviewActions track={track} actions={trackActions} />
                      </span>
                    ))}
                  </li>
                ))}
              </ul>
            )}
          </Card>

          {(observe?.waiting ?? []).length > 0 ? (
            <Card title={`在等什么（${(observe?.waiting ?? []).length} 条还没到复核日）`}>
              <ul className="space-y-1 text-xs text-muted-foreground">
                {(observe?.waiting ?? []).map((item) => (
                  <li key={`${item.track_id}-${item.hypothesis_key}`}>
                    <span className="text-foreground">{item.code}</span>
                    {item.name ? <span className="ml-1">{item.name}</span> : null} 下次看{' '}
                    {item.due ?? '未设置'}
                    {item.invalidation ? ` · 失效条件：${item.invalidation}` : ''}
                    {(item.review_tracks ?? []).map((track) => (
                      <div key={track.track_id} className="mt-1 flex flex-wrap items-center gap-2">
                        <span>这条假设：{track.hypothesis_key}</span>
                        <TrackReviewActions track={track} actions={trackActions} />
                      </div>
                    ))}
                  </li>
                ))}
              </ul>
            </Card>
          ) : null}
        </>
      )}
    </AppPage>
  );
};

export default WorkbenchResearchPage;
