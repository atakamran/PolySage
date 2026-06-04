"use client";
import { TrendingUp, Dice5, CalendarRange } from "lucide-react";
import { fmtUsd, fmtPct, cn } from "@/lib/utils";

export interface Projection {
  basedOn: "measured" | "assumed";
  measuredTrades: number;
  evPerTrade: number;
  paths: number;
  inputs: { startingBalance: number; winRate: number };
  horizons: {
    days: number;
    label: string;
    trades: number;
    median: number;
    p10: number;
    p90: number;
    medianReturnPct: number;
    probProfit: number;
  }[];
}

export function ProjectionPanel({ projection }: { projection: Projection | null }) {
  if (!projection) return null;
  const base = projection.inputs.startingBalance;

  return (
    <div className="glass rounded-[2rem] p-6 animate-in">
      <div className="mb-5 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-accent/10 text-accent">
            <Dice5 size={18} />
          </div>
          <div>
            <h3 className="text-sm font-bold uppercase tracking-widest text-white">Balance Projection</h3>
            <p className="text-[11px] text-muted">
              Monte Carlo · {projection.paths.toLocaleString()} simulated paths
            </p>
          </div>
        </div>
        <span
          className={cn(
            "rounded-full px-2.5 py-1 text-[10px] font-bold uppercase tracking-wide",
            projection.basedOn === "measured" ? "bg-green/10 text-green" : "bg-white/5 text-muted"
          )}
        >
          {projection.basedOn === "measured"
            ? `From your ${projection.measuredTrades} trades`
            : "Assumed 57% win rate"}
        </span>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        {projection.horizons.map((h) => {
          const up = h.median >= base;
          return (
            <div
              key={h.days}
              className="card-gradient rounded-2xl border border-white/5 bg-white/[0.02] p-4 transition-all hover:border-accent/30"
            >
              <div className="flex items-center gap-2 text-[11px] font-bold uppercase tracking-widest text-muted">
                <CalendarRange size={12} className="text-accent" /> {h.label}
              </div>
              <div className="mt-3 font-mono text-2xl font-bold text-white">{fmtUsd(h.median)}</div>
              <div
                className={cn(
                  "mt-1 flex items-center gap-1 text-xs font-semibold",
                  up ? "text-green" : "text-red"
                )}
              >
                <TrendingUp size={12} className={up ? "" : "rotate-180"} />
                {h.medianReturnPct >= 0 ? "+" : ""}
                {fmtPct(h.medianReturnPct, 1)} median
              </div>

              <div className="mt-4 space-y-1.5 border-t border-white/5 pt-3 font-mono text-[11px] text-muted">
                <Row label="Likely range" value={`${fmtUsd(h.p10)} – ${fmtUsd(h.p90)}`} />
                <Row label="Win odds" value={fmtPct(h.probProfit, 0)} accent={h.probProfit >= 0.5} />
                <Row label="Trades" value={`${h.trades}`} />
              </div>
            </div>
          );
        })}
      </div>

      <p className="mt-4 text-[10px] leading-relaxed text-muted/60">
        Projection assumes your current edge holds. <b className="text-muted">Median</b> = the middle
        outcome; the range is the 10th–90th percentile of {projection.paths.toLocaleString()} runs.
        Past paper results do not predict real markets — this is a planning aid, not a promise.
      </p>
    </div>
  );
}

function Row({ label, value, accent }: { label: string; value: string; accent?: boolean }) {
  return (
    <div className="flex items-center justify-between">
      <span>{label}</span>
      <span className={cn("font-semibold", accent ? "text-green" : "text-white/80")}>{value}</span>
    </div>
  );
}
