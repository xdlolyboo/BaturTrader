"use client";

import { useEffect, useMemo, useRef } from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import { normalizeAndSortCandles, parseDecimal } from "@/lib/format";
import type { ShowcaseCandle, ShowcaseExecution } from "@/types/showcase";

export interface LiveCandleChartProps {
  candles: ShowcaseCandle[];
  executions: ShowcaseExecution[];
  latestTick: ShowcaseCandle | null;
  showMarkers: boolean;
  emptyLabel?: string;
}

function buildExecutionMarkers(
  executions: ShowcaseExecution[],
  candles: ShowcaseCandle[],
): SeriesMarker<Time>[] {
  if (executions.length === 0 || candles.length === 0) return [];
  const minTime = candles[0].timeSec;
  const maxTime = candles[candles.length - 1].timeSec + 60;

  return executions
    .map((ex) => {
      const parsedMs = Date.parse(ex.ts);
      if (!Number.isFinite(parsedMs)) return null;
      const minuteBucket = Math.floor(parsedMs / 60_000) * 60;
      if (minuteBucket < minTime || minuteBucket > maxTime) return null;

      const isBuy = ex.side === "BUY";
      const priceNum = parseDecimal(ex.price);
      const qtyNum = parseDecimal(ex.qty);
      const priceText = priceNum !== null ? priceNum.toFixed(2) : ex.price;
      const qtyText =
        qtyNum !== null ? qtyNum.toFixed(4).replace(/\.?0+$/, "") : ex.qty;

      return {
        time: minuteBucket as UTCTimestamp,
        position: isBuy ? ("belowBar" as const) : ("aboveBar" as const),
        color: isBuy ? "#10B981" : "#F43F5E",
        shape: isBuy ? ("arrowUp" as const) : ("arrowDown" as const),
        text: `${ex.side} ${qtyText} @ ${priceText}`,
      };
    })
    .filter((m): m is NonNullable<typeof m> => m !== null)
    .sort((a, b) => Number(a.time) - Number(b.time));
}

export function LiveCandleChart({
  candles,
  executions,
  latestTick,
  showMarkers,
  emptyLabel = "Awaiting Next 1Min Bar",
}: LiveCandleChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const markersPluginRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const lastBarTimeRef = useRef<number>(0);

  const sortedCandles = useMemo(
    () => normalizeAndSortCandles(candles),
    [candles],
  );

  // Create chart instance once per mount
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const chart = createChart(el, {
      layout: {
        background: { type: ColorType.Solid, color: "#FFFFFF" },
        textColor: "#6B7280",
        fontFamily: "var(--font-geist-sans), ui-sans-serif, sans-serif",
      },
      grid: {
        vertLines: { color: "rgba(15, 23, 42, 0.05)" },
        horzLines: { color: "rgba(15, 23, 42, 0.05)" },
      },
      crosshair: {
        vertLine: {
          color: "rgba(17, 19, 24, 0.22)",
          labelBackgroundColor: "#111318",
        },
        horzLine: {
          color: "rgba(17, 19, 24, 0.22)",
          labelBackgroundColor: "#111318",
        },
      },
      rightPriceScale: { borderColor: "rgba(15, 23, 42, 0.08)" },
      timeScale: {
        borderColor: "rgba(15, 23, 42, 0.08)",
        timeVisible: true,
        secondsVisible: false,
      },
      autoSize: true,
    });

    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: "#10B981",
      downColor: "#F43F5E",
      borderVisible: false,
      wickUpColor: "#10B981",
      wickDownColor: "#F43F5E",
    });

    const volumeSeries = chart.addSeries(HistogramSeries, {
      priceFormat: { type: "volume" },
      priceScaleId: "",
    });
    volumeSeries
      .priceScale()
      .applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });

    const markersPlugin = createSeriesMarkers(candleSeries, []);

    chartRef.current = chart;
    candleSeriesRef.current = candleSeries;
    volumeSeriesRef.current = volumeSeries;
    markersPluginRef.current = markersPlugin;

    return () => {
      markersPlugin.detach();
      chart.remove();
      chartRef.current = null;
      candleSeriesRef.current = null;
      volumeSeriesRef.current = null;
      markersPluginRef.current = null;
      lastBarTimeRef.current = 0;
    };
  }, []);

  // Update historical candle dataset when venue/symbol/lookback changes
  useEffect(() => {
    const candleSeries = candleSeriesRef.current;
    const volumeSeries = volumeSeriesRef.current;
    const chart = chartRef.current;
    if (!candleSeries || !volumeSeries || !chart) return;

    candleSeries.setData(
      sortedCandles.map((c) => ({
        time: c.timeSec as UTCTimestamp,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      })),
    );
    volumeSeries.setData(
      sortedCandles.map((c) => ({
        time: c.timeSec as UTCTimestamp,
        value: c.volume,
        color:
          c.close >= c.open
            ? "rgba(16, 185, 129, 0.22)"
            : "rgba(244, 63, 94, 0.22)",
      })),
    );

    lastBarTimeRef.current =
      sortedCandles.length > 0
        ? sortedCandles[sortedCandles.length - 1].timeSec
        : 0;

    if (sortedCandles.length > 0) {
      chart.timeScale().fitContent();
    }
  }, [sortedCandles]);

  // Update fill markers independently without recreating chart canvas
  useEffect(() => {
    const plugin = markersPluginRef.current;
    if (!plugin) return;
    if (!showMarkers) {
      plugin.setMarkers([]);
      return;
    }
    plugin.setMarkers(buildExecutionMarkers(executions, sortedCandles));
  }, [executions, showMarkers, sortedCandles]);

  // Imperative 60fps real-time tick update without tearing down the canvas
  useEffect(() => {
    if (
      !latestTick ||
      !candleSeriesRef.current ||
      !volumeSeriesRef.current ||
      latestTick.timeSec < lastBarTimeRef.current
    ) {
      return;
    }

    lastBarTimeRef.current = latestTick.timeSec;
    candleSeriesRef.current.update({
      time: latestTick.timeSec as UTCTimestamp,
      open: latestTick.open,
      high: latestTick.high,
      low: latestTick.low,
      close: latestTick.close,
    });
    volumeSeriesRef.current.update({
      time: latestTick.timeSec as UTCTimestamp,
      value: latestTick.volume,
      color:
        latestTick.close >= latestTick.open
          ? "rgba(16, 185, 129, 0.22)"
          : "rgba(244, 63, 94, 0.22)",
    });
  }, [latestTick]);

  return (
    <div className="relative h-[400px] w-full overflow-hidden rounded-b-[24px] bg-white">
      <div
        ref={containerRef}
        className="h-full w-full"
        aria-label="Live exchange candlestick and agent trade chart"
      />
      {sortedCandles.length === 0 ? (
        <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center gap-2 bg-white/90 px-6 text-center">
          <span className="inline-flex items-center gap-2 rounded-full border border-black/[0.06] bg-[#F7F8FC] px-3.5 py-1.5 text-xs font-medium text-[#111318]">
            <span className="h-2 w-2 rounded-full bg-emerald-500" />
            {emptyLabel}
          </span>
          <p className="max-w-sm text-xs text-[#7C8496]">
            Live 1-minute candlesticks and agent trade markers appear here
            automatically.
          </p>
        </div>
      ) : null}
    </div>
  );
}

export default LiveCandleChart;
