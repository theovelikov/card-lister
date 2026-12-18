import type { AdListingRoi, AdPerformance, MarkdownPromotion } from "@/types";
import { Loader2, Megaphone, RefreshCw, Trash2, Undo2 } from "lucide-react";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { chartColors, tooltipStyle } from "./charts/chartTheme";

interface AdPerformanceCardProps {
  ads?: AdPerformance;
  adListings?: AdListingRoi;
  markdowns: MarkdownPromotion[];
  syncingAds: boolean;
  reverting: boolean;
  onSyncAds: () => void;
  onRevertBoosts: () => void;
  onDeleteMarkdown: (promotionId: string) => void;
}

/** Per-listing ad ROI table — the worst payback first (where to cut spend). */
function AdListingTable({ data }: { data: AdListingRoi }) {
  const rows = data.listings ?? [];
  if (!rows.length) return null;
  return (
    <div className="border-t border-border">
      <p className="px-4 pt-3 text-xs font-medium uppercase tracking-wider text-content-faint">
        Per-listing ROI{data.as_of ? ` · latest snapshot ${data.as_of}` : ""}
      </p>
      <div className="max-h-72 overflow-x-auto overflow-y-auto">
        <table className="w-full text-xs">
          <thead className="sticky top-0 bg-surface text-content-faint">
            <tr className="text-right [&>th]:px-2 [&>th]:py-1.5 [&>th]:font-medium">
              <th className="text-left">Listing</th>
              <th>Spend</th>
              <th>Ad sales</th>
              <th>ROAS</th>
              <th>Fee % of sale</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border/40">
            {rows.map((r) => {
              // Money in, nothing back (or under 1× ROAS) = a losing ad.
              const losing = r.spend > 0 && (r.ad_revenue === 0 || (r.roas != null && r.roas < 1));
              return (
                <tr key={r.item_id} className="text-right [&>td]:px-2 [&>td]:py-1.5">
                  <td className="max-w-0 truncate text-left text-content-secondary" title={r.title ?? r.item_id}>
                    {r.card_name || r.title || r.item_id}
                  </td>
                  <td className="font-mono tabular-nums text-content-muted">${r.spend.toFixed(2)}</td>
                  <td className="font-mono tabular-nums text-content-muted">${r.ad_revenue.toFixed(2)}</td>
                  <td className={`font-mono tabular-nums ${losing ? "text-red-400" : "text-emerald-500"}`}>
                    {r.roas != null ? `${r.roas}x` : "—"}
                  </td>
                  <td className="font-mono tabular-nums text-content-faint">
                    {r.ad_fee_pct_of_sale != null ? `${r.ad_fee_pct_of_sale}%` : "—"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="px-4 py-2 text-[10px] text-content-faint">
        Red ROAS means ads cost more than they returned on that listing — candidates to lower the ad rate or pause.
        Snapshots reflect your last sync's window.
      </p>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="font-mono text-base font-semibold tabular-nums text-content-primary">{value}</p>
      <p className="text-[10px] uppercase tracking-wider text-content-faint">{label}</p>
    </div>
  );
}

export function AdPerformanceCard({
  ads,
  adListings,
  markdowns,
  syncingAds,
  reverting,
  onSyncAds,
  onRevertBoosts,
  onDeleteMarkdown,
}: AdPerformanceCardProps) {
  const c = chartColors();
  return (
    <div className="rounded-xl border border-border bg-surface">
      <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
        <div className="flex items-center gap-2">
          <Megaphone size={14} className="text-accent" />
          <h3 className="text-sm font-semibold text-content-primary">Promoted Listings</h3>
          {ads?.has_data && ads.latest_date && (
            <span className="text-xs text-content-faint">through {ads.latest_date}</span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={onRevertBoosts}
            disabled={reverting}
            title="Restore pre-boost ad rates"
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-60"
          >
            {reverting ? <Loader2 size={12} className="animate-spin" /> : <Undo2 size={12} />}
            Revert boosts
          </button>
          <button
            onClick={onSyncAds}
            disabled={syncingAds}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-60"
          >
            {syncingAds ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}
            {syncingAds ? "Syncing..." : "Sync ad data"}
          </button>
        </div>
      </div>

      {!ads?.has_data ? (
        <p className="px-4 py-8 text-center text-xs text-content-faint">
          No ad data synced yet. If you run Promoted Listings, sync to see spend, ad-attributed sales, and ROAS (the
          report lags eBay by ~1-2 days).
        </p>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-4 px-4 py-3 sm:grid-cols-4">
            <Stat label={`Ad spend (${ads.days}d)`} value={`$${(ads.spend ?? 0).toFixed(2)}`} />
            <Stat label="Ad-attributed sales" value={`$${(ads.ad_revenue ?? 0).toFixed(2)}`} />
            <Stat label="ROAS" value={ads.roas != null ? `${ads.roas}x` : "—"} />
            <Stat
              label="Share of revenue"
              value={ads.ad_share_of_revenue != null ? `${Math.round(ads.ad_share_of_revenue * 100)}%` : "—"}
            />
          </div>
          {(ads.daily?.length ?? 0) > 1 && (
            <div className="h-32 px-2 pb-3">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={ads.daily} margin={{ top: 4, right: 8, bottom: 0, left: -16 }}>
                  <CartesianGrid stroke={c.grid} strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="date" tick={{ fontSize: 9, fill: c.axis }} tickLine={false} axisLine={false} />
                  <YAxis tick={{ fontSize: 9, fill: c.axis }} tickLine={false} axisLine={false} />
                  <Tooltip {...tooltipStyle()} />
                  <Area dataKey="sale_amount" name="Ad sales" stroke={c.accent} fill={c.accent} fillOpacity={0.15} />
                  <Area dataKey="spend" name="Spend" stroke="rgb(239 68 68)" fill="rgb(239 68 68)" fillOpacity={0.1} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </>
      )}

      {adListings?.has_data && <AdListingTable data={adListings} />}

      {markdowns.length > 0 && (
        <div className="border-t border-border">
          <p className="px-4 pt-3 text-xs font-medium uppercase tracking-wider text-content-faint">Markdown sales</p>
          <div className="divide-y divide-border/40">
            {markdowns.map((m) => (
              <div key={m.promotion_id} className="flex items-center justify-between gap-3 px-4 py-2.5">
                <div className="min-w-0">
                  <p className="truncate text-sm text-content-primary">{m.name}</p>
                  <p className="text-[10px] text-content-faint">
                    {m.status} · {m.start_date?.slice(0, 10)} → {m.end_date?.slice(0, 10)}
                  </p>
                </div>
                <button
                  onClick={() => onDeleteMarkdown(m.promotion_id)}
                  title="Cancel this sale"
                  className="rounded p-1.5 text-content-faint transition-colors hover:bg-red-500/10 hover:text-red-400"
                >
                  <Trash2 size={13} />
                </button>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
