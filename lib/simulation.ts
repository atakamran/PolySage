// PolySage paper-trading simulation engine.
//
// Standalone, pure, and typed. Ingests "best trades" (entry / target / stop /
// timeframe), resolves each by probability-weighting, tracks a paper balance,
// and reports win rate, max drawdown, and average return.
//
// No UI, no I/O — feed it trades, get back a result you can render anywhere.

export type Timeframe = 3 | 7; // strictly 3-day or 7-day windows

export interface BestTrade {
  id: string;
  market: string;
  side: "YES" | "NO";
  entryPrice: number;   // 0..1 (Polymarket share price)
  targetPrice: number;  // 0..1 — take-profit level
  stopLoss: number;     // 0..1 — stop-out level
  timeframe: Timeframe;
  /** Optional model probability the trade hits target before stop (0..1). */
  winProbability?: number;
  /** Optional volatility hint (0..1) used when winProbability is absent. */
  volatility?: number;
}

export type Outcome = "target" | "stop" | "expired";

export interface ResolvedTrade extends BestTrade {
  outcome: Outcome;
  exitPrice: number;
  stake: number;
  returnPct: number;    // return on the staked amount
  pnl: number;          // $ gain/loss
  balanceAfter: number;
}

export interface SimulationResult {
  startingBalance: number;
  endingBalance: number;
  resolved: ResolvedTrade[];
  analytics: {
    totalTrades: number;
    wins: number;
    losses: number;
    expiries: number;
    winRate: number;
    avgReturnPct: number;
    totalReturnPct: number;
    maxDrawdown: number; // 0..1, peak-to-trough on the equity curve
  };
}

export interface SimulationConfig {
  startingBalance?: number;   // default 100
  perTradeFraction?: number;  // fraction of balance staked per trade, default 0.05
  seed?: number;              // deterministic RNG seed
}

const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));

/** Probability a trade reaches its target before its stop. */
const resolveWinProbability = (t: BestTrade): number => {
  if (typeof t.winProbability === "number") return clamp(t.winProbability, 0, 1);
  // Derive from reward/risk distance: closer target + wider stop ⇒ higher odds.
  const reward = Math.abs(t.targetPrice - t.entryPrice);
  const risk = Math.abs(t.entryPrice - t.stopLoss) || 0.01;
  const rr = reward / (reward + risk);              // 0..1, share of distance to target
  const vol = clamp(t.volatility ?? 0.5, 0.05, 1);  // more vol ⇒ pulled toward coin-flip
  return clamp(0.5 * vol + (1 - vol) * (1 - rr), 0.02, 0.98);
};

/** Resolve one trade against a uniform draw. Pure given `roll`. */
export const resolveTrade = (
  trade: BestTrade,
  stake: number,
  balance: number,
  roll: number
): ResolvedTrade => {
  const pWin = resolveWinProbability(trade);
  // Small chance the market simply expires mid-range (more likely for tighter targets).
  const pExpire = clamp(0.08 * (trade.timeframe === 7 ? 0.6 : 1), 0, 0.15);

  let outcome: Outcome;
  let exitPrice: number;
  if (roll < pWin) {
    outcome = "target";
    exitPrice = trade.targetPrice;
  } else if (roll < pWin + pExpire) {
    outcome = "expired";
    exitPrice = trade.entryPrice; // roughly breakeven on expiry
  } else {
    outcome = "stop";
    exitPrice = trade.stopLoss;
  }

  // Return on stake = (exit - entry) / entry, signed by side.
  const dir = trade.side === "YES" ? 1 : -1;
  const returnPct = (dir * (exitPrice - trade.entryPrice)) / clamp(trade.entryPrice, 0.01, 0.99);
  const pnl = stake * returnPct;

  return {
    ...trade,
    outcome,
    exitPrice: Math.round(exitPrice * 1000) / 1000,
    stake: Math.round(stake * 100) / 100,
    returnPct: Math.round(returnPct * 1e4) / 1e4,
    pnl: Math.round(pnl * 100) / 100,
    balanceAfter: Math.round((balance + pnl) * 100) / 100,
  };
};

/** Run the full simulation over an array of best trades. */
export const simulate = (
  trades: BestTrade[],
  cfg: SimulationConfig = {}
): SimulationResult => {
  const startingBalance = cfg.startingBalance ?? 100;
  const perTradeFraction = cfg.perTradeFraction ?? 0.05;
  const rng = mulberry32(cfg.seed ?? 7);

  let balance = startingBalance;
  let peak = startingBalance;
  let maxDrawdown = 0;

  const resolved = trades.map((t) => {
    const stake = balance * perTradeFraction;
    const r = resolveTrade(t, stake, balance, rng());
    balance = r.balanceAfter;
    peak = Math.max(peak, balance);
    maxDrawdown = Math.max(maxDrawdown, peak > 0 ? (peak - balance) / peak : 0);
    return r;
  });

  const wins = resolved.filter((r) => r.outcome === "target").length;
  const losses = resolved.filter((r) => r.outcome === "stop").length;
  const expiries = resolved.filter((r) => r.outcome === "expired").length;
  const decided = wins + losses; // win rate ignores pure expiries
  const avgReturnPct = resolved.length
    ? resolved.reduce((a, r) => a + r.returnPct, 0) / resolved.length
    : 0;

  return {
    startingBalance,
    endingBalance: Math.round(balance * 100) / 100,
    resolved,
    analytics: {
      totalTrades: resolved.length,
      wins,
      losses,
      expiries,
      winRate: decided ? Math.round((wins / decided) * 1e4) / 1e4 : 0,
      avgReturnPct: Math.round(avgReturnPct * 1e4) / 1e4,
      totalReturnPct: Math.round(((balance - startingBalance) / startingBalance) * 1e4) / 1e4,
      maxDrawdown: Math.round(maxDrawdown * 1e4) / 1e4,
    },
  };
};

/** Seeded PRNG (mulberry32) for reproducible simulations. */
function mulberry32(a: number): () => number {
  return function () {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
