// All tunable settings + safety validation.
export const config = {
  // ── Capital ────────────────────────────────────────────────
  startingBalance: Number(process.env.STARTING_BALANCE ?? 100),

  // ── Execution mode ─────────────────────────────────────────
  // paper = simulated, no money at risk. live = real execution (guarded).
  defaultMode: (process.env.MODE ?? "paper") as "paper" | "live",

  // ── Signal engine thresholds ───────────────────────────────
  minConfidence: Number(process.env.MIN_CONFIDENCE ?? 0.6), // 60%
  minEdge: Number(process.env.MIN_EDGE ?? 0.05), // 5%

  // ── Kelly sizing ───────────────────────────────────────────
  kellyFraction: Number(process.env.KELLY_FRACTION ?? 0.5), // half-Kelly

  // ── Risk gate ──────────────────────────────────────────────
  maxPerTradePct: Number(process.env.MAX_PER_TRADE_PCT ?? 0.05), // 5% of bankroll
  stopLossPct: Number(process.env.STOP_LOSS_PCT ?? 0.2), // -20%
  maxOpenPositions: Number(process.env.MAX_OPEN_POSITIONS ?? 3),

  // ── Claude ─────────────────────────────────────────────────
  anthropicApiKey: process.env.ANTHROPIC_API_KEY ?? "",
  model: process.env.CLAUDE_MODEL ?? "claude-opus-4-8",

  // ── Data sources (optional — falls back to mock data) ──────
  polymarketGammaApi: process.env.POLYMARKET_GAMMA_API ?? "https://gamma-api.polymarket.com",
  newsApiKey: process.env.NEWS_API_KEY ?? "",

  // ── Market focus ───────────────────────────────────────────
  // Only scan markets in these categories...
  focusCategories: (process.env.FOCUS_CATEGORIES ?? "crypto,politics")
    .split(",")
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean),
  // ...resolving between this many days from now (near-term only).
  minResolveDays: Number(process.env.MIN_RESOLVE_DAYS ?? 1),
  maxResolveDays: Number(process.env.MAX_RESOLVE_DAYS ?? 7),

  // ── Live trading (Polymarket CLOB) — GUARDED ───────────────
  // These let the bot place REAL orders. They do NOTHING until you also set
  // MODE=live AND flip enableLiveTrading. Never commit these to git.
  polymarketClobApi: process.env.POLYMARKET_CLOB_API ?? "https://clob.polymarket.com",
  polymarketPrivateKey: process.env.POLYMARKET_PRIVATE_KEY ?? "", // wallet key (signs orders)
  polymarketApiKey: process.env.POLYMARKET_API_KEY ?? "",         // CLOB API key
  polymarketApiSecret: process.env.POLYMARKET_API_SECRET ?? "",
  polymarketApiPassphrase: process.env.POLYMARKET_API_PASSPHRASE ?? "",
  // Master kill-switch. Must be the literal string "I_UNDERSTAND_THE_RISK".
  enableLiveTrading: process.env.ENABLE_LIVE_TRADING === "I_UNDERSTAND_THE_RISK",
};

export function validateConfig(): string[] {
  const warnings: string[] = [];
  if (config.maxPerTradePct > 0.25) warnings.push("maxPerTradePct > 25% is dangerously high.");
  if (config.kellyFraction > 1) warnings.push("kellyFraction > 1 is super-Kelly (very risky).");
  if (config.minConfidence < 0.5) warnings.push("minConfidence below 50% will fire low-quality trades.");
  if (config.defaultMode === "live") warnings.push("LIVE mode active — real money at risk.");
  if (!config.anthropicApiKey) warnings.push("ANTHROPIC_API_KEY missing — signal engine runs in mock mode.");
  return warnings;
}
