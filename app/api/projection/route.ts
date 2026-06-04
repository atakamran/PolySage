import { NextResponse } from "next/server";
import { readState, computeAnalytics } from "@/lib/store";
import { config } from "@/lib/config";
import { project, type ProjectionInputs } from "@/lib/projection";

export const dynamic = "force-dynamic";

export async function GET() {
  const state = readState();
  const analytics = computeAnalytics();

  // Use the REAL measured win rate once there's a meaningful sample,
  // otherwise fall back to a conservative assumption so the forecast still renders.
  const closed = analytics.wins + analytics.losses;
  const measuredWinRate = closed >= 5 ? analytics.winRate : 0.57;

  const inputs: ProjectionInputs = {
    startingBalance: state.balance > 0 ? state.balance : state.startingBalance,
    winRate: measuredWinRate,
    avgEntryPrice: 0.5,                                  // typical near-term entry
    perTradeFraction: config.maxPerTradePct * config.kellyFraction, // half-Kelly capped
    lossFraction: 1,                                    // binary markets: a loser loses the stake
    avgHoldDays: 4,                                     // near-term (3–7d) markets
    maxConcurrent: config.maxOpenPositions,
  };

  const result = project(inputs);

  return NextResponse.json({
    ...result,
    basedOn: closed >= 5 ? "measured" : "assumed",
    measuredTrades: closed,
  });
}
