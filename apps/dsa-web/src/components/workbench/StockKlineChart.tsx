import type React from 'react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTheme } from 'next-themes';
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  type Time,
} from 'lightweight-charts';
import type { WorkbenchBar } from '../../api/workbench';
import {
  calculateMovingAverage,
  normalizeKlineBars,
  type NormalizedKlineBar,
} from '../../utils/kline';

const UP_COLOR = '#ef4444';
const DOWN_COLOR = '#22c55e';
const UP_VOLUME_COLOR = 'rgba(239, 68, 68, 0.45)';
const DOWN_VOLUME_COLOR = 'rgba(34, 197, 94, 0.45)';

const MA_DEFS = [
  { period: 5, color: '#f59e0b', label: 'MA5' },
  { period: 10, color: '#38bdf8', label: 'MA10' },
  { period: 20, color: '#c084fc', label: 'MA20' },
  { period: 60, color: '#94a3b8', label: 'MA60' },
] as const;

function movingAverageAt(bars: NormalizedKlineBar[], index: number, period: number): number | null {
  if (index < period - 1) return null;
  let sum = 0;
  for (let cursor = index - period + 1; cursor <= index; cursor += 1) {
    sum += bars[cursor].close;
  }
  return sum / period;
}

function formatPrice(value: number): string {
  return value.toFixed(2);
}

function formatVolume(value: number): string {
  if (value >= 1e8) return `${(value / 1e8).toFixed(2)} 亿`;
  if (value >= 1e4) return `${(value / 1e4).toFixed(2)} 万`;
  return Math.round(value).toLocaleString('zh-CN');
}

function formatChangePct(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '—';
  const sign = value > 0 ? '+' : '';
  return `${sign}${value.toFixed(2)}%`;
}

interface StockKlineChartProps {
  bars: WorkbenchBar[];
  period: 'daily' | 'weekly' | 'monthly';
  height?: number;
  loading?: boolean;
}

