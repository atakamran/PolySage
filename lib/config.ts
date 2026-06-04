// All tunable settings + safety validation.
export const config = {
  // ── Capital ────────────────────────────────────────────────
  startingBalance: Number(process.env.STARTING_BALANCE ?? 1000),

  // ── Execution mode ─────────────────────────────────────────
  // paper = simulated, no money. test = paper + verbose logging / Bullpen preview.
  // live  = real execution (left guarded on purpose).
  defaultMode: (process.env.MODE ?? "paper") as "paper" | "test" | "live",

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
