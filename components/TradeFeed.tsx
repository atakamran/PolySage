"use client";
import { cn, fmtUsd, timeAgo } from "@/lib/utils";
import type { Trade } from "@/lib/types";
import { Activity } from "lucide-react";

export function TradeFeed({ trades }: { trades: Trade[] }) {
  return (
    <div className="glass rounded-[2rem] p-6 h-full flex flex-col">
      <div className="mb-6 flex items-center justify-between">
        <h3 className="text-lg font-bold text-white flex items-center gap-2">
          Global Activity
          <span className="flex h-1.5 w-1.5 rounded-full bg-green pulse-green" />
        </h3>
        <Activity size={16} className="text-muted" />
      </div>

      {trades.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center py-12 text-center opacity-50">
          <Activity size={32} className="mb-3 text-muted" />
          <p className="text-sm text-muted">Awaiting market signals...</p>
        </div>
      ) : (
        <div className="space-y-3 overflow-y-auto pr-2 custom-scrollbar flex-1 max-h-[500px]">
          {trades.map((t) => (
            <div
              key={t.id}
              className="group flex items-center gap-4 rounded-2xl border border-white/0 bg-white/[0.02] p-3 transition-all hover:border-white/10 hover:bg-white/5"
            >
              <div className={cn(
                "flex h-10 w-10 shrink-0 items-center justify-center rounded-xl font-mono text-[10px] font-bold",
                t.action === "close"
                  ? (t.pnl ?? 0) >= 0 ? "bg-green/10 text-green" : "bg-red/10 text-red"
                  : t.side === "YES" ? "bg-green/10 text-green" : "bg-red/10 text-red"
              )}>
                {t.action === "close" ? "EXIT" : t.side}
              </div>

              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium text-white/90">{t.question}</p>
                <div className="mt-1 flex items-center gap-2 text-[10px] font-medium text-muted/60">
                  <span>{timeAgo(t.timestamp)}</span>
                  <span>•</span>
                  <span>{(t.price * 100).toFixed(0)}¢</span>
                  <span>•</span>
                  <span className="uppercase tracking-widest text-accent/80 font-bold">{t.mode}</span>
                </div>
              </div>

              <div className="text-right shrink-0">
                {t.action === "close" ? (
                  <div className={cn(
                    "font-mono text-sm font-bold",
                    (t.pnl ?? 0) >= 0 ? "text-green" : "text-red"
                  )}>
                    {(t.pnl ?? 0) >= 0 ? "+" : ""}
                    {fmtUsd(t.pnl ?? 0)}
                  </div>
                ) : (
                  <div className="font-mono text-sm font-bold text-white/80">{fmtUsd(t.size)}</div>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
