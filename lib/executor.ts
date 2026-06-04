// paper / test / live execution.
import { v4 as uuid } from "uuid";
import type { Mode, Signal, Position, Trade } from "./types";
import { addPosition, appendTrade } from "./store";

export interface ExecResult {
  ok: boolean;
  position?: Position;
  message: string;
}

/**
 * Executes a sized signal.
 *  - paper: pure simulation, instantly books a position.
 *  - test:  same as paper but tagged + would call Bullpen CLI with --preview (dry run).
 *  - live:  GUARDED. Real execution is intentionally not wired up.
 */
export async function execute(signal: Signal, size: number, mode: Mode): Promise<ExecResult> {
  const price = signal.side === "YES" ? signal.marketProbability : 1 - signal.marketProbability;
  const shares = price > 0 ? Math.round((size / price) * 100) / 100 : 0;

  if (mode === "live") {
    return {
      ok: false,
      message:
        "LIVE execution is intentionally disabled in this build. Wire up Polymarket CLOB / Bullpen `--yes` in lib/executor.ts to enable real trades.",
    };
  }

  // paper + test both simulate the fill.
  const position: Position = {
    id: uuid(),
    marketId: signal.marketId,
    question: signal.question,
    side: signal.side,
    entryPrice: Math.round(price * 1000) / 1000,
    size,
    shares,
    status: "open",
    openedAt: new Date().toISOString(),
    mode,
  };

  addPosition(position);

  const trade: Trade = {
    id: position.id,
    marketId: signal.marketId,
    question: signal.question,
    side: signal.side,
    action: "open",
    price: position.entryPrice,
    size,
    mode,
    confidence: signal.confidence,
    edge: signal.edge,
    rationale: signal.rationale,
    timestamp: position.openedAt,
  };
  appendTrade(trade);

  const tag = mode === "test" ? "[TEST/preview] " : "[PAPER] ";
  return {
    ok: true,
    position,
    message: `${tag}Opened ${signal.side} ${shares} shares @ ${(price * 100).toFixed(1)}¢ for $${size}.`,
  };
}
