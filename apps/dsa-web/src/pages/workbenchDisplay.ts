import type { WorkbenchTriggerItem } from '../api/workbench';

/** ST / *ST 风险警示股：个股快讯与风险摘要统一剔除。 */
export function isStStockName(name?: string | null): boolean {
  return String(name ?? '').replace(/\s+/g, '').toUpperCase().includes('ST');
}

/** 龙虎榜只做辅助证据：净买/净卖到 1 亿才在行内出一枚短标签，明细收进 title。 */
export const LHB_TAG_MIN_WAN = 10000;

/** 万级金额降噪：满亿改写成「亿」，否则保留整数「万」。 */
export function wanText(value: number): string {
  const abs = Math.abs(value);
  if (abs >= LHB_TAG_MIN_WAN) return `${(value / LHB_TAG_MIN_WAN).toFixed(2)}亿`;
  return `${Math.round(value)}万`;
}

/** 龙虎榜方向标签：只回答资金买卖方向，不铺金额串。 */
export function lhbTag(netWan?: number | null): { label: string; tone: 'buy' | 'sell' } | null {
  if (netWan == null || Math.abs(netWan) < LHB_TAG_MIN_WAN) return null;
  return netWan > 0 ? { label: '资金买', tone: 'buy' } : { label: '资金卖', tone: 'sell' };
}

/** 东财涨停统计「6/4」= 6 天 4 板；连续涨停（1/1、2/2）不重复标一遍。 */
export function limitStatText(stat?: string | null): string | null {
  const [days, boards] = (stat ?? '').split('/').map(Number);
  if (!Number.isFinite(days) || !Number.isFinite(boards) || days <= boards) return null;
  return `${days}天${boards}板`;
}

const LHB_REASON_RE = /^龙虎榜(净买|净卖)\s*(-?\d+(?:\.\d+)?)\s*万$/;

/** ⑥ 的进池理由里，龙虎榜收成一条方向 + 金额，并把 6 位数的「万」统一成「亿」。 */
export function focusReasonText(reason: string): string {
  const match = LHB_REASON_RE.exec(reason.trim());
  if (!match) return reason;
  const value = Number(match[2]);
  const selling = match[1] === '净卖' || value < 0;
  return `资金${selling ? '卖' : '买'} ${wanText(Math.abs(value))}`;
}

/** 小涨连绵的龙虎榜证据：只留一条方向性事实，机构/港资/席位明细不再铺开。 */
export function slowClimbFlowText(item: Pick<WorkbenchTriggerItem, 'lhb_net_wan'>): string {
  if (item.lhb_net_wan == null) return '';
  return `龙虎榜 ${item.lhb_net_wan > 0 ? '净买' : '净卖'} ${wanText(Math.abs(item.lhb_net_wan))}`;
}

export function safeUrl(url: string | null): string | undefined {
  if (!url) return undefined;
  try {
    const parsed = new URL(url);
    return ['http:', 'https:'].includes(parsed.protocol) ? url : undefined;
  } catch {
    return undefined;
  }
}
