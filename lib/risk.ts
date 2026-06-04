// Risk management gate. Returns null if a trade is allowed, or a reason string if blocked.
import { config } from "./config";
import type { AppState, Signal } from "./types";

export interface RiskResult {
  allowed: boolean;
  reason?: string;
  cappedSize: number;
}

export function checkRisk(signal: Signal, size: number, state: AppState): RiskResult {
  const openCount = state.positions.filter((p) => p.status === "open").length;

  if (signal.confidence < config.minConfidence)
    return { allowed: false, reason: `Confidence ${(signal.confidence * 100).toFixed(0)}% < ${config.minConfidence * 100}% min`, cappedSize: 0 };

  if (signal.edge < config.minEdge)
    return { allowed: false, reason: `Edge ${(signal.edge * 100).toFixed(1)}% < ${config.minEdge * 100}% min`, cappedSize: 0 };

  if (openCount >= config.maxOpenPositions)
    return { allowed: false, reason: `Max open positions (${config.maxOpenPositions}) reached`, cappedSize: 0 };

  if (size <= 0) return { allowed: false, reason: "Kelly size is zero", cappedSize: 0 };

  const cap = state.balance * config.maxPerTradePct;
  const cappedSize = Math.min(size, cap);

  if (cappedSize > state.balance)
    return { allowed: false, reason: "Insufficient balance", cappedSize: 0 };

  // already holding this market?
  if (state.positions.some((p) => p.status === "open" && p.marketId === signal.marketId))
    return { allowed: false, reason: "Already holding this market", cappedSize: 0 };

  return { allowed: true, cappedSize: Math.round(cappedSize * 100) / 100 };
}
