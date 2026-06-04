// JSON persistence + analytics. Single source of truth on disk.
import fs from "fs";
import path from "path";
import { config } from "./config";
import type { AppState, Trade, Analytics, Position, Mode } from "./types";

const DATA_DIR = path.join(process.cwd(), "data");
const STATE_FILE = path.join(DATA_DIR, "state.json");
const TRADES_FILE = path.join(DATA_DIR, "trades.json");

function ensureDir() {
  if (!fs.existsSync(DATA_DIR)) fs.mkdirSync(DATA_DIR, { recursive: true });
}

function defaultState(): AppState {
  return {
    mode: config.defaultMode,
    startingBalance: config.startingBalance,
    balance: config.startingBalance,
    realizedPnl: 0,
    positions: [],
    botEnabled: false,
  };
}

export function readState(): AppState {
  ensureDir();
  if (!fs.existsSync(STATE_FILE)) {
    const s = defaultState();
    fs.writeFileSync(STATE_FILE, JSON.stringify(s, null, 2));
    return s;
  }
  try {
    return { ...defaultState(), ...JSON.parse(fs.readFileSync(STATE_FILE, "utf-8")) };
  } catch {
    return defaultState();
  }
}

export function writeState(state: AppState): void {
  ensureDir();
  fs.writeFileSync(STATE_FILE, JSON.stringify(state, null, 2));
}

export function readTrades(): Trade[] {
  ensureDir();
  if (!fs.existsSync(TRADES_FILE)) return [];
  try {
    return JSON.parse(fs.readFileSync(TRADES_FILE, "utf-8"));
  } catch {
    return [];
  }
}

export function appendTrade(trade: Trade): void {
  const trades = readTrades();
  trades.unshift(trade);
  ensureDir();
  fs.writeFileSync(TRADES_FILE, JSON.stringify(trades.slice(0, 500), null, 2));
}

export function setMode(mode: Mode): AppState {
  const state = readState();
  state.mode = mode;
  writeState(state);
  return state;
}

export function resetAll(): AppState {
  const s = defaultState();
  writeState(s);
  ensureDir();
  fs.writeFileSync(TRADES_FILE, JSON.stringify([], null, 2));
  return s;
}

export function computeAnalytics(): Analytics {
  const state = readState();
  const trades = readTrades();

  const open = state.positions.filter((p) => p.status === "open");
  const unrealizedPnl = open.reduce((sum, p) => {
    // mark-to-market roughly at entry (no live price feed in paper mode)
    return sum + 0;
  }, 0);

  const closed = state.positions.filter((p) => p.status === "won" || p.status === "lost");
  const wins = closed.filter((p) => p.status === "won").length;
  const losses = closed.filter((p) => p.status === "lost").length;
  const winRate = closed.length ? wins / closed.length : 0;

  const totalPnl = state.realizedPnl + unrealizedPnl;
  const roi = state.startingBalance ? totalPnl / state.startingBalance : 0;

  // Build equity curve from closing trades.
  let equity = state.startingBalance;
  const curve: { t: string; equity: number }[] = [
    { t: "start", equity },
  ];
  [...trades]
    .reverse()
    .filter((t) => typeof t.pnl === "number")
    .forEach((t) => {
      equity += t.pnl || 0;
      curve.push({ t: t.timestamp, equity });
    });

  return {
    balance: state.balance,
    realizedPnl: state.realizedPnl,
    unrealizedPnl,
    totalPnl,
    winRate,
    totalTrades: trades.filter((t) => t.action !== "close").length,
    openPositions: open.length,
    wins,
    losses,
    roi,
    equityCurve: curve,
  };
}

export function addPosition(p: Position): void {
  const state = readState();
  state.positions.unshift(p);
  state.balance -= p.size;
  writeState(state);
}

export function resolvePosition(id: string, outcome: "won" | "lost"): void {
  const state = readState();
  const pos = state.positions.find((p) => p.id === id);
  if (!pos || pos.status !== "open") return;
  pos.status = outcome;
  pos.closedAt = new Date().toISOString();
  if (outcome === "won") {
    // payout = shares * $1; profit = payout - stake
    const payout = pos.shares;
    pos.pnl = payout - pos.size;
    state.balance += payout;
  } else {
    pos.pnl = -pos.size;
  }
  state.realizedPnl += pos.pnl;
  writeState(state);
  appendTrade({
    id: `${id}-close`,
    marketId: pos.marketId,
    question: pos.question,
    side: pos.side,
    action: "close",
    price: outcome === "won" ? 1 : 0,
    size: pos.size,
    mode: pos.mode,
    timestamp: new Date().toISOString(),
    pnl: pos.pnl,
  });
}
