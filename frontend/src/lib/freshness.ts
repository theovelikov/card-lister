// Shared freshness check for "auto-rescan on tab entry". Tabs show their cached
// scan result instantly, then auto-rescan in the background only when that cache
// is missing or older than the window below — so quick tab flips reuse the cache
// while returning later re-scans. Full eBay syncs are never auto-triggered.

export const AUTO_RESCAN_STALE_MS = 5 * 60 * 1000;

// The price audit is a much heavier scan (matches every listing to a card,
// re-enriches stale TCG prices, fetches eBay graded comps — 10+ min cold), and
// the daily auto-updater already refreshes prices once a day. So its cached
// result only counts as stale after a full day, not the 5-min window above.
export const PRICE_AUDIT_STALE_MS = 24 * 60 * 60 * 1000;

// eBay's traffic report lags this many days (matches backend _REPORT_LAG_DAYS), so
// the freshest attainable metrics date is today - this. The Performance tab only
// auto-pulls a fresh eBay sync when the captured data is older than that floor.
export const EBAY_METRICS_LAG_DAYS = 2;

// scanned_at / computed_at on the cached payloads are unix SECONDS.
export function isAuditFresh(
  scannedAtSec: number | null | undefined,
  windowMs: number = AUTO_RESCAN_STALE_MS
): boolean {
  if (scannedAtSec == null) return false;
  return Date.now() - scannedAtSec * 1000 < windowMs;
}
