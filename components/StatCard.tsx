import { cn } from "@/lib/utils";

export function StatCard({
  label,
  value,
  sub,
  tone = "default",
  icon,
  trend,
}: {
  label: string;
  value: string;
  sub?: string;
  tone?: "default" | "up" | "down";
  icon?: React.ReactNode;
  trend?: string;
}) {
  return (
    <div className="glass card-gradient group rounded-[2rem] p-6 transition-all duration-300 hover:border-white/20 animate-in">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-white/5 text-muted transition-colors group-hover:bg-accent/10 group-hover:text-accent">
            {icon}
          </div>
          <span className="text-xs font-semibold uppercase tracking-widest text-muted">{label}</span>
        </div>
        {trend && (
          <span className={cn(
            "text-[10px] font-bold rounded-full px-2 py-0.5",
            tone === "up" ? "bg-green/10 text-green" : tone === "down" ? "bg-red/10 text-red" : "bg-white/5 text-muted"
          )}>
            {trend}
          </span>
        )}
      </div>
      <div className="mt-4">
        <div
          className={cn(
            "font-mono text-3xl font-bold tracking-tight",
            tone === "up" && "text-green",
            tone === "down" && "text-red",
            tone === "default" && "text-white"
          )}
        >
          {value}
        </div>
        {sub && <div className="mt-1 text-xs font-medium text-muted/80">{sub}</div>}
      </div>
    </div>
  );
}
