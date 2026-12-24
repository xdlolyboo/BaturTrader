import { ImageResponse } from "next/og";

export const runtime = "edge";
export const alt =
  "BATUR TRADER · Autonomous Multi-Agent Quant Portfolio";
export const size = {
  width: 1200,
  height: 630,
};
export const contentType = "image/png";

const EXCHANGES = [
  "ALPACA · USD",
  "BINANCE · USDT",
  "BYBIT · USDT",
  "OKX · USDT",
] as const;

const PREVIEW_BARS = [
  { h: 72, y: 128, bull: true },
  { h: 48, y: 140, bull: false },
  { h: 86, y: 102, bull: true },
  { h: 96, y: 80, bull: true },
  { h: 76, y: 94, bull: false },
  { h: 52, y: 124, bull: false },
  { h: 68, y: 112, bull: true },
  { h: 104, y: 66, bull: true },
  { h: 118, y: 42, bull: true },
  { h: 64, y: 74, bull: false },
  { h: 112, y: 34, bull: true },
  { h: 136, y: 16, bull: true },
] as const;

export default function OpenGraphImage() {
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          padding: "52px 60px",
          backgroundColor: "#11141A",
          color: "#F0F6FC",
          fontFamily: "sans-serif",
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
          }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "12px",
              borderRadius: "12px",
              backgroundColor: "#181D25",
              border: "1px solid rgba(255, 255, 255, 0.08)",
              padding: "10px 18px",
              fontSize: "18px",
              fontWeight: 500,
              color: "#C9D1D9",
            }}
          >
            <div
              style={{
                width: "10px",
                height: "10px",
                borderRadius: "9999px",
                backgroundColor: "#34B37B",
              }}
            />
            4 Venues Connected · Paper Execution Engine
          </div>

          <div
            style={{
              borderRadius: "12px",
              backgroundColor: "#181D25",
              border: "1px solid rgba(255, 255, 255, 0.08)",
              padding: "10px 18px",
              fontSize: "18px",
              color: "#8B949E",
            }}
          >
            github.com/xdlolyboo/BaturTrader
          </div>
        </div>

        <div
          style={{
            display: "flex",
            alignItems: "flex-end",
            justifyContent: "space-between",
            gap: "40px",
          }}
        >
          <div
            style={{
              display: "flex",
              flexDirection: "column",
              gap: "14px",
              maxWidth: "600px",
            }}
          >
            <div
              style={{
                fontSize: "64px",
                fontWeight: 700,
                letterSpacing: "0.03em",
                lineHeight: 1.05,
                color: "#F0F6FC",
              }}
            >
              BATUR TRADER
            </div>
            <div
              style={{
                fontSize: "26px",
                color: "#8B949E",
                lineHeight: 1.35,
              }}
            >
              Autonomous Multi-Agent Quant Portfolio
            </div>
          </div>

          <div
            style={{
              display: "flex",
              alignItems: "flex-end",
              gap: "14px",
              height: "210px",
              padding: "18px 24px",
              borderRadius: "16px",
              backgroundColor: "#181D25",
              border: "1px solid rgba(255, 255, 255, 0.08)",
            }}
          >
            {PREVIEW_BARS.map((bar, idx) => (
              <div
                key={idx}
                style={{
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "center",
                  justifyContent: "flex-end",
                  height: "100%",
                }}
              >
                <div
                  style={{
                    width: "18px",
                    height: `${bar.h}px`,
                    marginBottom: `${Math.max(4, 155 - bar.y - bar.h / 2)}px`,
                    borderRadius: "3px",
                    backgroundColor: bar.bull ? "#34B37B" : "#DF4A52",
                  }}
                />
              </div>
            ))}
          </div>
        </div>

        <div style={{ display: "flex", gap: "12px" }}>
          {EXCHANGES.map((name) => (
            <div
              key={name}
              style={{
                display: "flex",
                alignItems: "center",
                borderRadius: "10px",
                border: "1px solid rgba(255, 255, 255, 0.08)",
                backgroundColor: "#181D25",
                padding: "10px 18px",
                fontSize: "16px",
                fontWeight: 600,
                letterSpacing: "0.05em",
                color: "#E6EDF3",
              }}
            >
              {name}
            </div>
          ))}
        </div>
      </div>
    ),
    {
      ...size,
    },
  );
}
