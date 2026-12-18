import type { DiagnosisCode, PerformanceDashboard } from "@/types";
import { ChevronRight } from "lucide-react";

type Tone = "red" | "amber" | "blue";

interface FocusItem {
  key: string;
  tone: Tone;
  value: string;
  label: string;
  sub: string;
  onClick: () => void;
}

const VALUE_TONE: Record<Tone, string> = {
  red: "text-red-500",
  amber: "text-amber-500",
  blue: "text-blue-500",
};

const WOW_LABEL: Record<string, string> = {
  impressions: "Impressions",
  views: "Views",
  ctr: "CTR",
};

/**
 * "Where to focus" lead-in for the Overview tab. Pure derivation from the
 * dashboard payload — surfaces the few biggest issues (week-over-week traffic
 * drops, dead-stock capital, overpriced listings, money-losing ads, listings
 * needing attention) and links each to the tab/filter that acts on it. Renders
 * nothing when there's nothing worth flagging.
 */
export function FocusAreasPanel({
  d,
  onNavigate,
}: {
  d: PerformanceDashboard;
  onNavigate: (tab: "insights" | "attention", filter?: DiagnosisCode) => void;
}) {
  const items: FocusItem[] = [];

  // 1. Biggest week-over-week traffic drop (impressions / views / CTR).
  const wow = d.wow?.delta_pct ?? {};
  const worstDrop = (["impressions", "views", "ctr"] as const)
    .map((k) => ({ k, v: wow[k] }))
    .filter((x) => x.v != null && x.v < -10)
    .sort((a, b) => (a.v as number) - (b.v as number))[0];
  if (worstDrop) {
    items.push({
      key: "wow",
      tone: "amber",
      value: `${Math.round(worstDrop.v as number)}%`,
      label: `${WOW_LABEL[worstDrop.k]} week-over-week`,
      sub: "vs. the previous 7 days",
      onClick: () => onNavigate("insights"),
    });
  }

  // 2. Dead-stock capital (90+ days, no views/watchers).
  const deadCount = d.aging?.dead_stock_count ?? 0;
  if (deadCount > 0) {
    items.push({
      key: "dead",
      tone: "red",
      value: `$${Math.round(d.aging?.dead_stock_value ?? 0).toLocaleString()}`,
      label: `${deadCount} dead-stock listing${deadCount === 1 ? "" : "s"}`,
      sub: "90+ days, no views or watchers",
      onClick: () => onNavigate("insights"),
    });
  }

  // 3. Overpriced vs. market.
  const overCount = d.pricing_rollup?.overpriced_count ?? 0;
  if (overCount > 0) {
    items.push({
      key: "over",
      tone: "amber",
      value: `$${Math.round(d.pricing_rollup?.total_over_market ?? 0).toLocaleString()}`,
      label: `${overCount} overpriced`,
      sub: "above market target",
      onClick: () => onNavigate("insights"),
    });
  }

  // 4. Ads losing money (ROAS < 1 with real spend).
  const losing = (d.ad_listings?.listings ?? []).filter((l) => l.roas != null && l.roas < 1 && l.spend > 0);
  if (losing.length > 0) {
    const wasted = losing.reduce((s, l) => s + (l.spend - l.ad_revenue), 0);
    items.push({
      key: "ads",
      tone: "red",
      value: `${losing.length}`,
      label: `ad${losing.length === 1 ? "" : "s"} losing money`,
      sub: `~$${Math.round(Math.max(0, wasted)).toLocaleString()} spend over sales`,
      onClick: () => onNavigate("insights"),
    });
  }

  // 5. Listings needing attention (the diagnosis engine's flagged set).
  const diagCount = d.diagnoses?.length ?? 0;
  if (diagCount > 0) {
    const atStake = (d.diagnoses ?? []).reduce((s, r) => s + (r.price ?? 0), 0);
    items.push({
      key: "diag",
      tone: "blue",
      value: `${diagCount}`,
      label: `listing${diagCount === 1 ? "" : "s"} need attention`,
      sub: `$${Math.round(atStake).toLocaleString()} tied up`,
      onClick: () => onNavigate("attention"),
    });
  }

  if (!items.length) return null;

  return (
    <div className="rounded-xl border border-border bg-surface p-4">
      <h3 className="mb-3 text-sm font-semibold text-content-primary">Focus areas</h3>
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {items.map((it) => (
          <button
            key={it.key}
            onClick={it.onClick}
            className="group flex items-center justify-between gap-3 rounded-lg border border-border bg-elevated/30 px-3 py-2.5 text-left transition-colors hover:bg-elevated"
          >
            <div className="min-w-0">
              <div className="flex items-baseline gap-2">
                <span className={`font-mono text-base font-semibold tabular-nums ${VALUE_TONE[it.tone]}`}>
                  {it.value}
                </span>
                <span className="truncate text-xs text-content-secondary">{it.label}</span>
              </div>
              <p className="mt-0.5 truncate text-[10px] text-content-faint">{it.sub}</p>
            </div>
            <ChevronRight
              size={15}
              className="shrink-0 text-content-faint transition-colors group-hover:text-content-secondary"
            />
          </button>
        ))}
      </div>
    </div>
  );
}
