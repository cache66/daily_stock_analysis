import { describe, expect, it } from 'vitest';
import { calculateMovingAverage, normalizeKlineBars } from '../kline';

describe('kline 工具', () => {
  it('过滤无效 OHLC、按日期升序并补齐缺失成交量', () => {
    const bars = normalizeKlineBars([
      { date: '2026-12-03', open: 10, high: 11, low: 9, close: 10.5, volume: 100 },
      { date: '2026-12-01', open: 8, high: null, low: 7, close: 8.5, volume: 50 },
      { date: '2026-12-02', open: 9, high: 10, low: 8.5, close: 9.5, volume: null },
    ]);
    expect(bars.map((bar) => bar.date)).toEqual(['2026-12-02', '2026-12-03']);
    expect(bars[0].volume).toBe(0);
  });

  it('按收盘价滚动计算均线，预热不足周期时不输出', () => {
    const bars = normalizeKlineBars([
      { date: '2026-12-01', open: 1, high: 1, low: 1, close: 10, volume: 1 },
      { date: '2026-12-02', open: 1, high: 1, low: 1, close: 12, volume: 1 },
      { date: '2026-12-03', open: 1, high: 1, low: 1, close: 14, volume: 1 },
      { date: '2026-12-04', open: 1, high: 1, low: 1, close: 16, volume: 1 },
      { date: '2026-12-05', open: 1, high: 1, low: 1, close: 18, volume: 1 },
    ]);
    const ma3 = calculateMovingAverage(bars, 3);
    expect(ma3).toEqual([
      { date: '2026-12-03', value: 12 },
      { date: '2026-12-04', value: 14 },
      { date: '2026-12-05', value: 16 },
    ]);
    expect(calculateMovingAverage(bars, 6)).toEqual([]);
  });
});
