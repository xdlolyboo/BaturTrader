import { ImageResponse } from "next/og";

export const runtime = "edge";
export const alt =
  "BaturTrade · Live Multi-Exchange Paper Trading Showcase";
export const size = {
  width: 1200,
  height: 630,
};
export const contentType = "image/png";

const VENUE_PILLS = [
  { label: "Alpaca · USD", color: "#D97706" },
  { label: "Binance · USDT", color: "#EA580C" },
  { label: "Bybit · USDT", color: "#0284C7" },
  { label: "OKX · USDT", color: "#7C3AED" },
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
          padding: "56px 64px",
          backgroundColor: "#F7F8FC",
          backgroundImage:
            "radial-gradient(circle at 15% 10%, rgba(253, 224, 238, 0.55), transparent 48%), radial-gradient(circle at 88% 12%, rgba(191, 219, 254, 0.55), transparent 48%), radial-gradient(circle at 48% 95%, rgba(233, 213, 255, 0.5), transparent 52%)",
          color: "#111318",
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
              borderRadius: "9999px",
              backgroundColor: "#111318",
              padding: "10px 22px",
              fontSize: "18px",
              fontWeight: 600,
              color: "#FFFFFF",
            }}
          >
            <div
              style={{
                width: "10px",
                height: "10px",
                borderRadius: "9999px",
                backgroundColor: "#34D399",
              }}
            />
            LIVE PUBLIC SHOWCASE
          </div>

          <div
            style={{
              borderRadius: "9999px",
              backgroundColor: "#FFFFFF",
              border: "1px solid rgba(15, 23, 42, 0.08)",
              padding: "10px 20px",
              fontSize: "18px",
              color: "#525866",
            }}
          >
            Simulated Funds · Read-Only
          </div>
        </div>

        <div
          style={{
            display: "flex",
            flexDirection: "column",
            gap: "16px",
          }}
        >
          <div
            style={{
              fontSize: "64px",
              fontWeight: 700,
              letterSpacing: "-0.03em",
              lineHeight: 1.08,
            }}
          >
            Watch BaturTrade Live
          </div>
          <div
            style={{
              fontSize: "28px",
              color: "#525866",
              lineHeight: 1.35,
              maxWidth: "920px",
            }}
          >
            Automated crypto trading agents running across four isolated demo
            exchanges in real time.
          </div>
        </div>

        <div style={{ display: "flex", gap: "16px", flexWrap: "wrap" }}>
          {VENUE_PILLS.map((pill) => (
            <div
              key={pill.label}
              style={{
                display: "flex",
                alignItems: "center",
                gap: "10px",
                borderRadius: "9999px",
                border: "1px solid rgba(15, 23, 42, 0.07)",
                backgroundColor: "#FFFFFF",
                padding: "12px 22px",
                fontSize: "20px",
                fontWeight: 600,
                color: "#111318",
              }}
            >
              <div
                style={{
                  width: "11px",
                  height: "11px",
                  borderRadius: "9999px",
                  backgroundColor: pill.color,
                }}
              />
              <span>{pill.label}</span>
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
