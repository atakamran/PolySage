"use client";
import { Area, AreaChart, ResponsiveContainer, Tooltip, YAxis } from "recharts";
import { fmtUsd } from "@/lib/utils";

export function EquityChart({ data }: { data: { t: string; equity: number }[] }) {
  return (
    <div className="glass rounded-2xl p-5">
      <h3 className="mb-3 text-sm font-semibold text-white">Equity Curve</h3>
      <div className="h-56">
        <ResponsiveContainer width="100%" height="100%">
          <AreaChart data={data} margin={{ top: 5, right: 5, bottom: 0, left: 0 }}>
            <defs>
              <linearGradient id="eq" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#6366f1" stopOpacity={0.5} />
                <stop offset="100%" stopColor="#6366f1" stopOpacity={0} />
              </linearGradient>
            </defs>
            <YAxis domain={["dataMin - 50", "dataMax + 50"]} hide />
            <Tooltip
              contentStyle={{ background: "#111318", border: "1px solid #1e2029", borderRadius: 12, fontSize: 12 }}
              labelStyle={{ color: "#6b7280" }}
              formatter={(v: number) => [fmtUsd(v), "Equity"]}
            />
            <Area type="monotone" dataKey="equity" stroke="#818cf8" strokeWidth={2} fill="url(#eq)" />
          </AreaChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}
