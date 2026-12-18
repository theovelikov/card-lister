import type { CsvExportPlatform, EbayExportSettings } from "@/types";
import { AlertTriangle, Check, Crown, Download, Link2, Loader2, Upload, X } from "lucide-react";

export function ExportBar({
  listingsCount,
  game,
  selectedCount,
  totalMarketValue,
  totalListedValue,
  isExporting,
  exportingPlatform,
  isPublishing,
  ebayConnected,
  exportError,
  exportNotice,
  publishSummary,
  imageUploadErrors,
  settings,
  useCatalogImages,
  cardkingdomQueued = null,
  cardkingdomQueuedCount = 0,
  onDownloadCsv,
  onPublish,
  onUseCatalogImagesChange,
  onDismissError,
  onDismissNotice,
  onDismissSummary,
  onDismissImageErrors,
  onDismissCardkingdomQueued,
  onOpenCardkingdomQueue,
  onNavigateSettings,
  bannersOnly = false,
}: {
  listingsCount: number;
  game: string;
  selectedCount: number;
  totalMarketValue: number;
  totalListedValue: number;
  isExporting: boolean;
  exportingPlatform: CsvExportPlatform | null;
  isPublishing: boolean;
  ebayConnected: boolean | null;
  exportError: string | null;
  exportNotice?: string | null;
  publishSummary: {
    total: number;
    published: number;
    errors: number;
    skipped?: number;
    skippedDuplicates?: number;
    deferred?: number;
  } | null;
  imageUploadErrors: { cardName: string; cardNumber: string; setName: string; error: string }[];
  settings: EbayExportSettings;
  /** Publish the matched card's catalog art instead of this session's scans. */
  useCatalogImages: boolean;
  /** Result of the last "add to buylist queue", so the session says where its cards went. */
  cardkingdomQueued?: { cards: number; added: number; updated: number; total: number } | null;
  /** How many of this session's cards are waiting on the queue (held out of every export). */
  cardkingdomQueuedCount?: number;
  onDownloadCsv: (platform: CsvExportPlatform) => void;
  onPublish: () => void;
  onUseCatalogImagesChange: (value: boolean) => void;
  onDismissError: () => void;
  onDismissNotice?: () => void;
  onDismissSummary: () => void;
  onDismissImageErrors: () => void;
  onDismissCardkingdomQueued?: () => void;
  onOpenCardkingdomQueue?: () => void;
  onNavigateSettings: () => void;
  /**
   * Drop the stats and export controls, keep the error/summary banners. The
   * phone header carries those controls instead, but a failed publish still
   * has to be able to say so.
   */
  bannersOnly?: boolean;
}) {
  const scope = selectedCount > 0 ? `${selectedCount} selected` : `${listingsCount} cards`;

  const missingPolicies: string[] = [];
  if (!settings.fulfillment_policy_id) missingPolicies.push("Shipping");
  if (!settings.payment_policy_id) missingPolicies.push("Payment");
  if (!settings.return_policy_id) missingPolicies.push("Return");
  if (!settings.merchant_location_key) missingPolicies.push("Location");
  const policiesConfigured = missingPolicies.length === 0;

  const hasBanner =
    !!exportError || !!exportNotice || imageUploadErrors.length > 0 || !!publishSummary || !!cardkingdomQueued;
  if (bannersOnly && !hasBanner) return null;

  return (
    <div
      className={`overflow-hidden rounded-xl border border-overlay/[0.07] bg-overlay/[0.03] shadow-panel backdrop-blur-md ${
        bannersOnly ? "mb-2" : "mb-5"
      }`}
    >
      {!bannersOnly && <div className="h-0.5 bg-gradient-to-r from-accent to-accent-secondary" />}
      <div
        className={`flex flex-col gap-2 px-3 py-2.5 md:flex-row md:items-center md:gap-4 md:px-4 ${
          bannersOnly ? "hidden" : ""
        }`}
      >
        {/* Value trackers */}
        <div className="grid min-w-0 flex-1 grid-cols-3 gap-2 md:flex md:items-center md:gap-5">
          <div>
            <p className="text-[10px] font-medium text-content-muted">Listings</p>
            <p className="font-mono text-sm font-bold tabular-nums text-accent md:text-lg">{listingsCount}</p>
          </div>
          <div className="hidden h-8 w-px bg-border md:block" />
          <div>
            <p className="text-[10px] font-medium text-content-muted">Market</p>
            <p className="font-mono text-sm font-bold tabular-nums text-green-600 dark:text-green-400 md:text-lg">
              ${totalMarketValue.toFixed(2)}
            </p>
          </div>
          <div className="hidden h-8 w-px bg-border md:block" />
          <div>
            <p className="text-[10px] font-medium text-content-muted">Listed</p>
            <p className="font-mono text-sm font-bold tabular-nums text-accent md:text-lg">
              ${totalListedValue.toFixed(2)}
            </p>
          </div>
          {selectedCount > 0 && (
            <>
              <div className="hidden h-8 w-px bg-border md:block" />
              <div>
                <p className="text-[10px] font-medium text-content-muted">Selected</p>
                <p className="text-sm font-bold text-accent md:text-lg">{selectedCount}</p>
              </div>
            </>
          )}
          {/* Queued cards are held out of Listings, Market and Listed above —
              they're going to Card Kingdom, so this says where they went. */}
          {cardkingdomQueuedCount > 0 && (
            <>
              <div className="hidden h-8 w-px bg-border md:block" />
              <button
                onClick={onOpenCardkingdomQueue}
                className="text-left"
                title="Queued for the Card Kingdom buylist — held out of eBay and TCGplayer"
              >
                <p className="text-[10px] font-medium text-content-muted">Buylist queue</p>
                <p className="flex items-center gap-1 font-mono text-sm font-bold tabular-nums text-amber-500 md:text-lg">
                  <Crown size={13} />
                  {cardkingdomQueuedCount}
                </p>
              </button>
            </>
          )}
        </div>

        {/* Export actions */}
        <div className="flex flex-shrink-0 flex-wrap items-center gap-2">
          <button
            onClick={() => onDownloadCsv(game === "mtg" ? "cardkingdom" : "tcgplayer")}
            disabled={isExporting || listingsCount === 0}
            className="btn-secondary px-3 py-1.5 text-xs"
            title={
              game === "mtg"
                ? `Check ${scope} against the Card Kingdom buylist and queue them for one order`
                : `Download TCGPlayer CSV for ${scope}`
            }
          >
            {exportingPlatform === (game === "mtg" ? "cardkingdom" : "tcgplayer") ? (
              <Loader2 size={13} className="animate-spin" />
            ) : (
              <Download size={13} />
            )}
            {game === "mtg" ? "Card Kingdom buylist" : "TCG CSV"}
          </button>
          <button
            onClick={() => onDownloadCsv("ebay")}
            disabled={isExporting || listingsCount === 0}
            className="btn-secondary px-3 py-1.5 text-xs"
            title={`Download eBay CSV for ${scope}`}
          >
            {exportingPlatform === "ebay" ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />}
            eBay CSV
          </button>
          <div className="mx-0.5 h-6 w-px bg-border" />
          {ebayConnected === false ? (
            <button
              onClick={onNavigateSettings}
              className="inline-flex items-center gap-1.5 rounded-lg border border-yellow-300 bg-yellow-50 px-3 py-1.5 text-xs font-medium text-yellow-600 transition-colors hover:bg-yellow-50 dark:border-yellow-900/50 dark:bg-yellow-950/30 dark:text-yellow-400 dark:hover:bg-yellow-950/50"
              title="Connect eBay account to publish directly"
            >
              <Link2 size={13} />
              Connect eBay
            </button>
          ) : !policiesConfigured ? (
            <button
              onClick={onNavigateSettings}
              className="inline-flex items-center gap-1.5 rounded-lg border border-yellow-300 bg-yellow-50 px-3 py-1.5 text-xs font-medium text-yellow-600 transition-colors hover:bg-yellow-50 dark:border-yellow-900/50 dark:bg-yellow-950/30 dark:text-yellow-400 dark:hover:bg-yellow-950/50"
              title={`Missing business policies: ${missingPolicies.join(", ")}`}
            >
              <AlertTriangle size={13} />
              Set {missingPolicies.join(", ")}
            </button>
          ) : (
            <>
              <label
                className="flex cursor-pointer select-none items-center gap-1.5 text-xs text-content-secondary"
                title="Publish every card's catalog art plus a generic card back instead of this session's scans — individual rows can opt in on their own from the match panel"
              >
                <input
                  type="checkbox"
                  checked={useCatalogImages}
                  onChange={(e) => onUseCatalogImagesChange(e.target.checked)}
                  className="h-3.5 w-3.5 rounded border-border accent-accent"
                />
                Catalog images
              </label>
              <button
                onClick={onPublish}
                disabled={isPublishing || listingsCount === 0 || !ebayConnected}
                className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-white transition-colors disabled:opacity-50"
                style={{ backgroundColor: "#0064D2" }}
                title={`Publish ${scope} to eBay`}
              >
                {isPublishing ? <Loader2 size={13} className="animate-spin" /> : <Upload size={13} />}
                Publish to eBay
              </button>
            </>
          )}
        </div>
      </div>

      {/* Error / summary banners */}
      {cardkingdomQueued && (
        <div className="flex items-center gap-2 border-t border-green-300 bg-green-50 px-4 py-2 text-xs text-green-600 dark:border-green-900/50 dark:bg-green-950/20 dark:text-green-400">
          <Check size={13} />
          <span className="flex-1">
            {cardkingdomQueued.cards} card{cardkingdomQueued.cards === 1 ? "" : "s"} on the Card Kingdom buylist queue
            {cardkingdomQueued.updated > 0 && ` (${cardkingdomQueued.updated} already queued)`} —{" "}
            {cardkingdomQueued.total} waiting in total
          </span>
          {onOpenCardkingdomQueue && (
            <button onClick={onOpenCardkingdomQueue} className="font-medium underline underline-offset-2">
              Open queue
            </button>
          )}
          <button
            onClick={onDismissCardkingdomQueued}
            className="rounded p-0.5 hover:bg-green-100 dark:hover:bg-green-900/30"
          >
            <X size={12} />
          </button>
        </div>
      )}
      {exportError && (
        <div className="flex items-center gap-2 border-t border-red-300 bg-red-50 px-4 py-2 text-xs text-red-600 dark:border-red-900/50 dark:bg-red-950/30 dark:text-red-400">
          <AlertTriangle size={13} />
          <span className="flex-1">{exportError}</span>
          <button onClick={onDismissError} className="rounded p-0.5 hover:bg-red-100 dark:hover:bg-red-900/30">
            <X size={12} />
          </button>
        </div>
      )}
      {exportNotice && (
        <div className="flex items-center gap-2 border-t border-yellow-300 bg-yellow-50 px-4 py-2 text-xs text-yellow-700 dark:border-yellow-900/50 dark:bg-yellow-950/20 dark:text-yellow-400">
          <AlertTriangle size={13} />
          <span className="flex-1">{exportNotice}</span>
          <button onClick={onDismissNotice} className="rounded p-0.5 hover:bg-yellow-100 dark:hover:bg-yellow-900/30">
            <X size={12} />
          </button>
        </div>
      )}
      {imageUploadErrors.length > 0 && (
        <div className="border-t border-red-300 bg-red-50 px-4 py-2 text-xs text-red-600 dark:border-red-900/50 dark:bg-red-950/30 dark:text-red-400">
          <div className="flex items-center gap-2">
            <AlertTriangle size={13} className="flex-shrink-0" />
            <span className="flex-1 font-medium">
              {imageUploadErrors.length} card{imageUploadErrors.length > 1 ? "s" : ""} failed to publish
            </span>
            <button onClick={onDismissImageErrors} className="rounded p-0.5 hover:bg-red-100 dark:hover:bg-red-900/30">
              <X size={12} />
            </button>
          </div>
          <ul className="ml-5 mt-1.5 space-y-0.5">
            {imageUploadErrors.map((e, i) => (
              <li key={i}>
                <span className="font-medium">{e.cardName}</span>{" "}
                <span className="text-red-500 dark:text-red-500">#{e.cardNumber}</span>{" "}
                <span className="text-red-400 dark:text-red-500">({e.setName})</span> &mdash; {e.error}
              </li>
            ))}
          </ul>
        </div>
      )}
      {publishSummary && (
        <div
          className={`flex items-center gap-2 border-t px-4 py-2 text-xs ${
            publishSummary.published === 0 && publishSummary.errors > 0
              ? "border-red-300 bg-red-50 text-red-600 dark:border-red-900/50 dark:bg-red-950/20 dark:text-red-400"
              : publishSummary.errors > 0 || (publishSummary.skippedDuplicates ?? 0) > 0
                ? "border-yellow-300 bg-yellow-50 text-yellow-600 dark:border-yellow-900/50 dark:bg-yellow-950/20 dark:text-yellow-400"
                : "border-green-300 bg-green-50 text-green-600 dark:border-green-900/50 dark:bg-green-950/20 dark:text-green-400"
          }`}
        >
          {publishSummary.published === 0 && publishSummary.errors > 0 ? (
            <AlertTriangle size={13} />
          ) : (publishSummary.skippedDuplicates ?? 0) > 0 ? (
            <AlertTriangle size={13} />
          ) : (
            <Check size={13} />
          )}
          <span className="flex-1">
            Published {publishSummary.published} of {publishSummary.total} listings
            {publishSummary.errors > 0 && ` (${publishSummary.errors} failed)`}
            {publishSummary.skipped ? ` (${publishSummary.skipped} skipped — expired schedule)` : ""}
            {publishSummary.skippedDuplicates
              ? ` (${publishSummary.skippedDuplicates} skipped — already published)`
              : ""}
            {publishSummary.deferred ? ` (${publishSummary.deferred} left to retry)` : ""}
          </span>
          <button onClick={onDismissSummary} className="rounded p-0.5 hover:bg-elevated">
            <X size={12} />
          </button>
        </div>
      )}
    </div>
  );
}
