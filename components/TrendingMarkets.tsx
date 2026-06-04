"use client";
import { fmtCompact } from "@/lib/utils";
import type { Market } from "@/lib/types";

export function TrendingMarkets({ markets }: { markets: Market[] }) {
  return (
    <div className="glass rounded-2xl p-5">
      <h3 className="mb-3 text-sm font-semibold text-white">Trending Markets</h3>
      <div className="space-y-2 max-h-[420px] overflow-y-auto">
        {markets.map((m) => (
          <div key={m.id} className="rounded-xl border border-border bg-surface/40 p-3">
            <div className="flex items-center justify-between gap-3">
              <div className="min-w-0">
                <p className="truncate text-sm text-gray-200">{m.question}</p>
                <p className="text-[11px] text-muted">
                  {m.category} · ${fmtCompact(m.volume24h)} 24h vol
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                <div className="rounded-md bg-green-500/15 px-2 py-1 text-center">
                  <div className="font-mono text-xs font-semibold text-green-400">{(m.yesPrice * 100).toFixed(0)}¢</div>
                  <div className="text-[9px] text-muted">YES</div>
                </div>
                <div className="rounded-md bg-red-500/15 px-2 py-1 text-center">
                  <div className="font-mono text-xs font-semibold text-red-400">{(m.noPrice * 100).toFixed(0)}¢</div>
                  <div className="text-[9px] text-muted">NO</div>
                </div>
              </div>
            </div>
            <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-red-500/20">
              <div className="h-full bg-green-500/60" style={{ width: `${m.yesPrice * 100}%` }} />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
