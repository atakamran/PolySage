"use client";
import { cn, fmtPct, fmtUsd } from "@/lib/utils";

export interface ScanSignal {
  marketId: string;
  question: string;
  side: "YES" | "NO";
  trueProbability: number;
  marketProbability: number;
  edge: number;
  confidence: number;
  rationale: string;
  stake: number;
  status: string;
  detail: string;
}

export function SignalPanel({ signals }: { signals: ScanSignal[] }) {
  if (!signals.length) return null;
  return (
    <div className="glass rounded-2xl p-5">
      <h3 className="mb-3 text-sm font-semibold text-white">Latest Scan · AI Signals</h3>
      <div className="space-y-2 max-h-[420px] overflow-y-auto">
        {signals.map((s) => (
          <div key={s.marketId} className="rounded-xl border border-border bg-surface/40 p-3">
            <div className="flex items-start justify-between gap-3">
              <p className="min-w-0 flex-1 truncate text-sm text-gray-200">{s.question}</p>
              <span
                className={cn(
                  "shrink-0 rounded-md px-2 py-0.5 text-[10px] font-bold",
                  s.status === "executed"
                    ? "bg-accent/20 text-accent"
                    : s.status === "blocked"
                    ? "bg-red-500/15 text-red-400"
                    : "bg-surface text-muted"
                )}
              >
                {s.status.toUpperCase()}
              </span>
            </div>
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-muted">
              <span>side <b className={s.side === "YES" ? "text-green-400" : "text-red-400"}>{s.side}</b></span>
              <span>true {fmtPct(s.trueProbability, 0)}</span>
              <span>mkt {fmtPct(s.marketProbability, 0)}</span>
              <span>edge <b className={s.edge >= 0.05 ? "text-green-400" : "text-gray-400"}>{fmtPct(s.edge)}</b></span>
              <span>conf <b className={s.confidence >= 0.6 ? "text-green-400" : "text-gray-400"}>{fmtPct(s.confidence, 0)}</b></span>
              <span>stake {fmtUsd(s.stake)}</span>
            </div>
            <p className="mt-1.5 text-[11px] leading-relaxed text-gray-400">{s.rationale}</p>
            {s.detail && <p className="mt-1 text-[11px] italic text-muted">{s.detail}</p>}
          </div>
        ))}
      </div>
    </div>
  );
}
