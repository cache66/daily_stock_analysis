import type { WorkbenchBar } from '../api/workbench';

export type NormalizedKlineBar = {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
};

export function normalizeKlineBars(bars: WorkbenchBar[]): NormalizedKlineBar[] {
  return [...bars]
    .filter(
      (bar): bar is WorkbenchBar & { open: number; high: number; low: number; close: number } =>
        typeof bar.open === 'number'
        && Number.isFinite(bar.open)
        && typeof bar.high === 'number'
        && Number.isFinite(bar.high)
        && typeof bar.low === 'number'
        && Number.isFinite(bar.low)
        && typeof bar.close === 'number'
        && Number.isFinite(bar.close),
    )
    .map((bar) => ({
      date: bar.date,
      open: bar.open,
      high: bar.high,
      low: bar.low,
      close: bar.close,
      volume: typeof bar.volume === 'number' && Number.isFinite(bar.volume) ? bar.volume : 0,
    }))
    .sort((left, right) => left.date.localeCompare(right.date));
}

export function calculateMovingAverage(
  bars: NormalizedKlineBar[],
  period: number,
): Array<{ date: string; value: number }> {
  if (period <= 0 || bars.length < period) return [];
  const output: Array<{ date: string; value: number }> = [];
  let sum = 0;
  for (let index = 0; index < bars.length; index += 1) {
    sum += bars[index].close;
    if (index >= period) {
      sum -= bars[index - period].close;
    }
    if (index >= period - 1) {
      output.push({ date: bars[index].date, value: sum / period });
    }
  }
  return output;
}
