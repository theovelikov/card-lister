import { relativeTime } from "@/lib/format";
import type { AdHealth } from "@/types";
import { Activity, ArrowDownRight, ArrowUpRight, Loader2, RefreshCw } from "lucide-react";
import { useState } from "react";

const HISTORY_CAP = 8;

function rateText(rate: number | null): string {
  return rate == null ? "—" : `${rate}%`;
}

/**
 * Promoted Listings campaign state + ad-sync health. Exists because both
 * failure modes were invisible in June 2026: the campaign rate was cut in
 * Seller Hub (nothing local recorded it) and the ad-metrics sync died silently
 * for three weeks. Campaign rows come from the daily campaign_watch snapshot;
 * rate history from detected change events.
 */
export function AdHealthCard({
  adHealth,
  syncingAds,
  onSyncAds,
}: {
  adHealth?: AdHealth;
  syncingAds: boolean;
  onSyncAds: () => void;
}) {
  const [showAll, setShowAll] = useState(false);
  if (!adHealth) return null;

  const { campaigns, rate_history: history } = adHealth;
  const latestChange = history[0];
  const staleDays = adHealth.stale_days ?? null;
  const adsBehind = staleDays != null && staleDays > 5;
  const syncFailing = adHealth.last_sync_status === "error";
  const shownHistory = showAll ? history : history.slice(0, HISTORY_CAP);

  let syncLine: string;
  if (adHealth.last_sync_at) {
    syncLine = `Last successful sync ${relativeTime(adHealth.last_sync_at)}`;
  } else if (syncFailing) {
    syncLine = "No successful sync recorded yet";
  } else {
    syncLine = "Never synced — run a sync to populate ad metrics";
  }

  return (
    <div className="rounded-xl border border-border bg-surface p-4">
      <div className="mb-3 flex items-start justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-2 text-sm font-semibold text-content-primary">
            <Activity size={15} className="text-accent" />
            Ad health
          </h3>
          <p className="mt-0.5 text-xs text-content-faint">
            Campaign state and ad-data freshness — rate changes made in Seller Hub show up here
          </p>
        </div>
        <button
          onClick={onSyncAds}
          disabled={syncingAds}
          className="inline-flex shrink-0 items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-60"
        >
          {syncingAds ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />}
          {syncingAds ? "Syncing…" : "Sync ad data"}
        </button>
      </div>

      {/* Campaigns */}
      <div className="space-y-1.5">
        {campaigns.length === 0 && (
          <p className="text-xs text-content-faint">No campaign snapshot yet — it lands with the next daily sync.</p>
        )}
        {campaigns.map((c) => {
          const wasCut =
            latestChange != null &&
            latestChange.campaign_id === c.campaign_id &&
            latestChange.from_rate != null &&
            latestChange.to_rate != null &&
            latestChange.to_rate < latestChange.from_rate;
          const rateHint = wasCut
            ? `lowered from ${rateText(latestChange.from_rate)} on ${latestChange.date}`
            : undefined;
          return (
            <div key={c.campaign_id} className="flex flex-wrap items-center gap-2 text-xs">
              <span className="font-medium text-content-primary">{c.name ?? c.campaign_id}</span>
              <span
                className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${
                  c.status === "RUNNING"
                    ? "bg-emerald-500/10 text-emerald-500"
                    : "bg-amber-500/10 text-amber-600 dark:text-amber-400"
                }`}
              >
                {c.status ?? "?"}
              </span>
              {c.funding_model && <span className="text-content-faint">{c.funding_model}</span>}
              <span
                className={`font-mono font-semibold tabular-nums ${wasCut ? "text-red-500" : "text-content-primary"}`}
                title={rateHint}
              >
                {rateText(c.ad_rate)}
              </span>
              {rateHint && <span className="text-[10px] text-red-400">{rateHint}</span>}
            </div>
          );
        })}
      </div>

      {/* Sync status */}
      <div
        className={`mt-3 text-xs ${syncFailing || adsBehind ? "text-amber-600 dark:text-amber-400" : "text-content-muted"}`}
      >
        <span>{syncLine}</span>
        {adHealth.ads_through && (
          <span>
            {" "}
            · data through <span className="font-medium">{adHealth.ads_through}</span>
            {adsBehind && ` (${staleDays} days behind)`}
          </span>
        )}
        {syncFailing && adHealth.last_error && (
          <p className="mt-1 text-red-500 dark:text-red-400">Ad sync failing: {adHealth.last_error}</p>
        )}
      </div>

      {/* Rate-change timeline */}
      {history.length > 0 && (
        <div className="mt-3 border-t border-border pt-3">
          <h4 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-content-faint">Rate changes</h4>
          <div className="space-y-1">
            {shownHistory.map((rc) => {
              const isCut = rc.from_rate != null && rc.to_rate != null && rc.to_rate < rc.from_rate;
              return (
                <div key={`${rc.date}:${rc.campaign_id}:${rc.to_rate}`} className="flex items-center gap-2 text-xs">
                  <span className="w-16 shrink-0 tabular-nums text-content-tertiary">{rc.date}</span>
                  {isCut ? (
                    <ArrowDownRight size={12} className="shrink-0 text-red-400" />
                  ) : (
                    <ArrowUpRight size={12} className="shrink-0 text-emerald-500" />
                  )}
                  <span className="font-mono tabular-nums text-content-primary">
                    {rateText(rc.from_rate)} → {rateText(rc.to_rate)}
                  </span>
                  <span className="truncate text-content-faint" title={rc.campaign_name ?? undefined}>
                    {rc.campaign_name}
                  </span>
                </div>
              );
            })}
          </div>
          {history.length > HISTORY_CAP && (
            <button
              onClick={() => setShowAll(!showAll)}
              className="mt-1.5 text-[11px] font-medium text-accent hover:underline"
            >
              {showAll ? "Show fewer" : `Show all ${history.length}`}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
