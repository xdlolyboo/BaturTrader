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

test.describe("BaturTrade Public Live Showcase", () => {
  test("renders / unauthenticated with paper telemetry and zero admin controls", async ({
    page,
  }) => {
    const response = await page.goto("/");
    expect(response?.status()).toBe(200);

    // Paper-mode transparency indicator must be visible
    await expect(
      page.getByText(/PAPER TELEMETRY|RECONNECTING TELEMETRY/i).first(),
    ).toBeVisible();

    // Zero login walls or password inputs
    await expect(page.locator('input[type="password"]')).toHaveCount(0);
    await expect(page.getByRole("button", { name: /login|sign in/i })).toHaveCount(0);

    // Zero emergency operator mutation / kill / pause trading controls
    await expect(
      page.getByRole("button", { name: /kill|halt trading|place order|resume trading/i }),
    ).toHaveCount(0);

    // 4 venue cards render and switching venues updates chart studio header
    await expect(page.getByText("Alpaca Paper").first()).toBeVisible();
    await expect(page.getByText("Binance Testnet").first()).toBeVisible();
    await expect(page.getByText("Bybit Testnet").first()).toBeVisible();
    await expect(page.getByText("OKX Demo").first()).toBeVisible();

    await page.getByRole("button", { name: /Bybit Testnet/i }).click();
    await expect(page.getByText(/Bybit Testnet · BTC\/USDT/i)).toBeVisible();

    // Confirm zero secret or private-table identifiers appear in SSR HTML
    const html = await page.content();
    for (const secret of FORBIDDEN_PATTERNS) {
      expect(html).not.toContain(secret);
    }
  });

  test("renders /architecture and /venues/alpaca_paper cleanly", async ({
    page,
  }) => {
    const archRes = await page.goto("/architecture");
    expect(archRes?.status()).toBe(200);
    await expect(
      page.getByText(/BaturTrade Cloud Architecture/i),
    ).toBeVisible();
    await expect(
      page.getByText(/Open Source on GitHub/i),
    ).toBeVisible();

    const venueRes = await page.goto("/venues/alpaca_paper");
    expect(venueRes?.status()).toBe(200);
    await expect(page.getByText("Alpaca Paper").first()).toBeVisible();
    await expect(page.getByText(/USD Book/i)).toBeVisible();
  });
});
