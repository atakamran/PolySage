"use client";
import { cn, fmtCompact, fmtPct } from "@/lib/utils";
import type { Trader } from "@/lib/types";

export function Leaderboard({ traders }: { traders: Trader[] }) {
  return (
    <div className="glass rounded-2xl p-5">
      <h3 className="mb-3 text-sm font-semibold text-white">Top Traders · Copy Leaderboard</h3>
      <div className="space-y-1">
        {traders.map((t) => (
          <div key={t.address} className="flex items-center gap-3 rounded-lg px-2 py-2 hover:bg-white/5">
            <span className="w-5 text-center font-mono text-xs text-muted">{t.rank}</span>
            <div className="flex h-8 w-8 items-center justify-center rounded-full bg-accent/20 text-xs font-semibold text-accent">
              {t.handle.slice(0, 2).toUpperCase()}
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium text-gray-200">{t.handle}</p>
              <p className="font-mono text-[11px] text-muted">{t.address}</p>
            </div>
            <div className="text-right">
              <p className="font-mono text-sm text-green-400">+${fmtCompact(t.pnl)}</p>
              <p className="text-[11px] text-muted">{fmtPct(t.winRate, 0)} win · {t.trades} trades</p>
            </div>
            <span
              className={cn(
                "rounded-md px-2 py-1 text-[10px] font-bold",
                t.copied ? "bg-accent/20 text-accent" : "bg-surface text-muted"
              )}
            >
              {t.copied ? "COPYING" : "COPY"}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
