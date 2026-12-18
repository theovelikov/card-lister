import type { EventSeverity, PerformanceEvent, SlumpAlert } from "@/types";
import { AlertTriangle, Loader2, TrendingDown } from "lucide-react";

const SEVERITY_STYLE: Record<EventSeverity, string> = {
  critical: "border-red-500/30 bg-red-500/5 text-red-600 dark:text-red-400",
  warning: "border-amber-500/30 bg-amber-500/5 text-amber-600 dark:text-amber-400",
  info: "border-border bg-surface text-content-muted",
};

const METHODOLOGY_LABEL: Record<SlumpAlert["methodology"], string> = {
  same_weekday: "same weekday vs last week",
  wow: "week over week",
  baseline: "vs pre-slump baseline",
};

const SEVERITY_ORDER: Record<EventSeverity, number> = { critical: 0, warning: 1, info: 2 };

function headline(alert: SlumpAlert): string {
  const metric = alert.metric.charAt(0).toUpperCase() + alert.metric.slice(1);
  const since = alert.started ? ` since ${alert.started}` : "";
  return `${metric} down ${Math.abs(alert.change_pct)}%${since}`;
}

/**
 * Prominent banner when the slump detector fires: what dropped, since when,
 * the likely cause (resolved from the events feed), and what to do about it.
 * The top-severity alert is expanded; the rest collapse to one-liners.
 */
export function SlumpAlertBanner({
  alerts,
  events = [],
  syncingAds,
  onSyncAds,
}: {
  alerts?: SlumpAlert[];
  events?: PerformanceEvent[];
  syncingAds?: boolean;
  onSyncAds?: () => void;
}) {
  if (!alerts?.length) return null;

  const sorted = [...alerts].sort(
    (a, b) => SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity] || a.change_pct - b.change_pct
  );
  const [primary, ...rest] = sorted;
  const eventsById = new Map(events.map((e) => [e.id, e]));

  const causes = primary.likely_causes.map((c) => ({
    ...c,
    label: eventsById.get(c.event_id)?.label ?? c.label,
    date: eventsById.get(c.event_id)?.date,
  }));
  const likely = causes.filter((c) => c.confidence === "likely");
  const shown = likely.length ? likely : causes.slice(0, 3);
  const hasAdGapCause = primary.likely_causes.some((c) => eventsById.get(c.event_id)?.type === "ad_sync_gap");

  return (
    <div className={`rounded-xl border px-4 py-3 ${SEVERITY_STYLE[primary.severity]}`}>
      <div className="flex flex-wrap items-start gap-3">
        <TrendingDown size={18} className="mt-0.5 shrink-0" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-semibold">{headline(primary)}</span>
            <span className="border-current/20 rounded-full border px-1.5 py-0.5 text-[10px] opacity-80">
              {METHODOLOGY_LABEL[primary.methodology]}
            </span>
          </div>
          <p className="mt-1 text-xs opacity-90">{primary.summary}</p>
          {shown.length > 0 && (
            <p className="mt-1 text-xs">
              <span className="font-medium">{likely.length ? "Likely cause:" : "Around the same time:"}</span>{" "}
              {shown.map((c, i) => (
                <span key={c.event_id}>
                  {i > 0 && " · "}
                  {c.date && <span className="opacity-70">{c.date.slice(5)} — </span>}
                  {c.label}
                </span>
              ))}
            </p>
          )}
          {primary.suggested_action && <p className="mt-1 text-xs font-medium">{primary.suggested_action}</p>}
          {rest.length > 0 && (
            <div className="border-current/10 mt-2 space-y-0.5 border-t pt-2">
              {rest.map((a) => (
                <p key={a.id} className="flex items-center gap-1.5 text-xs opacity-80">
                  <AlertTriangle size={11} className="shrink-0" />
                  {headline(a)}
                  <span className="opacity-70">({METHODOLOGY_LABEL[a.methodology]})</span>
                </p>
              ))}
            </div>
          )}
        </div>
        {hasAdGapCause && onSyncAds && (
          <button
            onClick={onSyncAds}
            disabled={syncingAds}
            className="border-current/30 inline-flex shrink-0 items-center gap-2 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors hover:bg-overlay/5 disabled:opacity-60"
          >
            {syncingAds && <Loader2 size={13} className="animate-spin" />}
            {syncingAds ? "Syncing…" : "Sync ad data"}
          </button>
        )}
      </div>
    </div>
  );
}
