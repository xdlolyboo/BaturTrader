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

export const metadata: Metadata = {
  metadataBase: new URL(
    process.env.NEXT_PUBLIC_SITE_URL || "https://baturtrade.vercel.app",
  ),
  title: {
    default: "BATUR TRADER · Autonomous Multi-Agent Quant Portfolio",
    template: "%s · BATUR TRADER",
  },
  description:
    "Autonomous multi-agent algorithmic paper-trading portfolio streaming live executions and 3D market telemetry across Alpaca (USD), Binance, Bybit, and OKX (USDT).",
  openGraph: {
    title: "BATUR TRADER · Autonomous Multi-Agent Quant Portfolio",
    description:
      "Autonomous multi-agent paper-trading execution engine running across Alpaca, Binance, Bybit, and OKX with real-time Supabase telemetry.",
    type: "website",
  },
  twitter: {
    card: "summary_large_image",
    title: "BATUR TRADER · Autonomous Multi-Agent Quant Portfolio",
    description:
      "Autonomous multi-agent quant portfolio powered by Python, FastAPI, Supabase Realtime, and Next.js.",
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
      className={`${geistSans.variable} ${jetbrainsMono.variable} dark`}
    >
      <body className="min-h-dvh bg-[#11141A] text-[#F0F6FC] antialiased selection:bg-[#34B37B]/30 selection:text-[#F0F6FC]">
        {children}
      </body>
    </html>
  );
}
