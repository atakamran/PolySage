// The main scan → signal → size → risk → execute loop.
import { fetchMarkets } from "./datasources";
import { generateSignals } from "./signals";
import { kellyStake } from "./kelly";
import { checkRisk } from "./risk";
import { execute } from "./executor";
import { readState, writeState } from "./store";
import type { Signal } from "./types";

export interface ScanReport {
  scannedAt: string;
  marketsScanned: number;
  signals: (Signal & { stake: number; status: string; detail: string })[];
  executed: number;
}

export async function runScan(): Promise<ScanReport> {
  const state = readState();
  const markets = await fetchMarkets();
  const signals = await generateSignals(markets);

  const report: ScanReport = {
    scannedAt: new Date().toISOString(),
    marketsScanned: markets.length,
    signals: [],
    executed: 0,
  };

  for (const signal of signals) {
    // re-read state so successive executions see updated balance / open count
    const live = readState();
    const ourProb = signal.side === "YES" ? signal.trueProbability : 1 - signal.trueProbability;
    const price = signal.side === "YES" ? signal.marketProbability : 1 - signal.marketProbability;
    const stake = kellyStake(ourProb, price, live.balance);
    const risk = checkRisk(signal, stake, live);

    let status = "skipped";
    let detail = risk.reason ?? "";

    // Find market end date for position tracking
    const market = markets.find((m) => m.id === signal.marketId);
    const marketEndDate = market?.endDate;

    if (risk.allowed) {
      const result = await execute(signal, risk.cappedSize, live.mode, marketEndDate);
      if (result.ok) {
        status = "executed";
        detail = result.message;
        report.executed++;
      } else {
        status = "blocked";
        detail = result.message;
      }
    }

    report.signals.push({ ...signal, stake: risk.cappedSize || stake, status, detail });
  }

  const fresh = readState();
  fresh.lastScan = report.scannedAt;
  writeState(fresh);
  return report;
}
