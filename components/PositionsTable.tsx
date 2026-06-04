"use client";
import { cn, fmtUsd } from "@/lib/utils";
import type { Position } from "@/lib/types";

export function PositionsTable({
  positions,
  onResolve,
}: {
  positions: Position[];
  onResolve: (id: string, outcome: "won" | "lost") => void;
}) {
  const open = positions.filter((p) => p.status === "open");
  return (
    <div className="glass rounded-2xl p-5">
      <h3 className="mb-3 text-sm font-semibold text-white">
        Open Positions <span className="text-muted">({open.length})</span>
      </h3>
      {open.length === 0 ? (
        <p className="py-8 text-center text-sm text-muted">No open positions.</p>
      ) : (
        <div className="space-y-2">
          {open.map((p) => (
            <div key={p.id} className="rounded-xl border border-border bg-surface/40 p-3">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="truncate text-sm text-gray-200">{p.question}</p>
                  <p className="mt-0.5 text-[11px] text-muted">
                    <span className={cn("font-semibold", p.side === "YES" ? "text-green-400" : "text-red-400")}>
                      {p.side}
                    </span>{" "}
                    · {p.shares} shares @ {(p.entryPrice * 100).toFixed(0)}¢ · {fmtUsd(p.size)}
                  </p>
                </div>
                <div className="flex gap-1">
                  <button
                    onClick={() => onResolve(p.id, "won")}
                    className="rounded-md bg-green-500/15 px-2 py-1 text-[11px] font-medium text-green-400 hover:bg-green-500/25"
                  >
                    Won
                  </button>
                  <button
                    onClick={() => onResolve(p.id, "lost")}
                    className="rounded-md bg-red-500/15 px-2 py-1 text-[11px] font-medium text-red-400 hover:bg-red-500/25"
                  >
                    Lost
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
