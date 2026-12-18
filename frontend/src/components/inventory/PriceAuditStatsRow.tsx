import { AlertTriangle, BarChart3, CheckCircle2, CircleDollarSign, TrendingDown, TrendingUp } from "lucide-react";

interface AuditStats {
  checked: number;
  flagged: number;
  underpriced: number;
  overpriced: number;
  correct: number;
  opportunity: number;
}

export function PriceAuditStatsRow({ stats }: { stats: AuditStats }) {
  const cards = [
    {
      label: "Checked",
      value: stats.checked.toLocaleString(),
      icon: BarChart3,
      cls: "text-content-primary",
      bg: "bg-overlay/5",
    },
    {
      label: "Needs Update",
      value: stats.flagged.toLocaleString(),
      icon: AlertTriangle,
      cls: "text-yellow-500",
      bg: "bg-yellow-500/8",
    },
    {
      label: "Underpriced",
      value: stats.underpriced.toLocaleString(),
      icon: TrendingDown,
      cls: "text-red-400",
      bg: "bg-red-500/8",
    },
    {
      label: "Overpriced",
      value: stats.overpriced.toLocaleString(),
      icon: TrendingUp,
      cls: "text-blue-400",
      bg: "bg-blue-500/8",
    },
    {
      label: "Correct",
      value: stats.correct.toLocaleString(),
      icon: CheckCircle2,
      cls: "text-emerald-500",
      bg: "bg-emerald-500/8",
    },
    {
      label: "$ Opportunity",
      value: `$${stats.opportunity.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`,
      icon: CircleDollarSign,
      cls: "text-amber-400",
      bg: "bg-amber-500/8",
    },
  ];

  return (
    <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
      {cards.map((s) => (
        <div key={s.label} className={`rounded-lg border border-border/60 ${s.bg} px-4 py-3`}>
          <div className="mb-1 flex items-center gap-1.5">
            <s.icon size={12} className={s.cls} />
            <span className="text-[10px] font-medium uppercase tracking-wider text-content-faint">{s.label}</span>
          </div>
          <p className={`font-mono text-lg font-bold tabular-nums ${s.cls}`}>{s.value}</p>
        </div>
      ))}
    </div>
  );
}
