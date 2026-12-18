import { EBAY_METRICS_LAG_DAYS } from "@/lib/freshness";
import type { PerformanceDashboard } from "@/types";
import { Loader2, RefreshCw } from "lucide-react";

/**
 * Data freshness — eBay traffic metrics go stale silently when the sync isn't
 * run; surface the through-date so a dead feed can't hide the trend. eBay's
 * report itself lags ~2 days, so through-dates inside that floor are
 * "current", not behind. Amber once traffic is a few days past the floor, or
 * when the ad feed is rotting — the ad sync is best-effort and failed
 * silently for three weeks in June 2026, so its recorded status gets its own
 * segment and sync button here.
 */
export function DataFreshnessBanner({
  d,
  syncing,
  refreshing,
  onSync,
  syncingAds,
  onSyncAds,
}: {
  d: PerformanceDashboard;
  syncing: boolean;
  refreshing: boolean;
  onSync: () => void;
  syncingAds: boolean;
  onSyncAds: () => void;
}) {
  if (!d.metrics_through) return null;

  const stale = d.metrics_stale_days ?? null;
  const trafficCurrent = stale == null || stale <= EBAY_METRICS_LAG_DAYS;
  const trafficBehind = stale != null && stale > 3;

  const adHealth = d.ad_health;
  const adsStale = adHealth?.stale_days ?? d.ads_stale_days ?? null;
  const adsThrough = adHealth?.ads_through ?? d.ads_through;
  const adSyncFailing = adHealth?.last_sync_status === "error";
  const adsBehind = (adsStale != null && adsStale > 5) || adSyncFailing;
  const adsCritical = adSyncFailing && adsStale != null && adsStale > 14;

  const isStale = trafficBehind || adsBehind;
  let tone = "border-border bg-surface text-content-muted";
  if (adsCritical) {
    tone = "border-red-500/30 bg-red-500/5 text-red-600 dark:text-red-400";
  } else if (isStale) {
    tone = "border-amber-500/30 bg-amber-500/5 text-amber-600 dark:text-amber-400";
  }

  return (
    <div className={`mt-3 flex flex-wrap items-center gap-3 rounded-lg border px-4 py-2.5 text-sm ${tone}`}>
      <span className="min-w-0 flex-1">
        Traffic data through <span className="font-medium">{d.metrics_through}</span>
        {trafficCurrent ? (
          <> &middot; current (eBay reports lag ~{EBAY_METRICS_LAG_DAYS} days)</>
        ) : (
          <>
            {" "}
            &middot; {stale} day{stale === 1 ? "" : "s"} behind
            {trafficBehind && " — refresh to update the trend"}
          </>
        )}
        {adSyncFailing ? (
          <>
            {" "}
            &middot; ad data stale since {adsThrough ?? "?"} — ad sync failing
            {adHealth?.last_error && `: ${adHealth.last_error}`}
          </>
        ) : (
          adsThrough &&
          adsThrough !== d.metrics_through && (
            <>
              {" "}
              &middot; promoted through {adsThrough}
              {adsBehind && ` (${adsStale} days behind — ad sync may be failing)`}
            </>
          )
        )}
      </span>
      {adsBehind && (
        <button
          onClick={onSyncAds}
          disabled={syncingAds || syncing}
          className="inline-flex shrink-0 items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-60"
        >
          {syncingAds ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
          {syncingAds ? "Syncing ads..." : "Sync ads"}
        </button>
      )}
      <button
        onClick={onSync}
        disabled={syncing || refreshing}
        className="inline-flex shrink-0 items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-60"
      >
        {syncing ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
        {syncing ? "Syncing..." : "Refresh"}
      </button>
    </div>
  );
}
