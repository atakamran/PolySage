"use client";
import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertCircle,
  RefreshCw,
  RotateCcw,
  TrendingUp,
  Wallet,
  Target,
  Sigma,
  Brain,
  Shield,
  Layers,
  Settings,
  Zap,
} from "lucide-react";
import { StatCard } from "@/components/StatCard";
import { ModeSwitch } from "@/components/ModeSwitch";
import { EquityChart } from "@/components/EquityChart";
import { TradeFeed } from "@/components/TradeFeed";
import { PositionsTable } from "@/components/PositionsTable";
import { TrendingMarkets } from "@/components/TrendingMarkets";
import { Leaderboard } from "@/components/Leaderboard";
import { SignalPanel, type ScanSignal } from "@/components/SignalPanel";
import { ProjectionPanel, type Projection } from "@/components/ProjectionPanel";
import { Logo } from "@/components/Logo";
import { fmtPct, fmtUsd, cn } from "@/lib/utils";
import type { Analytics, AppState, Market, Mode, Position, Trade, Trader } from "@/lib/types";

type ExpiryFilter = "all" | "3d" | "1w";

export default function Dashboard() {
  const [state, setState] = useState<AppState | null>(null);
  const [analytics, setAnalytics] = useState<Analytics | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [settings, setSettings] = useState<any>(null);
  const [trades, setTrades] = useState<Trade[]>([]);
  const [positions, setPositions] = useState<Position[]>([]);
  const [markets, setMarkets] = useState<Market[]>([]);
  const [traders, setTraders] = useState<Trader[]>([]);
  const [projection, setProjection] = useState<Projection | null>(null);
  const [scanSignals, setScanSignals] = useState<ScanSignal[]>([]);
  const [scanning, setScanning] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [expiry, setExpiry] = useState<ExpiryFilter>("all");

  const loadAll = useCallback(async () => {
    try {
      const [s, t, p, m, l, pr] = await Promise.all([
        fetch("/api/state").then((r) => r.json()),
        fetch("/api/trades").then((r) => r.json()),
        fetch("/api/positions").then((r) => r.json()),
        fetch("/api/markets").then((r) => r.json()),
        fetch("/api/leaderboard").then((r) => r.json()),
        fetch("/api/projection").then((r) => r.json()),
      ]);
      setState(s.state);
      setAnalytics(s.analytics);
      setWarnings(s.warnings);
      setSettings(s.settings);
      setTrades(t.trades);
      setPositions(p.positions);
      setMarkets(m.markets);
      setTraders(l.traders);
      setProjection(pr);
    } catch (e) {
      console.error("Failed to sync data", e);
    }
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
        flash(`Scan complete · ${report.marketsScanned} markets analyzed · ${report.executed} simulations opened.`);
      }
      await loadAll();
    } finally {
      setScanning(false);
    }
  };

  const changeMode = async (mode: Mode) => {
    const r = await fetch("/api/mode", { method: "POST", body: JSON.stringify({ mode }) }).then((r) => r.json());
    if (r.state) setState(r.state);
    if (mode === "live") flash("Live mode armed — orders route through the guarded Polymarket adapter.");
  };

  const resolve = async (id: string, outcome: "won" | "lost") => {
    await fetch("/api/positions", { method: "POST", body: JSON.stringify({ id, outcome }) });
    await loadAll();
  };

  const reset = async () => {
    if (!confirm("Reset account back to the starting balance and clear all trade history?")) return;
    await fetch("/api/reset", { method: "POST" });
    setScanSignals([]);
    await loadAll();
    flash("Account reset to starting configuration.");
  };

  if (!state || !analytics) {
    return (
      <div className="flex h-screen flex-col items-center justify-center gap-5 bg-bg text-white">
        <div className="animate-pulse">
          <Logo size={56} />
        </div>
        <p className="animate-pulse text-xs font-semibold tracking-[0.3em] text-muted uppercase">Initializing desk…</p>
      </div>
    );
  }

  const pnlTone = analytics.totalPnl >= 0 ? "up" : "down";

  // Expected value per trade (from the projection engine) and 30-day projected return.
  const ev = projection?.evPerTrade ?? 0;
  const proj30 = projection?.horizons.find((h) => h.days === 30);
  const projReturn = proj30?.medianReturnPct ?? 0;

  // Active Simulations expiry filter.
  const now = Date.now();
  const filteredPositions = positions.filter((p) => {
    if (expiry === "all") return true;
    if (!p.estimatedCloseDate) return false;
    const delta = new Date(p.estimatedCloseDate).getTime() - now;
    if (delta < 0) return false;
    return expiry === "3d" ? delta <= 3 * 86400000 : delta <= 7 * 86400000;
  });

  return (
    <div className="relative min-h-screen overflow-x-hidden">
      {/* Background glow */}
      <div className="fixed -left-20 -top-20 h-[500px] w-[500px] rounded-full bg-accent/5 blur-[120px] pointer-events-none" />
      <div className="fixed -right-20 bottom-0 h-[500px] w-[500px] rounded-full bg-accent/[0.04] blur-[120px] pointer-events-none" />

      <main className="relative mx-auto max-w-[1400px] px-6 py-8 md:px-12">
        {/* Header */}
        <header className="mb-10 flex flex-wrap items-center justify-between gap-6 md:flex-nowrap">
          <div className="flex items-center gap-4">
            <div className="gold-ring flex h-14 w-14 items-center justify-center rounded-[1.25rem] bg-surface transition-transform hover:scale-105">
              <Logo size={34} />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-2xl font-extrabold tracking-tight text-white md:text-3xl">
                  Poly<span className="text-gold">Sage</span>
                </h1>
                <span className="rounded-full bg-accent/10 px-2 py-0.5 text-[10px] font-bold uppercase tracking-tight text-accent ring-1 ring-accent/20">
                  paper
                </span>
              </div>
              <p className="mt-1 text-sm font-medium text-muted">AI prediction-market trading desk · crypto &amp; politics</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <ModeSwitch mode={state.mode} onChange={changeMode} />
            <button
              onClick={runScan}
              disabled={scanning}
              className={cn(
                "group relative flex h-11 items-center gap-2 overflow-hidden rounded-2xl bg-accent px-6 text-sm font-bold text-[#1a1407] transition-all hover:scale-105 active:scale-95 disabled:opacity-50",
                scanning && "animate-pulse"
              )}
            >
              <RefreshCw size={18} className={scanning ? "animate-spin" : "group-hover:rotate-180 transition-transform duration-500"} />
              {scanning ? "Scanning markets…" : "Run AI Scan"}
            </button>
            <button
              onClick={reset}
              className="flex h-11 w-11 items-center justify-center rounded-2xl border border-white/5 bg-white/5 text-muted transition-all hover:bg-red/10 hover:text-red hover:border-red/20"
            >
              <RotateCcw size={18} />
            </button>
          </div>
        </header>

        {/* Warnings */}
        {warnings.length > 0 && (
          <div className="mb-8 animate-in">
            <div className="flex flex-col gap-2 rounded-[1.5rem] border border-yellow-400/20 bg-yellow-400/[0.03] p-4 backdrop-blur-md">
              {warnings.map((w, i) => (
                <p key={i} className="flex items-center gap-3 text-xs font-semibold uppercase tracking-wide text-yellow-500/80">
                  <AlertCircle size={14} /> {w}
                </p>
              ))}
            </div>
          </div>
        )}

        {/* Performance Metrics */}
        <section className="mb-8 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatCard
            label="Paper Balance"
            value={fmtUsd(analytics.balance)}
            sub={`${analytics.totalPnl >= 0 ? "+" : ""}${fmtUsd(analytics.totalPnl)} P&L · start ${fmtUsd(state.startingBalance)}`}
            tone={pnlTone}
            icon={<Wallet size={20} />}
            trend={analytics.roi >= 0 ? "Up" : "Down"}
          />
          <StatCard
            label="Win Rate"
            value={fmtPct(analytics.winRate, 0)}
            sub={`${analytics.wins} won · ${analytics.losses} lost`}
            icon={<Target size={20} />}
            trend="Measured"
          />
          <StatCard
            label="Expected Value / Trade"
            value={`${ev >= 0 ? "+" : ""}${fmtPct(ev, 1)}`}
            sub="Per dollar staked, at current edge"
            tone={ev >= 0 ? "up" : "down"}
            icon={<Sigma size={20} />}
          />
          <StatCard
            label="Projected Return · 30d"
            value={`${projReturn >= 0 ? "+" : ""}${fmtPct(projReturn, 0)}`}
            sub={proj30 ? `Median ${fmtUsd(proj30.median)} · ${fmtPct(proj30.probProfit, 0)} win odds` : "—"}
            tone={projReturn >= 0 ? "up" : "down"}
            icon={<TrendingUp size={20} />}
          />
        </section>

        {/* System Settings Banner */}
        {settings && (
          <div className="mb-10 flex flex-wrap items-center gap-x-8 gap-y-3 rounded-2xl bg-white/[0.01] px-6 py-3 ring-1 ring-white/5 animate-in">
            <div className="flex items-center gap-2 text-[10px] font-bold uppercase tracking-widest text-muted">
              <Settings size={12} className="text-accent" />
              Risk controls
            </div>
            <div className="flex flex-wrap gap-6 font-mono text-[11px] text-white/50">
              <span className="flex items-center gap-1.5"><Shield size={10} className="text-green" /> MIN CONF: <b className="text-white">{fmtPct(settings.minConfidence, 0)}</b></span>
              <span className="flex items-center gap-1.5"><Zap size={10} className="text-accent" /> MIN EDGE: <b className="text-white">{fmtPct(settings.minEdge, 0)}</b></span>
              <span className="flex items-center gap-1.5"><Layers size={10} className="text-accent" /> KELLY: <b className="text-white">{settings.kellyFraction}×</b></span>
              <span className="flex items-center gap-1.5"><Activity size={10} className="text-muted" /> MAX OPEN: <b className="text-white">{settings.maxOpenPositions}</b></span>
            </div>
          </div>
        )}

        {/* Main grid */}
        <div className="grid grid-cols-1 gap-8 lg:grid-cols-12">
          {/* Left column */}
          <div className="space-y-8 lg:col-span-8">
            <EquityChart data={analytics.equityCurve} />
            <ProjectionPanel projection={projection} />
            <div className="grid grid-cols-1 gap-8 md:grid-cols-2">
              <SignalPanel signals={scanSignals} />
              <TradeFeed trades={trades} />
            </div>
          </div>

          {/* Side column */}
          <div className="space-y-8 lg:col-span-4">
            <div className="sticky top-8 flex flex-col gap-8">
              {/* Active Simulations with expiry filter */}
              <div>
                <div className="mb-3 flex items-center gap-2">
                  {(["all", "3d", "1w"] as ExpiryFilter[]).map((f) => (
                    <button
                      key={f}
                      onClick={() => setExpiry(f)}
                      className={cn(
                        "rounded-full px-3 py-1 text-[11px] font-bold uppercase tracking-wide transition-all",
                        expiry === f ? "tab-active" : "bg-white/5 text-muted hover:text-white"
                      )}
                    >
                      {f === "all" ? "All" : f === "3d" ? "≤ 3 Days" : "≤ 1 Week"}
                    </button>
                  ))}
                </div>
                <PositionsTable positions={filteredPositions} onResolve={resolve} />
              </div>
              <TrendingMarkets markets={markets} />
            </div>
          </div>
        </div>

        {/* Leaderboard */}
        <section className="mt-12">
          <Leaderboard traders={traders} />
        </section>

        <footer className="mt-20 border-t border-white/5 py-12 text-center">
          <div className="mb-4 flex items-center justify-center gap-3 text-muted opacity-50">
            <Brain size={16} />
            <div className="h-4 w-px bg-white/10" />
            <p className="text-[10px] font-bold uppercase tracking-widest">PolySage · paper-first trading desk</p>
          </div>
          <p className="mx-auto max-w-2xl px-6 text-xs leading-relaxed text-muted/60">
            Signals are probabilistic estimates, not guarantees. Projections assume your current edge holds and do not
            predict real markets. Paper trade first, prove your win rate over weeks, and only ever risk money you can
            afford to lose.
          </p>
        </footer>

        {/* Toast */}
        {toast && (
          <div className="fixed bottom-10 left-1/2 z-50 -translate-x-1/2 rounded-[1.25rem] bg-accent px-6 py-4 text-sm font-bold text-[#1a1407] shadow-[0_20px_50px_rgba(0,0,0,0.5)] animate-in ring-4 ring-black/40">
            {toast}
          </div>
        )}
      </main>
    </div>
  );
}
