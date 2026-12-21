import { Link } from 'react-router-dom';
import type { WorkbenchFocusRow, WorkbenchHome, WorkbenchShortlist, WorkbenchStockRisk } from '../../api/workbench';
import { StockRiskBadge } from './StockRiskBadge';
import { focusReasonText } from '../../pages/workbenchDisplay';

const SOURCE_LABELS = { focus_pool: '聚焦池', strategy_picks: '策略矩阵观察', strong_watch: '强势观察' };
const LEGACY_PREVIEW_LIMIT = 3;

function focusStructureRisk(row: WorkbenchFocusRow): string | null {
  if (row.in_structure === true) return null;
  if (row.structure_missing_ma20 || row.structure_state === 'missing_ma20') return 'MA20 数据缺失';
  if (row.structure_state === 'below_ma20' && typeof row.dist_ma20 === 'number') {
    return `结构未确认：低于 MA20 ${Math.abs(row.dist_ma20 * 100).toFixed(1)}%`;
  }
  if (row.structure_state === 'underperform' && typeof row.excess20_pp === 'number') {
    const sign = row.excess20_pp > 0 ? '+' : '';
    return `结构未确认：20 日超额 ${sign}${row.excess20_pp.toFixed(1)}pp`;
  }
  if (row.structure_state === 'missing') return '结构数据缺失';
  return row.in_structure === false ? '结构未确认' : null;
}

export function ReviewShortlist({ data, contextDate, risks }: { data: WorkbenchHome; contextDate: string; risks?: Record<string, WorkbenchStockRisk> }) {
  const day = data.review_as_of ?? data.as_of;
  const { review_shortlist: shortlist, focus_pool: focus } = data.sections;
  const current = shortlist?.as_of === day ? shortlist : undefined;
  const ai = current?.mode === 'ai';
  const focusRows = (focus?.status === 'ok' || focus?.status === 'degraded')
    && !focus.stale && focus.as_of === day ? focus.rows ?? [] : [];
  // 兼容尚无初筛字段的旧快照；明确弃选的 AI 空名单不能用规则补满。
  const rows: WorkbenchShortlist['rows'] = current?.rows ?? focusRows
    .filter((row) => !/ST|退/i.test((row.name ?? '').replaceAll(' ', '')))
    .slice(0, LEGACY_PREVIEW_LIMIT)
    .map((row) => {
      const evidence = [...(row.reasons ?? [])];
      const risks = [];
      if (typeof row.change_pct === 'number' && Number.isFinite(row.change_pct)) {
        evidence.push(`当日 ${row.change_pct > 0 ? '+' : ''}${row.change_pct.toFixed(1)}%`);
      }
      if ((row.net_buy ?? 0) < 0) risks.push('龙虎榜净卖');
      const structureRisk = focusStructureRisk(row);
      if (structureRisk) risks.push(structureRisk);
      return { code: row.code, name: row.name, sources: ['focus_pool'], evidence, risks };
    });

  return (
    <section aria-label="优先核查" className="mt-4 border-t border-border pt-3">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="text-base font-semibold text-foreground">优先核查</h3>
        <span className="text-xs text-muted-foreground">
          {ai ? `AI 初筛 · 同日候选去重后 ${current.candidate_count} 只，保留 ${rows.length} 只`
            : '规则预览 · AI 初筛未生成'}
        </span>
        {focusRows.length ? (
          <a
            className="ml-auto text-xs text-primary hover:underline"
            href="#focus-pool"
            onClick={() => {
              const pool = document.getElementById('focus-pool');
              if (pool instanceof HTMLDetailsElement && !pool.open) {
                // 列表在展开后才挂载，等页面有足够高度后再对齐锚点。
                pool.addEventListener('toggle', () => {
                  requestAnimationFrame(() => pool.scrollIntoView?.({ block: 'start' }));
                }, { once: true });
                pool.open = true;
              }
            }}
          >
            查看聚焦池（{focusRows.length} 只）
          </a>
        ) : null}
      </div>
      <details className="mt-1 text-xs text-muted-foreground">
        <summary className="cursor-pointer">
          怎么排的：{ai ? 'AI 从同日聚焦池、策略矩阵观察预览、强势观察去重候选中选 0～3 只'
            : 'AI 初筛未生成时，按同日聚焦池原顺序取前 3 只'}；只安排核查顺序，不改评分
        </summary>
        <p className="mt-1 leading-relaxed">
          {ai
            ? 'AI 只返回候选编号，依据和风险仍来自本地名单与线索。'
            : 'AI 初筛由夜间最终首页生成；打开页面、切换日期或点「重算」不会临时调用模型。'}
          聚焦池是「任一维度命中即可入围、加权排序」：注意力（人气榜/飙升榜/主线概念）＋资金（龙虎榜净买/涨停主动性）＋结构（20 日跑赢全市场中位且站稳 MA20），不是三线同时确认。「留意」表示该维度缺确认或已有风险，不等于已经排除；催化是否确认看「上涨线索」时间线，找不到前置证据或只有同题材联动时就如实写未确认，不拿行业稿硬凑。
        </p>
      </details>
      {rows.length ? (
        <ul className="mt-1 divide-y divide-border/60 text-sm">
          {rows.map((row) => (
            <li key={row.code} className="grid gap-x-4 gap-y-1 py-2 last:pb-0 lg:grid-cols-[10rem_1fr_minmax(9rem,22%)] lg:items-center">
              <div className="flex flex-wrap items-baseline gap-x-2 lg:block">
                <Link
                  className="font-semibold text-primary hover:underline"
                  to={`/workbench/stock/${row.code}?as_of=${data.as_of}&date=${contextDate}`}
                >
                  {row.name || row.code}
                  {row.name ? <span className="ml-2 text-xs font-normal text-muted-foreground tabular-nums">{row.code}</span> : null}
                </Link>
                <StockRiskBadge risk={risks?.[row.code]} className="ml-1 align-middle" />
                <p className="text-xs text-muted-foreground">{row.sources.map((source) => SOURCE_LABELS[source]).join(' · ')}</p>
              </div>
              <p className="text-sm leading-relaxed">{row.evidence.map(focusReasonText).join(' · ')}</p>
              {row.risks.length ? (
                <p className="text-xs leading-relaxed text-warning">留意：{row.risks.join('、')}</p>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-2 text-sm text-muted-foreground">
          {ai ? '本次没有需要优先核查的候选，完整名单仍可展开。' : '暂无当日聚焦池候选，不沿用其他日期的名单。'}
        </p>
      )}
    </section>
  );
}
