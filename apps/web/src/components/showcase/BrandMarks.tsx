import type { ShowcaseExchangeId } from "@/lib/showcase-data";

/**
 * Minimal 3D isometric twin-prism geometric cube emblem (pure matte facets, no glow).
 */
export function BaturLogoMark({ className = "h-10 w-10" }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 44 44"
      fill="none"
      className={className}
      aria-hidden="true"
    >
      {/* Back-right elevated isometric prism */}
      <polygon points="24,5 36,12 29,16 17,9" fill="#CBD5E1" />
      <polygon points="17,9 29,16 29,34 17,27" fill="#7D8898" />
      <polygon points="29,16 36,12 36,30 29,34" fill="#46505F" />

      {/* Front-left staggered isometric prism */}
      <polygon points="14,11 25,17.5 18,21.5 7,15" fill="#B8C3D1" />
      <polygon points="7,15 18,21.5 18,39 7,32.5" fill="#6D7888" />
      <polygon points="18,21.5 25,17.5 25,35 18,39" fill="#3B4452" />
    </svg>
  );
}

export function GitHubMark({ className = "h-7 w-7" }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="currentColor"
      className={className}
      aria-hidden="true"
    >
      <path
        fillRule="evenodd"
        clipRule="evenodd"
        d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.53 1.032 1.53 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0 1 12 6.844a9.59 9.59 0 0 1 2.504.337c1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.02 10.02 0 0 0 22 12.017C22 6.484 17.522 2 12 2Z"
      />
    </svg>
  );
}

export function ExchangeLogo({
  exchange,
  size = "md",
}: {
  exchange: ShowcaseExchangeId;
  size?: "sm" | "md";
}) {
  const dim = size === "sm" ? "h-4 w-4" : "h-7 w-7";

  switch (exchange) {
    case "alpaca":
      return (
        <svg viewBox="0 0 24 24" className={dim} aria-hidden="true">
          <rect x="2" y="2" width="20" height="20" rx="5.5" fill="#E3B63D" />
          {/* Minimalist geometric Alpaca head/ears silhouette */}
          <path
            d="M9.4 6.2 8.2 9.4c-1.1.4-1.9 1.4-1.9 2.7 0 1.4 1 2.5 2.4 2.7v3h6.6v-3.2c1.1-.4 1.9-1.4 1.9-2.6 0-1.1-.7-2.1-1.7-2.5L14.3 6.2l-1.5 2.4h-1.9L9.4 6.2Z"
            fill="#11141A"
          />
          <circle cx="10.2" cy="11.7" r="0.85" fill="#E3B63D" />
          <circle cx="13.8" cy="11.7" r="0.85" fill="#E3B63D" />
        </svg>
      );

    case "binance":
      return (
        <svg viewBox="0 0 24 24" className={dim} aria-hidden="true">
          <path
            fill="#E5B236"
            d="M12 3.2 7.45 7.75l1.68 1.68L12 6.56l2.87 2.87 1.68-1.68L12 3.2Zm-7.12 7.12L3.2 12l1.68 1.68L6.56 12l-1.68-1.68Zm14.24 0L17.44 12l1.68 1.68L20.8 12l-1.68-1.68ZM12 10.32 10.32 12 12 13.68 13.68 12 12 10.32Zm0 7.12-2.87-2.87-1.68 1.68L12 20.8l4.55-4.55-1.68-1.68L12 17.44Z"
          />
        </svg>
      );

    case "bybit":
      return (
        <svg viewBox="0 0 28 24" className={size === "sm" ? "h-4 w-5" : "h-7 w-7"} aria-hidden="true">
          <rect
            x="1"
            y="2.5"
            width="26"
            height="19"
            rx="4.5"
            fill="#141921"
            stroke="rgba(255,255,255,0.1)"
            strokeWidth="1"
          />
          <text
            x="14"
            y="14.6"
            textAnchor="middle"
            fill="#E6EDF3"
            fontSize="6.4"
            fontWeight="700"
            letterSpacing="0.02em"
            fontFamily="ui-sans-serif, system-ui, sans-serif"
          >
            BYB
            <tspan fill="#E5B236">I</tspan>T
          </text>
        </svg>
      );

    case "okx":
      return (
        <svg viewBox="0 0 24 24" className={dim} aria-hidden="true">
          <rect
            x="1.5"
            y="1.5"
            width="21"
            height="21"
            rx="5"
            fill="#0F1319"
            stroke="rgba(255,255,255,0.12)"
            strokeWidth="1"
          />
          <rect x="5.5" y="5.5" width="3.8" height="3.8" rx="0.6" fill="#F0F6FC" />
          <rect x="14.7" y="5.5" width="3.8" height="3.8" rx="0.6" fill="#F0F6FC" />
          <rect x="10.1" y="10.1" width="3.8" height="3.8" rx="0.6" fill="#F0F6FC" />
          <rect x="5.5" y="14.7" width="3.8" height="3.8" rx="0.6" fill="#F0F6FC" />
          <rect x="14.7" y="14.7" width="3.8" height="3.8" rx="0.6" fill="#F0F6FC" />
        </svg>
      );
  }
}
