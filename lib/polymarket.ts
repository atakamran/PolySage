// Polymarket CLOB live-trading adapter — GUARDED BY DEFAULT.
//
// This is the single place real money would move. It is intentionally inert
// until ALL of these are true:
//   1. config.enableLiveTrading === true   (ENABLE_LIVE_TRADING="I_UNDERSTAND_THE_RISK")
//   2. wallet + CLOB API credentials are present in .env
//   3. you install & wire the real client (see placeOrder below)
//
// Until then every call returns { ok:false } with a clear reason, so the rest
// of the app can call it safely in any mode.
import { config } from "./config";
import type { Signal } from "./types";

export interface LiveOrderResult {
  ok: boolean;
  orderId?: string;
  message: string;
}

export function liveTradingStatus(): { ready: boolean; reasons: string[] } {
  const reasons: string[] = [];
  if (!config.enableLiveTrading)
    reasons.push('Kill-switch off (set ENABLE_LIVE_TRADING="I_UNDERSTAND_THE_RISK").');
  if (!config.polymarketPrivateKey) reasons.push("POLYMARKET_PRIVATE_KEY missing.");
  if (!config.polymarketApiKey) reasons.push("POLYMARKET_API_KEY missing.");
  if (!config.polymarketApiSecret) reasons.push("POLYMARKET_API_SECRET missing.");
  if (!config.polymarketApiPassphrase) reasons.push("POLYMARKET_API_PASSPHRASE missing.");
  return { ready: reasons.length === 0, reasons };
}

/**
 * Place a real order on Polymarket's CLOB.
 *
 * To actually enable this:
 *   npm install @polymarket/clob-client ethers
 * then replace the body below with the real client, e.g.:
 *
 *   import { ClobClient } from "@polymarket/clob-client";
 *   import { Wallet } from "ethers";
 *   const wallet = new Wallet(config.polymarketPrivateKey);
 *   const client = new ClobClient(config.polymarketClobApi, 137, wallet, {
 *     key: config.polymarketApiKey,
 *     secret: config.polymarketApiSecret,
 *     passphrase: config.polymarketApiPassphrase,
 *   });
 *   const order = await client.createOrder({ tokenID, price, size, side });
 *   const resp = await client.postOrder(order);
 *
 * Start with a tiny size and verify on a single market before trusting it.
 */
export async function placeOrder(
  signal: Signal,
  sizeUsd: number,
  price: number
): Promise<LiveOrderResult> {
  const status = liveTradingStatus();
  if (!status.ready) {
    return {
      ok: false,
      message: `Live trading not armed: ${status.reasons.join(" ")}`,
    };
  }

  // ⛔ Real execution deliberately not implemented in this build.
  // The credentials are present and the kill-switch is on, but we still refuse
  // to move real money without you installing the CLOB client above on purpose.
  return {
    ok: false,
    message:
      "Credentials detected, but the CLOB client is not installed. Follow the steps in lib/polymarket.ts placeOrder() to enable real orders.",
  };
}