export const StockKlineChart: React.FC<StockKlineChartProps> = ({
  bars,
  period,
  height = 430,
  loading = false,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const { resolvedTheme } = useTheme();
  const isDark = resolvedTheme !== 'light';
  const normalized = useMemo(() => normalizeKlineBars(bars), [bars]);
  const [hoverDate, setHoverDate] = useState<string | null>(null);

  useEffect(() => {
    const container = containerRef.current;
    if (!container || normalized.length === 0) return;

    const textColor = isDark ? '#94a3b8' : '#64748b';
    const gridColor = isDark ? 'rgba(148, 163, 184, 0.10)' : 'rgba(15, 23, 42, 0.06)';
    const borderColor = isDark ? 'rgba(148, 163, 184, 0.22)' : 'rgba(15, 23, 42, 0.12)';
    const crosshairColor = isDark ? 'rgba(148, 163, 184, 0.55)' : 'rgba(15, 23, 42, 0.35)';
    const labelBackgroundColor = isDark ? '#334155' : '#475569';

    const chart = createChart(container, {
      autoSize: true,
      height,
      layout: {
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor,
        fontSize: 11,
      },
      grid: {
        vertLines: { visible: false },
        horzLines: { color: gridColor },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: {
          color: crosshairColor,
          width: 1,
          style: LineStyle.Dashed,
          labelBackgroundColor,
        },
        horzLine: {
          color: crosshairColor,
          width: 1,
          style: LineStyle.Dashed,
          labelBackgroundColor,
        },
      },
      rightPriceScale: {
        borderColor,
        scaleMargins: { top: 0.06, bottom: 0.06 },
      },
      timeScale: {
        borderColor,
        rightOffset: 4,
        barSpacing: normalized.length > 180 ? 4 : 7,
        minBarSpacing: 0.5,
        fixLeftEdge: true,
        lockVisibleTimeRangeOnResize: true,
      },
      localization: {
        locale: 'zh-CN',
      },
    });

    const candlestickSeries = chart.addSeries(CandlestickSeries, {
      upColor: UP_COLOR,
      downColor: DOWN_COLOR,
      borderUpColor: UP_COLOR,
      borderDownColor: DOWN_COLOR,
      wickUpColor: UP_COLOR,
      wickDownColor: DOWN_COLOR,
      priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
    });
    candlestickSeries.setData(
      normalized.map((bar) => ({
        time: bar.date as Time,
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
      })),
    );

    const volumeSeries = chart.addSeries(
      HistogramSeries,
      {
        priceFormat: { type: 'volume' },
        priceScaleId: '',
        lastValueVisible: false,
        priceLineVisible: false,
      },
      1,
    );
    volumeSeries.priceScale().applyOptions({ scaleMargins: { top: 0.15, bottom: 0 } });
    volumeSeries.setData(
      normalized.map((bar) => ({
        time: bar.date as Time,
        value: bar.volume,
        color: bar.close >= bar.open ? UP_VOLUME_COLOR : DOWN_VOLUME_COLOR,
      })),
    );
    chart.panes()[1]?.setHeight(84);

    for (const definition of MA_DEFS) {
      const values = calculateMovingAverage(normalized, definition.period);
      if (values.length === 0) continue;
      const maSeries = chart.addSeries(LineSeries, {
        color: definition.color,
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
      });
      maSeries.setData(values.map((point) => ({ time: point.date as Time, value: point.value })));
    }

    const visibleCount = Math.min(120, normalized.length);
    chart.timeScale().setVisibleLogicalRange({
      from: Math.max(0, normalized.length - visibleCount),
      to: normalized.length + 2,
    });

    const handleCrosshairMove = (param: { point?: unknown; time?: unknown }) => {
      if (!param.point || typeof param.time !== 'string') {
        setHoverDate(null);
        return;
      }
      setHoverDate(param.time);
    };
    chart.subscribeCrosshairMove(handleCrosshairMove);

    return () => {
      chart.unsubscribeCrosshairMove(handleCrosshairMove);
      chart.remove();
    };
  }, [normalized, isDark, height]);

  const hoveredIndex = hoverDate ? normalized.findIndex((bar) => bar.date === hoverDate) : -1;
  const activeIndex = hoveredIndex >= 0 ? hoveredIndex : normalized.length - 1;
  const activeBar = activeIndex >= 0 ? normalized[activeIndex] : null;
  const previousClose = activeIndex > 0 ? normalized[activeIndex - 1]?.close : null;
  const changePct =
    activeBar && previousClose && previousClose !== 0
      ? ((activeBar.close - previousClose) / previousClose) * 100
      : null;
  const changeClass = changePct === null || changePct === 0
    ? 'text-muted-foreground'
    : changePct > 0
      ? 'text-rose-500'
      : 'text-emerald-500';

  const periodLabel = period === 'daily' ? '日 K' : period === 'weekly' ? '周 K' : '月 K';

  return (
    <div className="relative">
      {loading ? (
        <div className="absolute inset-0 z-20 flex items-center justify-center rounded-lg bg-background/60 text-xs text-muted-foreground backdrop-blur-[1px]">
          加载 {periodLabel} 中…
        </div>
      ) : null}

      {normalized.length === 0 ? (
        <div
          className="flex items-center justify-center rounded-lg border border-dashed border-border text-sm text-muted-foreground"
          style={{ height }}
        >
          暂无 K 线数据
        </div>
      ) : (
        <>
          {activeBar ? (
            <div className="pointer-events-none absolute left-2 top-2 z-10 flex max-w-[calc(100%-1rem)] flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-border/60 bg-background/85 px-2.5 py-1.5 text-[11px] shadow-sm backdrop-blur-sm">
              <span className="font-medium text-foreground">{activeBar.date}</span>
              <span>开 {formatPrice(activeBar.open)}</span>
              <span>高 {formatPrice(activeBar.high)}</span>
              <span>低 {formatPrice(activeBar.low)}</span>
              <span>收 {formatPrice(activeBar.close)}</span>
              <span className={changeClass}>{formatChangePct(changePct)}</span>
              <span>量 {formatVolume(activeBar.volume)}</span>
              {MA_DEFS.map((definition) => {
                const value = movingAverageAt(normalized, activeIndex, definition.period);
                return (
                  <span key={definition.label} style={{ color: definition.color }}>
                    {definition.label} {value === null ? '—' : formatPrice(value)}
                  </span>
                );
              })}
            </div>
          ) : null}
          <div ref={containerRef} style={{ height }} className="w-full" />
          <div className="mt-1 flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground">
            <div className="flex flex-wrap items-center gap-3">
              {MA_DEFS.map((definition) => (
                <span key={definition.label} className="inline-flex items-center gap-1">
                  <span
                    className="inline-block h-0.5 w-3 rounded-full"
                    style={{ backgroundColor: definition.color }}
                  />
                  {definition.label}
                </span>
              ))}
            </div>
            <span>滚轮缩放 · 拖动平移 · 前复权</span>
          </div>
        </>
      )}
    </div>
  );
};
