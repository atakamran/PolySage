import { NextResponse } from "next/server";
import { readState, computeAnalytics } from "@/lib/store";
import { validateConfig, config } from "@/lib/config";

export const dynamic = "force-dynamic";

export async function GET() {
  const state = readState();
  const analytics = computeAnalytics();
  return NextResponse.json({
    state,
    analytics,
    warnings: validateConfig(),
    settings: {
      minConfidence: config.minConfidence,
      minEdge: config.minEdge,
      kellyFraction: config.kellyFraction,
      maxPerTradePct: config.maxPerTradePct,
      stopLossPct: config.stopLossPct,
      maxOpenPositions: config.maxOpenPositions,
      hasApiKey: !!config.anthropicApiKey,
      model: config.model,
    },
  });
}
