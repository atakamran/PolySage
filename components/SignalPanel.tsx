"use client";
import { cn, fmtPct, fmtUsd } from "@/lib/utils";
import { Brain, Zap, ShieldCheck, AlertCircle } from "lucide-react";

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
    <div className="glass rounded-[2rem] p-6 animate-in">
      <div className="mb-6 flex items-center justify-between">
        <h3 className="text-lg font-bold text-white flex items-center gap-3">
          AI Signal Engine
          <div className="flex h-5 w-5 items-center justify-center rounded-lg bg-accent/20 text-accent">
            <Brain size={14} />
          </div>
        </h3>
        <div className="flex items-center gap-2 text-[10px] font-bold text-muted uppercase tracking-widest">
          <span className="flex h-1.5 w-1.5 rounded-full bg-accent animate-pulse" />
          Neural Scan Active
        </div>
      </div>

      <div className="space-y-4 max-h-[500px] overflow-y-auto pr-2 custom-scrollbar">
        {signals.map((s) => (
          <div
            key={s.marketId}
            className={cn(
              "relative overflow-hidden rounded-[1.5rem] border p-4 transition-all",
              s.status === "executed"
                ? "border-accent/30 bg-accent/5"
                : "border-white/5 bg-white/[0.02]"
            )}
          >
            <div className="flex items-start justify-between gap-4">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className={cn(
                    "rounded-lg px-2 py-0.5 text-[10px] font-bold uppercase",
                    s.status === "executed" ? "bg-accent/20 text-accent" : "bg-white/10 text-muted"
                  )}>
                    {s.status}
                  </span>
                  <span className="text-[10px] font-medium text-muted/60">{s.side} Siding</span>
                </div>
                <p className="mt-2 text-sm font-semibold text-white/90 leading-tight">{s.question}</p>
              </div>

              <div className="text-right">
                <div className="text-sm font-mono font-bold text-white">{fmtUsd(s.stake)}</div>
                <div className="text-[9px] font-bold text-muted uppercase">Sized Stake</div>
              </div>
            </div>

            <div className="mt-4 grid grid-cols-4 gap-2">
              <div className="rounded-xl bg-white/5 p-2 text-center">
                <div className="text-xs font-mono font-bold text-white">{fmtPct(s.trueProbability, 0)}</div>
                <div className="text-[8px] font-bold text-muted uppercase">True P</div>
              </div>
              <div className="rounded-xl bg-white/5 p-2 text-center">
                <div className="text-xs font-mono font-bold text-white">{fmtPct(s.marketProbability, 0)}</div>
                <div className="text-[8px] font-bold text-muted uppercase">Mkt P</div>
              </div>
              <div className="rounded-xl bg-white/5 p-2 text-center">
                <div className={cn("text-xs font-mono font-bold", s.edge >= 0.05 ? "text-green" : "text-white")}>
                  {fmtPct(s.edge)}
                </div>
                <div className="text-[8px] font-bold text-muted uppercase">Edge</div>
              </div>
              <div className="rounded-xl bg-white/5 p-2 text-center">
                <div className={cn("text-xs font-mono font-bold", s.confidence >= 0.6 ? "text-accent" : "text-white")}>
                  {fmtPct(s.confidence, 0)}
                </div>
                <div className="text-[8px] font-bold text-muted uppercase">Conf.</div>
              </div>
            </div>

            <div className="mt-3 flex gap-2 rounded-xl bg-black/20 p-3">
              <div className="mt-0.5 shrink-0 text-accent">
                <Zap size={12} />
              </div>
              <p className="text-[11px] leading-relaxed text-muted font-medium italic">"{s.rationale}"</p>
            </div>

            {s.detail && (
              <div className="mt-2 flex items-center gap-1.5 px-1 text-[10px] font-medium text-muted/50">
                <ShieldCheck size={10} />
                <span>{s.detail}</span>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
