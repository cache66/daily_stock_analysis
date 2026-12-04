import { describe, expect, it } from 'vitest';
import { focusReasonText, lhbTag, limitStatText, slowClimbFlowText, wanText } from './workbenchDisplay';

describe('workbenchDisplay', () => {
  it('把万级金额压成亿，读不出 6 位数', () => {
    expect(wanText(129530)).toBe('12.95亿');
    expect(wanText(4383)).toBe('4383万');
    expect(wanText(-266338)).toBe('-26.63亿');
  });

  it('龙虎榜只在过亿时给方向标签', () => {
    expect(lhbTag(4383)).toBeNull();
    expect(lhbTag(null)).toBeNull();
    expect(lhbTag(53268)).toEqual({ label: '资金买', tone: 'buy' });
    expect(lhbTag(-53268)).toEqual({ label: '资金卖', tone: 'sell' });
  });

  it('涨停统计只在非连续涨停时单独标出', () => {
    expect(limitStatText('6/4')).toBe('6天4板');
    expect(limitStatText('1/1')).toBeNull();
    expect(limitStatText('3/3')).toBeNull();
    expect(limitStatText(null)).toBeNull();
  });

  it('⑥ 进池理由里的龙虎榜压成一条方向 + 金额', () => {
    expect(focusReasonText('龙虎榜净买 129530 万')).toBe('资金买 12.95亿');
    expect(focusReasonText('龙虎榜净卖 5000 万')).toBe('资金卖 5000万');
    expect(focusReasonText('龙虎榜净买 -20000 万')).toBe('资金卖 2.00亿');
    expect(focusReasonText('人气榜第 2')).toBe('人气榜第 2');
  });

  it('小涨连绵不再铺机构/港资/席位长串', () => {
    expect(slowClimbFlowText({ lhb_net_wan: 53268 })).toBe('龙虎榜 净买 5.33亿');
    expect(slowClimbFlowText({})).toBe('');
  });
});
