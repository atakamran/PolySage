// paper / live execution.
import { v4 as uuid } from "uuid";
import type { Mode, Signal, Position, Trade } from "./types";
import { addPosition, appendTrade } from "./store";
import { placeOrder } from "./polymarket";

export interface ExecResult {
  ok: boolean;
  position?: Position;
  message: string;
}

/**
 * Executes a sized signal.
 *  - paper: pure simulation, instantly books a position.
 *  - live:  GUARDED. Real execution is intentionally not wired up.
 */
export async function execute(signal: Signal, size: number, mode: Mode, marketEndDate?: string): Promise<ExecResult> {
  const price = signal.side === "YES" ? signal.marketProbability : 1 - signal.marketProbability;
  const shares = price > 0 ? Math.round((size / price) * 100) / 100 : 0;

  if (mode === "live") {
    // Route through the guarded Polymarket adapter. It refuses unless fully armed.
    const live = await placeOrder(signal, size, price);
    if (!live.ok) return { ok: false, message: `[LIVE] ${live.message}` };
    // If a real order succeeded we still record it locally for the dashboard.
    const livePos: Position = {
      id: live.orderId ?? uuid(),
      marketId: signal.marketId,
      question: signal.question,
      side: signal.side,
      entryPrice: Math.round(price * 1000) / 1000,
      size,
      shares,
      status: "open",
      openedAt: new Date().toISOString(),
      estimatedCloseDate: marketEndDate,
      mode,
      confidence: signal.confidence,
      edge: signal.edge,
    };
    addPosition(livePos);
    appendTrade({
      id: livePos.id,
      marketId: signal.marketId,
      question: signal.question,
      side: signal.side,
      action: "open",
      price: livePos.entryPrice,
      size,
      mode,
      confidence: signal.confidence,
      edge: signal.edge,
      rationale: signal.rationale,
      timestamp: livePos.openedAt,
    });
    return { ok: true, position: livePos, message: `[LIVE] Order placed: ${live.message}` };
  }

  // paper mode simulates the fill.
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
    estimatedCloseDate: marketEndDate,
    mode,
    confidence: signal.confidence,
    edge: signal.edge,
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

  const tag = "[PAPER] ";
  return {
    ok: true,
    position,
    message: `${tag}Opened ${signal.side} ${shares} shares @ ${(price * 100).toFixed(1)}¢ for $${size}.`,
  };
}
