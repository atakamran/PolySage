"use client";
import { cn } from "@/lib/utils";
import type { Mode } from "@/lib/types";

const MODES: { id: Mode; label: string; hint: string }[] = [
  { id: "paper", label: "Paper Trading", hint: "Simulated market execution" },
  { id: "live", label: "Live Trading", hint: "Connect to Polymarket API" },
];

export function ModeSwitch({ mode, onChange }: { mode: Mode; onChange: (m: Mode) => void }) {
  return (
    <div className="flex rounded-2xl bg-black/40 p-1.5 ring-1 ring-white/5">
      {MODES.map((m) => (
        <button
          key={m.id}
          onClick={() => onChange(m.id)}
          title={m.hint}
          className={cn(
            "relative flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold transition-all duration-300",
            mode === m.id
              ? "bg-accent text-[#1a1407] shadow-[0_0_15px_rgba(233,196,106,0.4)]"
              : "text-muted hover:text-white hover:bg-white/5"
          )}
        >
          {m.id === "live" && mode === "live" && (
            <span className="flex h-2 w-2 rounded-full bg-white pulse-green" />
          )}
          {m.label}
        </button>
      ))}
    </div>
  );
}
