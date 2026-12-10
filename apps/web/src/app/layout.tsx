import type { Metadata } from "next";
import { Geist, JetBrains_Mono } from "next/font/google";
import "./globals.css";

const geistSans = Geist({
  subsets: ["latin"],
  variable: "--font-geist-sans",
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-jetbrains-mono",
  display: "swap",
});

const showcaseTitle =
  process.env.NEXT_PUBLIC_SHOWCASE_TITLE || "BaturTrade Live";

export const metadata: Metadata = {
  title: {
    default: `${showcaseTitle} · Multi-Venue Paper Trading Telemetry`,
    template: `%s · ${showcaseTitle}`,
  },
  description:
    "100% public, read-only real-time algorithmic paper trading showcase across Alpaca Paper (USD), Binance Testnet (USDT), Bybit Testnet (USDT), and OKX Demo (USDT).",
  openGraph: {
    title: `${showcaseTitle} · Multi-Venue Live Trading Showcase`,
    description:
      "Watch four isolated paper-trading execution engines stream live candlesticks, fills, and normalized returns in real time.",
    type: "website",
  },
  twitter: {
    card: "summary_large_image",
    title: `${showcaseTitle} · Multi-Venue Live Trading Showcase`,
    description:
      "Public read-only trading telemetry terminal powered by Next.js, Supabase Realtime, and isolated Python execution engines.",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${geistSans.variable} ${jetbrainsMono.variable}`}
    >
      <body className="min-h-screen bg-[#F7F8FC] text-[#111318] selection:bg-[#111318] selection:text-white">
        {children}
      </body>
    </html>
  );
}
