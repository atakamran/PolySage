"use client";
import { useState, useEffect } from "react";
import { cn, fmtCompact } from "@/lib/utils";
import type { Market, CryptoMarket } from "@/lib/types";
import { TrendingUp, Zap, Globe, Coins, ChevronRight } from "lucide-react";

export function TrendingMarkets({ markets: initialMarkets }: { markets: Market[] }) {
  const [tab, setTab] = useState<"all" | "crypto">("all");
  const [cryptoMarkets, setCryptoMarkets] = useState<CryptoMarket[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (tab === "crypto") {
      setLoading(true);
      fetch("/api/markets/crypto")
        .then(r => r.json())
        .then(data => {
          setCryptoMarkets(data.markets);
          setLoading(false);
        });
    }
  }, [tab]);

  const displayedMarkets = tab === "all" ? initialMarkets : cryptoMarkets;

  return (
    <div className="glass rounded-[2rem] p-6">
      <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <h3 className="text-lg font-bold text-white flex items-center gap-2">
          Trending Deals
          <TrendingUp size={18} className="text-accent" />
        </h3>

        <div className="flex rounded-xl bg-black/40 p-1 ring-1 ring-white/5">
          <button
            onClick={() => setTab("all")}
            className={cn(
              "flex items-center gap-2 rounded-lg px-3 py-1.5 text-xs font-semibold transition-all",
              tab === "all" ? "bg-white/10 text-white" : "text-muted hover:text-white"
            )}
          >
            <Globe size={14} />
            Global
          </button>
          <button
            onClick={() => setTab("crypto")}
            className={cn(
              "flex items-center gap-2 rounded-lg px-3 py-1.5 text-xs font-semibold transition-all",
              tab === "crypto" ? "bg-white/10 text-white" : "text-muted hover:text-white"
            )}
          >
            <Coins size={14} />
            Crypto
          </button>
        </div>
      </div>

      <div className="space-y-3 max-h-[500px] overflow-y-auto pr-2 custom-scrollbar">
        {loading ? (
          <div className="flex py-12 justify-center text-muted animate-pulse">Syncing orders...</div>
        ) : (
          displayedMarkets.map((m) => (
            <div
              key={m.id}
              className="group relative overflow-hidden rounded-2xl border border-white/5 bg-white/[0.02] p-4 transition-all hover:bg-white/[0.05]"
            >
              <div className="flex items-center justify-between gap-4">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="text-[10px] font-bold uppercase tracking-widest text-accent/80">{m.category}</span>
                    {tab === "crypto" && (m as CryptoMarket).tradingActivity === "high" && (
                      <span className="flex items-center gap-0.5 rounded-full bg-orange-500/10 px-1.5 py-0.5 text-[9px] font-bold text-orange-400">
                        <Zap size={8} /> HOT
                      </span>
                    )}
                  </div>
                  <p className="mt-1 truncate text-sm font-semibold text-white/90">{m.question}</p>
                  <p className="mt-1 text-[10px] font-medium text-muted/60">
                    ${fmtCompact(m.volume24h)} Vol · {tab === "crypto" ? `Recommend Hold: ${(m as CryptoMarket).recommendedHold}` : "Global Desk"}
                  </p>
                </div>

                <div className="flex shrink-0 items-center gap-2">
                  <div className="flex flex-col items-center">
                    <div className="text-[11px] font-mono font-bold text-green">{(m.yesPrice * 100).toFixed(0)}¢</div>
                    <div className="text-[9px] font-bold text-muted uppercase">Yes</div>
                  </div>
                  <div className="h-8 w-px bg-white/5" />
                  <div className="flex flex-col items-center">
                    <div className="text-[11px] font-mono font-bold text-red">{(m.noPrice * 100).toFixed(0)}¢</div>
                    <div className="text-[9px] font-bold text-muted uppercase">No</div>
                  </div>
                  <button className="ml-2 flex h-8 w-8 items-center justify-center rounded-full bg-white/5 text-muted transition-all group-hover:bg-accent group-hover:text-white">
                    <ChevronRight size={14} />
                  </button>
                </div>
              </div>

              <div className="mt-3 overflow-hidden rounded-full bg-white/[0.03] h-1.5">
                <div
                  className="h-full bg-gradient-to-right from-green/40 to-green shadow-[0_0_8px_rgba(16,185,129,0.3)] transition-all duration-700"
                  style={{ width: `${m.yesPrice * 100}%` }}
                />
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
