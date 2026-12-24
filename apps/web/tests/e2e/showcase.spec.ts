import { expect, test } from "@playwright/test";

const FORBIDDEN_PATTERNS = [
  ["OPS", "CONTROL", "TOKEN"].join("_"),
  ["SUPABASE", "SECRET", "KEY"].join("_"),
  ["SUPABASE", "SERVICE", "ROLE", "KEY"].join("_"),
  ["service", "role"].join("_"),
  ["strategy", "signals"].join("_"),
  ["sentiment", "scores"].join("_"),
  ["DATABASE", "URL"].join("_"),
  ["REDIS", "URL"].join("_"),
];

test.describe("Batur Trader Public Showcase", () => {
  test("renders editorial single-viewport showcase unauthenticated with zero admin controls", async ({
    page,
  }) => {
    const response = await page.goto("/");
    expect(response?.status()).toBe(200);

    // Top 3-part header elements
    await expect(page.getByRole("heading", { name: /BATUR TRADER/i })).toBeVisible();
    await expect(
      page.getByText(/Autonomous Multi-Agent Quant Portfolio/i),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: /View on GitHub/i }),
    ).toBeVisible();
    await expect(page.getByText(/9 Agents Active/i)).toBeVisible();

    // Right sidebar: LAST 10 AGENT ORDERS
    await expect(
      page.getByRole("heading", { name: /LAST 10 AGENT ORDERS/i }),
    ).toBeVisible();

    // Zero login walls or admin controls
    await expect(page.locator('input[type="password"]')).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: /login|sign in/i }),
    ).toHaveCount(0);
    await expect(
      page.getByRole("button", {
        name: /kill|halt trading|place order|resume trading/i,
      }),
    ).toHaveCount(0);

    // 6 Connected Exchanges cards render and switch the hero chart cleanly
    for (const label of ["BINANCE", "OKX", "BYBIT", "COINBASE", "DYDX", "KRAKEN"]) {
      await expect(
        page.getByRole("button", { name: new RegExp(label, "i") }).first(),
      ).toBeVisible();
    }

    const okxButton = page.getByRole("button", { name: /OKX.*Live ETH Chart/i });
    await okxButton.click();
    await expect(okxButton).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByText(/Viewing OKX/i)).toBeVisible();

    // Confirm zero secret or private-table identifiers appear in SSR HTML
    const html = await page.content();
    for (const secret of FORBIDDEN_PATTERNS) {
      expect(html).not.toContain(secret);
    }
  });
});
