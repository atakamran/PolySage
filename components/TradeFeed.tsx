"use client";
import { formatDistanceToNow } from "date-fns";
import { cn, fmtUsd } from "@/lib/utils";
import type { Trade } from "@/lib/types";

export function TradeFeed({ trades }: { trades: Trade[] }) {
  return (
    <div className="glass rounded-2xl p-5">
      <h3 className="mb-3 text-sm font-semibold text-white">Live Trade Feed</h3>
      {trades.length === 0 && (
        <p className="py-8 text-center text-sm text-muted">No trades yet — run a scan to generate signals.</p>
      )}
      <div className="space-y-1 max-h-[420px] overflow-y-auto">
        {trades.map((t) => (
          <div key={t.id} className="flex items-center gap-3 rounded-lg px-2 py-2 hover:bg-white/5">
            <span
              className={cn(
                "rounded-md px-2 py-0.5 text-[10px] font-bold uppercase",
                t.action === "close"
                  ? (t.pnl ?? 0) >= 0
                    ? "bg-green-500/15 text-green-400"
                    : "bg-red-500/15 text-red-400"
                  : t.side === "YES"
                  ? "bg-green-500/15 text-green-400"
                  : "bg-red-500/15 text-red-400"
              )}
            >
              {t.action === "close" ? "CLOSE" : t.side}
            </span>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm text-gray-200">{t.question}</p>
              <p className="text-[11px] text-muted">
                {formatDistanceToNow(new Date(t.timestamp), { addSuffix: true })} · {(t.price * 100).toFixed(0)}¢ ·{" "}
                <span className="uppercase">{t.mode}</span>
              </p>
            </div>
            <div className="text-right">
              {t.action === "close" ? (
                <span className={cn("font-mono text-sm", (t.pnl ?? 0) >= 0 ? "text-green-400" : "text-red-400")}>
                  {(t.pnl ?? 0) >= 0 ? "+" : ""}
                  {fmtUsd(t.pnl ?? 0)}
                </span>
              ) : (
                <span className="font-mono text-sm text-gray-300">{fmtUsd(t.size)}</span>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
