"use client";
import { cn, fmtUsd, timeUntil, holdDuration } from "@/lib/utils";
import type { Position } from "@/lib/types";
import { Clock, TrendingUp, TrendingDown, Target, ExternalLink } from "lucide-react";

export function PositionsTable({
  positions,
  onResolve,
}: {
  positions: Position[];
  onResolve: (id: string, outcome: "won" | "lost") => void;
}) {
  const open = positions.filter((p) => p.status === "open");

  return (
    <div className="glass rounded-[2rem] p-6">
      <div className="mb-6 flex items-center justify-between">
        <h3 className="text-lg font-bold text-white flex items-center gap-2">
          Open Positions
          <span className="rounded-full bg-accent/20 px-2.5 py-0.5 text-xs text-accent">{open.length}</span>
        </h3>
        <span className="text-[10px] uppercase tracking-widest text-muted font-bold">Live Execution</span>
      </div>

      {open.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-12 text-center">
          <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-white/5 text-muted">
            <Target size={24} />
          </div>
          <p className="text-sm text-muted">Scanning for entries...</p>
        </div>
      ) : (
        <div className="space-y-4">
          {open.map((p) => (
            <div key={p.id} className="group relative overflow-hidden rounded-[1.5rem] border border-white/5 bg-white/[0.03] p-4 transition-all hover:bg-white/[0.06]">
              <div className="flex items-start justify-between gap-4">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 mb-1">
                    <span className={cn(
                      "rounded-lg px-2 py-0.5 text-[10px] font-bold uppercase",
                      p.side === "YES" ? "bg-green/10 text-green" : "bg-red/10 text-red"
                    )}>
                      {p.side}
                    </span>
                    <p className="truncate text-sm font-semibold text-white/90">{p.question}</p>
                  </div>

                  <div className="grid grid-cols-2 gap-y-2 mt-3">
                    <div className="flex items-center gap-1.5 text-muted">
                      <Clock size={12} />
                      <span className="text-[11px]">Hold: {holdDuration(p.openedAt)}</span>
                    </div>
                    <div className="flex items-center gap-1.5 text-muted">
                      <Target size={12} />
                      <span className="text-[11px]">Entry: {(p.entryPrice * 100).toFixed(0)}¢</span>
                    </div>
                    {p.estimatedCloseDate && (
                      <div className="flex items-center gap-1.5 text-muted">
                        <ExternalLink size={12} />
                        <span className="text-[11px]">Ends in: {timeUntil(p.estimatedCloseDate)}</span>
                      </div>
                    )}
                    <div className="flex items-center gap-1.5 text-muted">
                      <TrendingUp size={12} className={cn(p.edge && p.edge > 0.05 ? "text-green" : "")} />
                      <span className="text-[11px]">Edge: {(p.edge ? p.edge * 100 : 0).toFixed(1)}%</span>
                    </div>
                  </div>
                </div>

                <div className="flex flex-col items-end justify-between self-stretch">
                  <div className="text-right">
                    <div className="text-sm font-mono font-bold text-white">{fmtUsd(p.size)}</div>
                    <div className={cn(
                      "flex items-center justify-end gap-1 text-[10px] font-bold",
                      (p.unrealizedPnl ?? 0) >= 0 ? "text-green" : "text-red"
                    )}>
                      {(p.unrealizedPnl ?? 0) >= 0 ? <TrendingUp size={10} /> : <TrendingDown size={10} />}
                      {fmtUsd(p.unrealizedPnl ?? 0)}
                    </div>
                  </div>

                  <div className="flex gap-1.5 mt-4">
                    <button
                      onClick={() => onResolve(p.id, "won")}
                      className="rounded-xl bg-green/10 px-3 py-1.5 text-[11px] font-bold text-green transition hover:bg-green/20"
                    >
                      WIN
                    </button>
                    <button
                      onClick={() => onResolve(p.id, "lost")}
                      className="rounded-xl bg-red/10 px-3 py-1.5 text-[11px] font-bold text-red transition hover:bg-red/20"
                    >
                      LOSS
                    </button>
                  </div>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
