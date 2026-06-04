"use client";
import { Area, AreaChart, ResponsiveContainer, Tooltip, YAxis, XAxis } from "recharts";
import { fmtUsd } from "@/lib/utils";

export function EquityChart({ data }: { data: { t: string; equity: number }[] }) {
  return (
    <div className="glass card-gradient group rounded-[2.5rem] p-8 shadow-2xl transition-all duration-500 hover:border-white/10">
      <div className="mb-8 flex items-center justify-between">
        <div>
          <h3 className="text-xl font-bold text-white">Performance Overview</h3>
          <p className="text-xs font-medium text-muted mt-1 uppercase tracking-widestAlpha tracking-widest">Portfolio Equity Scale</p>
        </div>
        <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-accent/10 text-accent">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M3 3v18h18" /><path d="m19 9-5 5-4-4-3 3" /></svg>
        </div>
      </div>

      <div className="h-64 w-full">
        <ResponsiveContainer width="100%" height="100%">
          <AreaChart data={data} margin={{ top: 10, right: 10, bottom: 0, left: 0 }}>
            <defs>
              <linearGradient id="eqGradient" x1="0" y1="0" x2="0" y2="1">
                <stop offset="5%" stopColor="#6366f1" stopOpacity={0.3} />
                <stop offset="95%" stopColor="#6366f1" stopOpacity={0} />
              </linearGradient>
            </defs>
            <XAxis dataKey="t" hide />
            <YAxis domain={["auto", "auto"]} hide />
            <Tooltip
              content={({ active, payload }) => {
                if (active && payload && payload.length) {
                  return (
                    <div className="glass rounded-2xl border-white/10 bg-black/80 px-4 py-3 shadow-2xl backdrop-blur-xl">
                      <p className="text-[10px] font-bold uppercase tracking-widest text-muted mb-1">Portfolio Value</p>
                      <p className="font-mono text-lg font-bold text-white">{fmtUsd(payload[0].value as number)}</p>
                    </div>
                  );
                }
                return null;
              }}
            />
            <Area
              type="monotone"
              dataKey="equity"
              stroke="#818cf8"
              strokeWidth={4}
              strokeLinecap="round"
              fillOpacity={1}
              fill="url(#eqGradient)"
              animationBegin={0}
              animationDuration={2000}
            />
          </AreaChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}
