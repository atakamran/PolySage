"use client";
import { cn } from "@/lib/utils";
import type { Mode } from "@/lib/types";

const MODES: { id: Mode; label: string; hint: string; tone: string }[] = [
  { id: "paper", label: "Paper", hint: "Simulated · no money", tone: "text-green-400" },
  { id: "test", label: "Test", hint: "Dry-run / Bullpen preview", tone: "text-yellow-400" },
  { id: "live", label: "Live", hint: "Real funds (guarded)", tone: "text-red-400" },
];

export function ModeSwitch({ mode, onChange }: { mode: Mode; onChange: (m: Mode) => void }) {
  return (
    <div className="flex gap-1 rounded-xl border border-border bg-surface/60 p-1">
      {MODES.map((m) => (
        <button
          key={m.id}
          onClick={() => onChange(m.id)}
          title={m.hint}
          className={cn(
            "rounded-lg px-4 py-2 text-sm font-medium transition-all",
            mode === m.id ? "bg-accent text-white shadow-lg" : "text-muted hover:text-white"
          )}
        >
          {m.label}
        </button>
      ))}
    </div>
  );
}
