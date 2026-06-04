// Monte Carlo projection engine.
// "If I keep paper-trading like this, what happens to my $100 in 3 days / 1 week / 30 days?"
//
// Pure, typed, functional. No I/O — feed it assumptions, get back a distribution.

export interface ProjectionInputs {
  startingBalance: number;
  winRate: number;          // p(win), 0..1
  avgEntryPrice: number;    // avg YES/NO price you enter at, 0..1 (sets payout odds)
  perTradeFraction: number; // fraction of bankroll staked per trade (e.g. 0.05)
  lossFraction: number;     // fraction of stake lost on a loser (1 = full loss, 0.2 = stop-out)
  avgHoldDays: number;      // how long a near-term market takes to resolve
  maxConcurrent: number;    // how many positions you run at once
}

export interface HorizonProjection {
  days: number;
  label: string;
  trades: number;
  median: number;
  p10: number;             // pessimistic (bottom 10%)
  p90: number;             // optimistic (top 10%)
  mean: number;
  bestCase: number;
  worstCase: number;
  medianReturnPct: number; // vs starting balance
  probProfit: number;      // share of paths that ended above start
}

export interface ProjectionResult {
  inputs: ProjectionInputs;
  evPerTrade: number;      // expected return per trade as a fraction of stake
  edgePerTrade: number;    // same thing, expressed for the UI
  horizons: HorizonProjection[];
  paths: number;
}

// ── helpers (pure) ──────────────────────────────────────────────
const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));

/** Payout multiple on a winning stake given the entry price. price 0.5 → +1.0x */
export const payoutMultiple = (price: number) => (1 - price) / clamp(price, 0.01, 0.99);

/** Expected value per trade as a fraction of the staked amount. */
export const expectedValuePerTrade = (i: ProjectionInputs): number => {
  const win = i.winRate * payoutMultiple(i.avgEntryPrice);
  const lose = (1 - i.winRate) * i.lossFraction;
  return win - lose;
};

/** Number of trades expected over `days` given hold time + concurrency. */
export const tradesOver = (days: number, i: ProjectionInputs): number => {
  const cycles = Math.max(1, Math.round(days / Math.max(1, i.avgHoldDays)));
  return cycles * Math.max(1, i.maxConcurrent);
};

const percentile = (sorted: number[], q: number): number => {
  if (sorted.length === 0) return 0;
  const idx = clamp(Math.floor(q * (sorted.length - 1)), 0, sorted.length - 1);
  return sorted[idx];
};

/** Simulate a single equity path of `n` sequential trades. */
function simulatePath(n: number, i: ProjectionInputs, rng: () => number): number {
  let balance = i.startingBalance;
  const mult = payoutMultiple(i.avgEntryPrice);
  for (let t = 0; t < n; t++) {
    if (balance <= 0.01) return 0; // busted
    const stake = balance * i.perTradeFraction;
    if (rng() < i.winRate) balance += stake * mult;
    else balance -= stake * i.lossFraction;
  }
  return Math.max(0, balance);
}

/** Run the full Monte Carlo across the standard horizons. */
export function project(
  inputs: ProjectionInputs,
  horizons: { days: number; label: string }[] = [
    { days: 3, label: "3 Days" },
    { days: 7, label: "1 Week" },
    { days: 30, label: "30 Days" },
  ],
  paths = 4000,
  seed = 1337
): ProjectionResult {
  const rng = mulberry32(seed);
  const ev = expectedValuePerTrade(inputs);

  const horizonResults: HorizonProjection[] = horizons.map(({ days, label }) => {
    const n = tradesOver(days, inputs);
    const finals: number[] = [];
    for (let p = 0; p < paths; p++) finals.push(simulatePath(n, inputs, rng));
    finals.sort((a, b) => a - b);

    const median = percentile(finals, 0.5);
    const mean = finals.reduce((a, b) => a + b, 0) / finals.length;
    const profit = finals.filter((v) => v > inputs.startingBalance).length / finals.length;

    return {
      days,
      label,
      trades: n,
      median: round(median),
      p10: round(percentile(finals, 0.1)),
      p90: round(percentile(finals, 0.9)),
      mean: round(mean),
      bestCase: round(finals[finals.length - 1]),
      worstCase: round(finals[0]),
      medianReturnPct: round((median - inputs.startingBalance) / inputs.startingBalance, 4),
      probProfit: round(profit, 4),
    };
  });

  return {
    inputs,
    evPerTrade: round(ev, 4),
    edgePerTrade: round(ev, 4),
    horizons: horizonResults,
    paths,
  };
}

const round = (n: number, dp = 2) => Math.round(n * 10 ** dp) / 10 ** dp;

/** Seeded PRNG so projections are stable between renders. */
function mulberry32(a: number): () => number {
  return function () {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
