import type { HeroCandle } from "@/lib/showcase-data";

interface MiniCandlestickPreviewProps {
  candles: readonly HeroCandle[];
}

export function MiniCandlestickPreview({
  candles,
}: MiniCandlestickPreviewProps) {
  const width = 148;
  const height = 52;
  const padX = 7;
  const padY = 4;

  let minVal = Infinity;
  let maxVal = -Infinity;
  for (const c of candles) {
    if (c.low < minVal) minVal = c.low;
    if (c.high > maxVal) maxVal = c.high;
  }
  const span = Math.max(1, maxVal - minVal);

  const mapY = (val: number) =>
    padY + (height - padY * 2) * (1 - (val - minVal) / span);

  const step =
    candles.length > 1
      ? (width - padX * 2) / (candles.length - 1)
      : width / 2;

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className="h-12 w-full overflow-visible"
      aria-hidden="true"
    >
      {candles.map((c, idx) => {
        const isBull = c.close >= c.open;
        const fill = isBull ? "#34B37B" : "#DF4A52";
        const x = padX + idx * step;
        const yHigh = mapY(c.high);
        const yLow = mapY(c.low);
        const yTop = mapY(Math.max(c.open, c.close));
        const yBot = mapY(Math.min(c.open, c.close));
        const bodyHeight = Math.max(5.5, yBot - yTop);

        return (
          <g key={`${c.index}-${idx}`}>
            <line
              x1={x.toFixed(1)}
              y1={yHigh.toFixed(1)}
              x2={x.toFixed(1)}
              y2={yLow.toFixed(1)}
              stroke={fill}
              strokeWidth="1.5"
              strokeLinecap="round"
            />
            <rect
              x={(x - 3.6).toFixed(1)}
              y={yTop.toFixed(1)}
              width="7.2"
              height={bodyHeight.toFixed(1)}
              rx="1.2"
              fill={fill}
            />
          </g>
        );
      })}
    </svg>
  );
}
