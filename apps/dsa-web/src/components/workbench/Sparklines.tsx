import type React from 'react';

/** 收盘折线：旧触发快照没有 OHLC 时使用。A 股口径红涨绿跌。 */
export const Sparkline: React.FC<{ points?: number[] }> = ({ points }) => {
  if (!points || points.length < 2) return null;
  const width = 88;
  const height = 26;
  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = max - min || 1;
  const path = points
    .map((value, index) => {
      const x = (index / (points.length - 1)) * width;
      const y = height - ((value - min) / span) * height;
      return `${index === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
  const up = points[points.length - 1] >= points[0];
  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      className={up ? 'shrink-0 text-rose-500' : 'shrink-0 text-emerald-500'}
      aria-hidden="true"
    >
      <path d={path} fill="none" stroke="currentColor" strokeWidth={1.5} />
    </svg>
  );
};

/** 近 30 个交易日日 K（2026-12-21 从 20 根放宽）：不画日期轴，只按红涨绿跌看每日形态。 */
export const CandleSparkline: React.FC<{
  bars?: Array<[number, number, number, number]>;
  testId?: string;
  compact?: boolean;
}> = ({ bars, testId = 'candle-spark', compact = false }) => {
  if (!bars || bars.length < 2) return null;
  const width = compact ? 108 : 168;
  const height = compact ? 24 : 34;
  const low = Math.min(...bars.map(([, , candleLow]) => candleLow));
  const high = Math.max(...bars.map(([, candleHigh]) => candleHigh));
  const span = high - low || 1;
  const padding = 2;
  const slot = (width - padding * 2) / bars.length;
  const bodyWidth = Math.max(1.2, slot * 0.55);
  const y = (value: number) => height - 1 - ((value - low) / span) * (height - 2);
  return (
    <svg
      data-testid={testId}
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      className="shrink-0"
      role="img"
      aria-label="近 30 个交易日 K 线"
    >
      {bars.map(([open, candleHigh, candleLow, close], index) => {
        const center = padding + (index + 0.5) * slot;
        const openY = y(open);
        const closeY = y(close);
        const up = close >= open;
        return (
          <g key={index} className={up ? 'text-rose-500' : 'text-emerald-500'}>
            <line
              x1={center}
              x2={center}
              y1={y(candleHigh)}
              y2={y(candleLow)}
              stroke="currentColor"
              strokeWidth={0.8}
            />
            <rect
              x={center - bodyWidth / 2}
              y={Math.min(openY, closeY)}
              width={bodyWidth}
              height={Math.max(1, Math.abs(openY - closeY))}
              fill="currentColor"
            />
          </g>
        );
      })}
    </svg>
  );
};
