// Kelly Criterion position sizing.
import { config } from "./config";

/**
 * For a binary market bet where:
 *   p = our estimated probability of winning
 *   price = cost per share (0..1); payout per share = 1
 * Net odds b = (1 - price) / price  (profit per unit staked if win)
 * Kelly fraction f* = (p*b - (1-p)) / b
 * We then scale by config.kellyFraction (half-Kelly default) and cap per-trade.
 */
export function kellyStake(p: number, price: number, bankroll: number): number {
  if (price <= 0 || price >= 1) return 0;
  const b = (1 - price) / price;
  const q = 1 - p;
  let f = (p * b - q) / b;
  if (f <= 0) return 0; // no edge → no bet
  f *= config.kellyFraction;
  const cap = config.maxPerTradePct;
  f = Math.min(f, cap);
  return Math.max(0, Math.round(bankroll * f * 100) / 100);
}
