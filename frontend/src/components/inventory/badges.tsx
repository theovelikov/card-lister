// ---------------------------------------------------------------------------
// Shared badge components for inventory views
// ---------------------------------------------------------------------------

interface AgeBadgeProps {
  days: number;
  /** Color thresholds [red, orange, yellow] in descending order of days.
   *  Default: [90, 60, 30] (matches ListingHealthView).
   *  ListingRefresherView uses [120, 90, 60]. */
  thresholds?: [number, number, number];
}

export function AgeBadge({ days, thresholds = [90, 60, 30] }: AgeBadgeProps) {
  const [red, orange, yellow] = thresholds;
  const cls =
    days > red
      ? "bg-red-500/10 text-red-500"
      : days > orange
        ? "bg-orange-500/10 text-orange-500"
        : days > yellow
          ? "bg-yellow-500/10 text-yellow-500"
          : "bg-green-500/10 text-green-500";
  return (
    <span className={`inline-block rounded-full px-2 py-0.5 text-xs font-medium tabular-nums ${cls}`}>{days}d</span>
  );
}

export function ScoreBadge({ score }: { score: number }) {
  const cls =
    score >= 80
      ? "bg-green-500/10 text-green-500"
      : score >= 60
        ? "bg-yellow-500/10 text-yellow-500"
        : score >= 40
          ? "bg-orange-500/10 text-orange-500"
          : "bg-red-500/10 text-red-500";
  return <span className={`inline-block rounded-full px-2 py-0.5 text-xs font-bold tabular-nums ${cls}`}>{score}</span>;
}

const CONDITION_STYLES: Record<string, string> = {
  NM: "bg-green-500/10 text-green-400",
  LP: "bg-blue-500/10 text-blue-400",
  MP: "bg-yellow-500/15 text-yellow-500",
  HP: "bg-orange-500/15 text-orange-400",
  DMG: "bg-red-500/15 text-red-400",
  Graded: "bg-purple-500/15 text-purple-400",
};

export function ConditionBadge({ condition, className = "" }: { condition?: string | null; className?: string }) {
  if (!condition) return null;
  const style = CONDITION_STYLES[condition] ?? "bg-elevated text-content-muted";
  return (
    <span className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-medium ${style} ${className}`}>
      {condition}
    </span>
  );
}

const DIAGNOSIS_STYLES: Record<string, { label: string; cls: string }> = {
  VISIBILITY_PROBLEM: { label: "Low visibility", cls: "bg-blue-500/10 text-blue-400" },
  CLICK_PROBLEM: { label: "Low CTR", cls: "bg-yellow-500/15 text-yellow-500" },
  CONVERSION_PROBLEM: { label: "Low conversion", cls: "bg-red-500/15 text-red-400" },
  WATCHER_NO_BUY: { label: "Watchers, no buy", cls: "bg-purple-500/15 text-purple-400" },
  STALE: { label: "Dead stock", cls: "bg-orange-500/15 text-orange-400" },
  HEALTHY: { label: "Healthy", cls: "bg-green-500/10 text-green-400" },
  NO_DATA: { label: "No data", cls: "bg-elevated text-content-muted" },
};

export function DiagnosisBadge({ diagnosis, className = "" }: { diagnosis?: string | null; className?: string }) {
  if (!diagnosis) return null;
  const style = DIAGNOSIS_STYLES[diagnosis] ?? { label: diagnosis, cls: "bg-elevated text-content-muted" };
  return (
    <span className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-medium ${style.cls} ${className}`}>
      {style.label}
    </span>
  );
}
