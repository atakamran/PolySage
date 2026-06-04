"use client";
import { cn, fmtCompact, fmtPct } from "@/lib/utils";
import type { Trader } from "@/lib/types";
import { Trophy, Copy, Check } from "lucide-react";

export function Leaderboard({ traders }: { traders: Trader[] }) {
  return (
    <div className="glass rounded-[2rem] p-6">
      <div className="mb-6 flex items-center justify-between">
        <h3 className="text-lg font-bold text-white flex items-center gap-2">
          Alpha Tracker
          <Trophy size={18} className="text-yellow-400" />
        </h3>
        <span className="text-[10px] uppercase font-bold tracking-widest text-muted">Copy Tradable</span>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {traders.map((t) => (
          <div
            key={t.address}
            className="group flex items-center gap-4 rounded-2xl border border-white/5 bg-white/[0.02] p-4 transition-all hover:bg-white/[0.05] hover:border-white/10"
          >
            <div className="relative">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-accent/20 text-lg font-bold text-accent transition-transform group-hover:scale-110">
                {t.handle.slice(0, 1).toUpperCase()}
              </div>
              <div className="absolute -bottom-1 -right-1 flex h-5 w-5 items-center justify-center rounded-lg bg-black text-[10px] font-bold text-white border border-white/10">
                #{t.rank}
              </div>
            </div>

            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-bold text-white/90">{t.handle}</p>
              <div className="mt-1 flex items-center gap-1.5">
                <span className="font-mono text-[9px] text-muted truncate">{t.address}</span>
              </div>
              <div className="mt-1 flex items-center gap-2">
                <span className="text-[10px] font-bold text-green">+${fmtCompact(t.pnl)}</span>
                <span className="text-[10px] font-medium text-muted">{fmtPct(t.winRate, 0)} Win</span>
              </div>
            </div>

            <button
              className={cn(
                "flex h-8 items-center gap-1.5 rounded-xl px-3 text-[10px] font-bold transition-all",
                t.copied
                  ? "bg-accent text-white shadow-[0_0_10px_rgba(99,102,241,0.3)]"
                  : "bg-white/5 text-muted hover:bg-white/10 hover:text-white"
              )}
            >
              {t.copied ? (
                <>
                  <Check size={12} />
                  ACTIVE
                </>
              ) : (
                <>
                  <Copy size={12} />
                  COPY
                </>
              )}
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}
