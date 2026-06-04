"use client";
import { useCallback, useEffect, useState } from "react";
import { Activity, AlertTriangle, RefreshCw, RotateCcw, TrendingUp, Wallet, Target, Trophy } from "lucide-react";
import { StatCard } from "@/components/StatCard";
import { ModeSwitch } from "@/components/ModeSwitch";
import { EquityChart } from "@/components/EquityChart";
import { TradeFeed } from "@/components/TradeFeed";
import { PositionsTable } from "@/components/PositionsTable";
import { TrendingMarkets } from "@/components/TrendingMarkets";
import { Leaderboard } from "@/components/Leaderboard";
import { SignalPanel, type ScanSignal } from "@/components/SignalPanel";
import { fmtPct, fmtUsd } from "@/lib/utils";
import type { Analytics, AppState, Market, Mode, Position, Trade, Trader } from "@/lib/types";

export default function Dashboard() {
  const [state, setState] = useState<AppState | null>(null);
  const [analytics, setAnalytics] = useState<Analytics | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [settings, setSettings] = useState<any>(null);
  const [trades, setTrades] = useState<Trade[]>([]);
  const [positions, setPositions] = useState<Position[]>([]);
  const [markets, setMarkets] = useState<Market[]>([]);
  const [traders, setTraders] = useState<Trader[]>([]);
  const [scanSignals, setScanSignals] = useState<ScanSignal[]>([]);
  const [scanning, setScanning] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    const [s, t, p, m, l] = await Promise.all([
      fetch("/api/state").then((r) => r.json()),
      fetch("/api/trades").then((r) => r.json()),
      fetch("/api/positions").then((r) => r.json()),
      fetch("/api/markets").then((r) => r.json()),
      fetch("/api/leaderboard").then((r) => r.json()),
    ]);
    setState(s.state);
    setAnalytics(s.analytics);
    setWarnings(s.warnings);
    setSettings(s.settings);
    setTrades(t.trades);
    setPositions(p.positions);
    setMarkets(m.markets);
    setTraders(l.traders);
  }, []);

  useEffect(() => {
    loadAll();
    const id = setInterval(loadAll, 10000);
    return () => clearInterval(id);
  }, [loadAll]);

  const flash = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 3500);
  };

  const runScan = async () => {
    setScanning(true);
    try {
      const report = await fetch("/api/scan", { method: "POST" }).then((r) => r.json());
      if (report.error) flash(`Scan failed: ${report.error}`);
      else {
        setScanSignals(report.signals ?? []);
        flash(`Scanned ${report.marketsScanned} markets · executed ${report.executed} trade(s).`);
      }
      await loadAll();
    } finally {
      setScanning(false);
    }
  };

  const changeMode = async (mode: Mode) => {
    const r = await fetch("/api/mode", { method: "POST", body: JSON.stringify({ mode }) }).then((r) => r.json());
    if (r.state) setState(r.state);
    if (mode === "live") flash("⚠ Live mode selected — real execution is guarded and disabled in this build.");
  };

  const resolve = async (id: string, outcome: "won" | "lost") => {
    await fetch("/api/positions", { method: "POST", body: JSON.stringify({ id, outcome }) });
    await loadAll();
  };

  const reset = async () => {
    if (!confirm("Reset bankroll, positions and trade history to defaults?")) return;
    await fetch("/api/reset", { method: "POST" });
    setScanSignals([]);
    await loadAll();
    flash("Account reset to starting balance.");
  };

  if (!state || !analytics) {
    return (
      <div className="flex h-screen items-center justify-center text-muted">
        <RefreshCw className="mr-2 animate-spin" size={18} /> Loading PolySage…
      </div>
    );
  }

  const pnlTone = analytics.totalPnl >= 0 ? "up" : "down";

  return (
    <main className="mx-auto max-w-7xl px-4 py-6 md:px-8">
      {/* Header */}
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-gradient-to-br from-accent to-accent-dim text-lg font-bold text-white glow">
            PS
          </div>
          <div>
            <h1 className="text-xl font-bold text-white">PolySage</h1>
            <p className="text-xs text-muted">AI-powered Polymarket trading desk</p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <ModeSwitch mode={state.mode} onChange={changeMode} />
          <button
            onClick={runScan}
            disabled={scanning}
            className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-sm font-semibold text-white transition hover:bg-accent-dim disabled:opacity-50"
          >
            <RefreshCw size={15} className={scanning ? "animate-spin" : ""} />
            {scanning ? "Scanning…" : "Run Scan"}
          </button>
          <button
            onClick={reset}
            title="Reset account"
            className="flex items-center gap-2 rounded-xl border border-border bg-surface/60 px-3 py-2 text-sm text-muted transition hover:text-white"
          >
            <RotateCcw size={15} />
          </button>
        </div>
      </header>

      {/* Warnings */}
      {warnings.length > 0 && (
        <div className="mt-4 flex flex-col gap-1 rounded-xl border border-yellow-400/30 bg-yellow-400/5 p-3">
          {warnings.map((w, i) => (
            <p key={i} className="flex items-center gap-2 text-xs text-yellow-400">
              <AlertTriangle size={13} /> {w}
            </p>
          ))}
        </div>
      )}

      {/* Stats */}
      <section className="mt-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatCard label="Balance" value={fmtUsd(analytics.balance)} sub={`Start ${fmtUsd(state.startingBalance)}`} icon={<Wallet size={15} />} />
        <StatCard label="Total P&L" value={`${analytics.totalPnl >= 0 ? "+" : ""}${fmtUsd(analytics.totalPnl)}`} sub={`ROI ${fmtPct(analytics.roi)}`} tone={pnlTone} icon={<TrendingUp size={15} />} />
        <StatCard label="Win Rate" value={fmtPct(analytics.winRate, 0)} sub={`${analytics.wins}W · ${analytics.losses}L`} icon={<Target size={15} />} />
        <StatCard label="Open Positions" value={`${analytics.openPositions}/${settings?.maxOpenPositions ?? 3}`} sub={`${analytics.totalTrades} total trades`} icon={<Activity size={15} />} />
      </section>

      {/* Settings strip */}
      {settings && (
        <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 rounded-xl border border-border bg-surface/40 px-4 py-2 font-mono text-[11px] text-muted">
          <span>mode <b className="text-white uppercase">{state.mode}</b></span>
          <span>model <b className="text-white">{settings.model}</b></span>
          <span>min conf <b className="text-white">{fmtPct(settings.minConfidence, 0)}</b></span>
          <span>min edge <b className="text-white">{fmtPct(settings.minEdge, 0)}</b></span>
          <span>kelly <b className="text-white">{settings.kellyFraction}×</b></span>
          <span>per-trade cap <b className="text-white">{fmtPct(settings.maxPerTradePct, 0)}</b></span>
          <span>stop-loss <b className="text-white">{fmtPct(settings.stopLossPct, 0)}</b></span>
          <span>API key <b className={settings.hasApiKey ? "text-green-400" : "text-red-400"}>{settings.hasApiKey ? "set" : "missing (mock)"}</b></span>
        </div>
      )}

      {/* Main grid */}
      <section className="mt-5 grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <EquityChart data={analytics.equityCurve} />
          <SignalPanel signals={scanSignals} />
          <TradeFeed trades={trades} />
        </div>
        <div className="space-y-4">
          <PositionsTable positions={positions} onResolve={resolve} />
          <TrendingMarkets markets={markets} />
        </div>
      </section>

      <section className="mt-4">
        <Leaderboard traders={traders} />
      </section>

      <footer className="mt-8 flex items-center justify-center gap-2 pb-6 text-center text-[11px] text-muted">
        <Trophy size={12} /> PolySage · Paper-trade first. Markets are competitive — no system reliably beats them. Risk only what you can afford to lose.
      </footer>

      {/* Toast */}
      {toast && (
        <div className="fixed bottom-6 left-1/2 z-50 -translate-x-1/2 rounded-xl border border-border bg-surface px-5 py-3 text-sm text-white shadow-2xl animate-fade-in">
          {toast}
        </div>
      )}
    </main>
  );
}
