import { ZoomThumb } from "@/components/review/ZoomThumb";
import type { RefresherSortKey } from "@/hooks/useListingRefresher";
import { useListingRefresher } from "@/hooks/useListingRefresher";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { formatDate, relativeTime } from "@/lib/format";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronUp,
  Clock,
  ExternalLink,
  HelpCircle,
  Loader2,
  RefreshCw,
  RotateCw,
  Search as SearchIcon,
  Settings2,
  XCircle,
  Zap,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { AutoReindexerPanel } from "./AutoReindexerPanel";
import { AgeBadge, ConditionBadge } from "./badges";
import { RefreshButton } from "./RefreshButton";
import { RefreshConfirmModal } from "./RefreshConfirmModal";
import { RefresherSettingsPanel } from "./RefresherSettingsPanel";
import { SyncProgress } from "./SyncProgress";
import { Toast } from "./Toast";
import { ViewHeader } from "./ViewHeader";

// ---------------------------------------------------------------------------
// Sortable column header
// ---------------------------------------------------------------------------

function SortHeader({
  label,
  k,
  sortKey,
  sortDir,
  onSort,
  align = "left",
  dense = false,
}: {
  label: string;
  k: RefresherSortKey;
  sortKey: RefresherSortKey | null;
  sortDir: "asc" | "desc";
  onSort: (k: RefresherSortKey) => void;
  align?: "left" | "center" | "right";
  dense?: boolean;
}) {
  const active = sortKey === k;
  const justify = align === "center" ? "justify-center" : align === "right" ? "justify-end" : "justify-start";
  return (
    <button
      onClick={() => onSort(k)}
      className={`flex w-full items-center gap-0.5 rounded ${dense ? "px-0.5" : "px-3"} py-2.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50 ${justify} ${
        active ? "text-accent" : "text-content-muted hover:text-content-primary"
      }`}
    >
      {label}
      {active && (sortDir === "asc" ? <ChevronUp size={11} /> : <ChevronDown size={11} />)}
    </button>
  );
}

// ---------------------------------------------------------------------------
// Editable metric cell (views / watchers — manual override)
// ---------------------------------------------------------------------------

function MetricCell({
  value,
  onCommit,
  label,
}: {
  value: number | null | undefined;
  onCommit: (v: number) => void;
  label: string;
}) {
  const [draft, setDraft] = useState(value != null ? String(value) : "");

  useEffect(() => {
    setDraft(value != null ? String(value) : "");
  }, [value]);

  const commit = () => {
    const n = parseInt(draft, 10);
    if (Number.isNaN(n) || n < 0 || n === value) {
      setDraft(value != null ? String(value) : "");
      return;
    }
    onCommit(n);
  };

  return (
    <input
      type="text"
      inputMode="numeric"
      value={draft}
      onChange={(e) => {
        if (e.target.value === "" || /^\d+$/.test(e.target.value)) setDraft(e.target.value);
      }}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") (e.target as HTMLInputElement).blur();
      }}
      placeholder="—"
      aria-label={label}
      className="w-full rounded border border-transparent bg-transparent px-1 py-0.5 text-center font-mono text-xs tabular-nums text-content-muted transition-colors hover:border-border focus:border-accent focus:text-content-primary focus:outline-none"
    />
  );
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export function ListingRefresherView({ visible }: { visible?: boolean }) {
  const r = useListingRefresher(visible);
  const scrollRef = useRef<HTMLDivElement>(null);
  // On narrow viewports drop the secondary columns so the table never overflows.
  const compact = !useMediaQuery("(min-width: 1024px)");

  const virtualizer = useVirtualizer({
    count: r.visibleItems.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 64,
    overscan: 10,
  });

  if (!r.settingsLoaded) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 size={24} className="animate-spin text-content-muted" />
      </div>
    );
  }

  // Wide and compact share the Tier-1 columns (checkbox, image, card, price,
  // days-old, link); compact drops SKU/Cond/Qty/Views/Watchers/Listed. The
  // header and rows below guard those cells with the same `compact` flag so the
  // rendered cell count always matches the active template.
  const gridColsWide = "28px 64px 1fr 100px 80px 50px 52px 52px 70px 90px 90px 28px";
  const gridColsCompact = "28px 56px 1fr 70px 64px 28px";
  const gridCols = compact ? gridColsCompact : gridColsWide;

  return (
    <>
      {/* Header */}
      <ViewHeader
        title="Listing Refresher"
        description={`Find and refresh stale eBay listings older than ${r.settings.threshold_days} days.`}
        lastSyncedAt={r.cacheFetchedAt}
        actions={
          <>
            <button
              onClick={r.handleSync}
              disabled={r.syncing || r.scanning || r.refreshing}
              className="inline-flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm font-medium text-content-secondary transition-colors hover:bg-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50 disabled:opacity-60"
            >
              {r.syncing ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} />}
              {r.syncing ? "Syncing..." : "Sync from eBay"}
            </button>
            <RefreshButton
              onClick={() => r.handleScan()}
              loading={r.scanning}
              disabled={r.scanning || r.refreshing || r.syncing}
            />
          </>
        }
      >
        {r.settings.auto_refresh_enabled && r.lastRun && (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="inline-flex items-center gap-1 rounded-md bg-inset px-2 py-1 text-[11px] text-content-secondary">
              <RotateCw size={11} className="text-accent" /> {r.lastRun.soft_reindexed} reindexed
            </span>
            <span className="inline-flex items-center gap-1 rounded-md bg-inset px-2 py-1 text-[11px] text-content-secondary">
              <Zap size={11} className="text-amber-500" /> {r.lastRun.hard_refreshed} relisted
            </span>
            {r.lastRun.skipped_cooldown > 0 && (
              <span className="inline-flex items-center gap-1 rounded-md bg-inset px-2 py-1 text-[11px] text-content-secondary">
                <Clock size={11} className="text-content-faint" /> {r.lastRun.skipped_cooldown} on cooldown
              </span>
            )}
            <span className="text-[11px] text-content-faint">
              ran {relativeTime(Date.parse(r.lastRun.ran_at) / 1000)}
            </span>
          </div>
        )}
      </ViewHeader>

      {/* Stats row (only after scan) */}
      {r.scanned && r.items.length > 0 && (
        <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
          {[
            { label: "Stale Listings", value: r.items.length.toLocaleString() },
            { label: "Selected", value: r.selected.size.toLocaleString() },
            {
              label: "Total Value",
              value: `$${r.items.reduce((s, i) => s + (i.price ?? 0), 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`,
            },
            { label: "Avg Age", value: `${Math.round(r.items.reduce((s, i) => s + i.age_days, 0) / r.items.length)}d` },
          ].map((s) => (
            <div key={s.label} className="rounded-lg border border-border bg-inset p-4">
              <p className="font-mono text-xl font-semibold tabular-nums text-content-primary">{s.value}</p>
              <p className="mt-0.5 text-xs text-content-muted">{s.label}</p>
            </div>
          ))}
        </div>
      )}

      {/* Toolbar */}
      <div className="mt-5 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <button
            onClick={r.toggleSettingsOpen}
            aria-expanded={r.settingsOpen}
            className={`inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50 ${
              r.settingsOpen ? "border-accent/30 bg-accent/15 text-accent" : "text-content-secondary hover:bg-elevated"
            }`}
          >
            <Settings2 size={12} />
            Settings
            {r.settingsOpen ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
          </button>
          <div className="relative flex items-center">
            <button
              type="button"
              aria-label="What does refreshing do?"
              className="peer flex cursor-help items-center rounded text-content-muted transition-colors hover:text-content-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
            >
              <HelpCircle size={13} />
            </button>
            <div className="pointer-events-none absolute left-0 top-full z-50 mt-1.5 w-56 rounded-lg border border-border bg-surface p-2.5 text-xs leading-relaxed text-content-secondary opacity-0 shadow-lg transition-opacity peer-hover:opacity-100 peer-focus-visible:opacity-100">
              Ends and immediately relists each item to reset its listing age. Title, price, photos, and all details are
              preserved.
            </div>
          </div>
          {r.scanned && r.items.length > 0 && (
            <div className="relative">
              <SearchIcon
                size={13}
                className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-content-faint"
              />
              <input
                type="text"
                value={r.search}
                onChange={(e) => r.setSearch(e.target.value)}
                placeholder="Search card, set, SKU..."
                className="w-56 rounded-lg border border-border bg-transparent py-1.5 pl-8 pr-2 text-xs text-content-primary placeholder:text-content-faint focus:border-accent focus:outline-none"
              />
            </div>
          )}
        </div>

        <div className="flex items-center gap-2">
          {r.scanned && r.items.length > 0 && (
            <>
              <button
                onClick={() => r.handleRefresh(r.visibleItems.map((i) => i.item_id))}
                disabled={r.refreshing || r.visibleItems.length === 0}
                className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50 disabled:opacity-60"
              >
                <RefreshCw size={12} />
                {r.search.trim() ? `Refresh All (${r.visibleItems.length})` : "Refresh All"}
              </button>
              <button
                onClick={() => r.handleRefresh(Array.from(r.selected))}
                disabled={r.selected.size === 0 || r.refreshing}
                className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-accent-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50 disabled:opacity-60"
              >
                <RefreshCw size={12} />
                Refresh Selected ({r.selected.size})
              </button>
            </>
          )}
        </div>
      </div>

      {/* Collapsible settings panel + auto re-indexer controls */}
      {r.settingsOpen && (
        <>
          <RefresherSettingsPanel settings={r.settings} onUpdate={r.updateSetting} />
          <AutoReindexerPanel
            settings={r.settings}
            lastRun={r.lastRun}
            autoRunning={r.autoRunning}
            dryRunResult={r.dryRunResult}
            onRun={r.runAuto}
            onDismiss={r.dismissDryRun}
            onToggleAuto={(v) => r.updateSetting("auto_refresh_enabled", v)}
          />
        </>
      )}

      {/* Warnings */}
      {r.warnings.map((w, i) => (
        <div
          key={i}
          className="mt-3 flex items-start gap-2 rounded-lg border border-yellow-500/20 bg-yellow-500/5 px-4 py-3 text-sm text-yellow-600 dark:text-yellow-400"
        >
          <AlertTriangle size={16} className="mt-0.5 shrink-0" />
          <p>{w}</p>
        </div>
      ))}

      {/* Sync progress (eBay inventory cache) */}
      <SyncProgress status={r.syncStatus} className="mt-3" />

      {/* Progress bar */}
      {r.refreshProgress && (
        <div className="mt-3 flex items-center gap-2 rounded-lg border border-accent/20 bg-accent/5 px-4 py-2.5 text-sm text-accent">
          <Loader2 size={14} className="animate-spin" />
          {r.refreshProgress}
        </div>
      )}

      {/* Content */}
      {r.scanning && !r.scanned ? (
        <div className="flex flex-col items-center justify-center py-16 text-center">
          <Loader2 size={24} className="animate-spin text-content-muted" />
          <p className="mt-3 text-sm text-content-muted">Loading stale listings…</p>
        </div>
      ) : !r.scanned ? (
        <div className="mx-auto max-w-lg py-16 text-center">
          <div className="mx-auto mb-6 flex h-16 w-16 items-center justify-center rounded-2xl bg-accent/10">
            <RefreshCw size={28} className="text-accent" />
          </div>
          <h2 className="text-xl font-bold text-content-primary">Scan for stale listings</h2>
          <p className="mt-2 text-sm text-content-muted">
            Find active eBay listings older than {r.settings.threshold_days} days and refresh them to boost visibility.
          </p>
          <p className="mt-1.5 text-xs text-content-faint">
            Refreshing ends and immediately relists each item, preserving all details.
          </p>
        </div>
      ) : r.items.length === 0 ? (
        <div className="mx-auto max-w-lg py-16 text-center">
          <div className="mx-auto mb-6 flex h-16 w-16 items-center justify-center rounded-2xl bg-green-500/10">
            <RefreshCw size={28} className="text-green-500" />
          </div>
          {r.skippedByTraffic > 0 ? (
            <>
              <h2 className="text-xl font-bold text-content-primary">Nothing to refresh</h2>
              <p className="mt-2 text-sm text-content-muted">
                {r.skippedByTraffic} stale listing{r.skippedByTraffic !== 1 ? "s" : ""} skipped because{" "}
                {r.skippedByTraffic !== 1 ? "they're" : "it's"} getting traffic above your views/watchers thresholds.
              </p>
              <p className="mt-1.5 text-xs text-content-faint">
                Raise the "Skip if views/watchers over" thresholds in Settings to include them.
              </p>
            </>
          ) : (
            <>
              <h2 className="text-xl font-bold text-content-primary">All listings are fresh</h2>
              <p className="mt-2 text-sm text-content-muted">
                No listings older than {r.settings.threshold_days} days found.
              </p>
            </>
          )}
        </div>
      ) : (
        <div className="mt-4 rounded-xl border border-border bg-surface">
          {/* Table header */}
          <div className="grid items-center border-b border-border" style={{ gridTemplateColumns: gridCols }}>
            <div className="flex items-center justify-center px-1 py-2.5">
              <input
                type="checkbox"
                aria-label="Select all visible listings"
                checked={r.visibleItems.length > 0 && r.visibleItems.every((i) => r.selected.has(i.item_id))}
                onChange={r.toggleSelectAll}
                className="accent-accent"
              />
            </div>
            <div />
            <SortHeader label="Card" k="card" sortKey={r.sortKey} sortDir={r.sortDir} onSort={r.toggleSort} />
            {!compact && (
              <>
                <SortHeader label="SKU" k="sku" sortKey={r.sortKey} sortDir={r.sortDir} onSort={r.toggleSort} />
                <SortHeader label="Cond" k="condition" sortKey={r.sortKey} sortDir={r.sortDir} onSort={r.toggleSort} />
                <SortHeader
                  label="Qty"
                  k="quantity"
                  sortKey={r.sortKey}
                  sortDir={r.sortDir}
                  onSort={r.toggleSort}
                  align="center"
                />
                <SortHeader
                  label="Views"
                  k="views"
                  sortKey={r.sortKey}
                  sortDir={r.sortDir}
                  onSort={r.toggleSort}
                  align="center"
                  dense
                />
                <SortHeader
                  label="Watch"
                  k="watchers"
                  sortKey={r.sortKey}
                  sortDir={r.sortDir}
                  onSort={r.toggleSort}
                  align="center"
                  dense
                />
              </>
            )}
            <SortHeader
              label="Price"
              k="price"
              sortKey={r.sortKey}
              sortDir={r.sortDir}
              onSort={r.toggleSort}
              align="right"
            />
            {!compact && <div className="px-3 py-2.5 text-xs font-medium text-content-muted">Listed</div>}
            <SortHeader label="Days Old" k="age" sortKey={r.sortKey} sortDir={r.sortDir} onSort={r.toggleSort} />
            <div />
          </div>

          {/* Virtual rows */}
          <div ref={scrollRef} className="overflow-auto" style={{ maxHeight: "calc(100dvh - 420px)", minHeight: 200 }}>
            {r.visibleItems.length === 0 ? (
              <div className="px-4 py-12 text-center">
                <p className="text-sm text-content-muted">
                  {r.search.trim() ? "No listings match your search" : "No stale listings found"}
                </p>
              </div>
            ) : (
              <div
                style={{
                  height: virtualizer.getTotalSize(),
                  position: "relative",
                }}
              >
                {virtualizer.getVirtualItems().map((vRow) => {
                  const item = r.visibleItems[vRow.index];
                  const isSelected = r.selected.has(item.item_id);
                  const rr = r.refreshResults.get(item.item_id);
                  const aspects = item.aspects || {};
                  const cardName = aspects["Card Name"] || "";
                  const cardNumber = aspects["Card Number"] || "";
                  const setName = aspects["Set"] || "";
                  const condition = item.condition || "";

                  let rowBg = "hover:bg-elevated/40";
                  if (rr?.status === "refreshed") rowBg = "bg-green-500/8";
                  else if (rr?.status === "error") rowBg = "bg-red-500/8";
                  else if (isSelected) rowBg = "bg-accent/8";

                  return (
                    <div
                      key={item.item_id}
                      data-index={vRow.index}
                      ref={virtualizer.measureElement}
                      className={`grid items-center border-b border-border/40 transition-colors ${rowBg}`}
                      style={{
                        gridTemplateColumns: gridCols,
                        position: "absolute",
                        top: 0,
                        left: 0,
                        width: "100%",
                        transform: `translateY(${vRow.start}px)`,
                      }}
                    >
                      {/* Checkbox / status icon */}
                      <div className="flex items-center justify-center">
                        {rr?.status === "refreshed" ? (
                          <Check size={14} className="text-green-500" aria-hidden />
                        ) : rr?.status === "error" ? (
                          <XCircle size={14} className="text-red-500" aria-hidden />
                        ) : (
                          <input
                            type="checkbox"
                            aria-label={`Select ${cardName || item.title}`}
                            checked={isSelected}
                            onChange={() => r.toggleSelect(item.item_id)}
                            className="accent-accent"
                          />
                        )}
                      </div>

                      {/* Image */}
                      <div className="py-1">
                        {item.image_url && (
                          <ZoomThumb
                            src={item.image_url}
                            alt={item.title || ""}
                            sizeClass={compact ? "h-12 w-12" : "h-14 w-14"}
                          />
                        )}
                      </div>

                      {/* Card info */}
                      <div className="min-w-0 px-3">
                        <p className="truncate text-xs text-content-secondary">
                          {cardName || item.title}
                          {cardNumber && <span className="ml-1 text-content-faint">#{cardNumber}</span>}
                        </p>
                        {setName && <p className="truncate text-[10px] text-content-faint">{setName}</p>}
                        {compact && condition && <ConditionBadge condition={condition} className="mt-0.5" />}
                        {rr?.status === "refreshed" && rr.new_item_id && (
                          <p className="mt-0.5 text-[10px] text-green-500">
                            New ID:{" "}
                            <a
                              href={`https://www.ebay.com/itm/${rr.new_item_id}`}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="font-mono hover:underline"
                            >
                              {rr.new_item_id}
                            </a>
                          </p>
                        )}
                        {rr?.status === "error" && (
                          <p className="mt-0.5 text-[10px] text-red-500">
                            {rr.ended_but_not_relisted ? "Ended but relist failed" : rr.error || "Refresh failed"}
                          </p>
                        )}
                      </div>

                      {!compact && (
                        <>
                          {/* SKU */}
                          <div className="truncate px-3 font-mono text-[10px] text-content-faint">
                            {item.sku || "—"}
                          </div>

                          {/* Condition */}
                          <div className="px-3">
                            <ConditionBadge condition={condition} />
                          </div>

                          {/* Qty */}
                          <div className="px-3 text-center font-mono text-xs tabular-nums text-content-muted">
                            {item.quantity}
                          </div>

                          {/* Views (editable) */}
                          <div className="px-1">
                            <MetricCell
                              value={item.views}
                              label="Views"
                              onCommit={(v) => r.updateItemMetrics(item.item_id, { views: v })}
                            />
                          </div>

                          {/* Watchers (editable) */}
                          <div className="px-1">
                            <MetricCell
                              value={item.watchers}
                              label="Watchers"
                              onCommit={(v) => r.updateItemMetrics(item.item_id, { watchers: v })}
                            />
                          </div>
                        </>
                      )}

                      {/* Price */}
                      <div className="px-3 text-right font-mono text-xs tabular-nums text-content-secondary">
                        {item.price != null ? `$${item.price.toFixed(2)}` : "—"}
                      </div>

                      {/* Listed date */}
                      {!compact && (
                        <div className="px-3 text-[10px] text-content-faint">{formatDate(item.start_time)}</div>
                      )}

                      {/* Age badge */}
                      <div className="px-3">
                        <AgeBadge days={item.age_days} thresholds={[120, 90, 60]} />
                      </div>

                      {/* External link */}
                      <div className="flex items-center justify-center">
                        <a
                          href={`https://www.ebay.com/itm/${rr?.new_item_id || item.item_id}`}
                          target="_blank"
                          rel="noopener noreferrer"
                          aria-label="Open listing on eBay"
                          className="inline-flex rounded p-1 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
                        >
                          <ExternalLink size={12} />
                        </a>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Footer */}
          {r.items.length > 0 && (
            <div className="border-t border-border px-4 py-2">
              <p className="text-xs text-content-faint">
                {r.search.trim()
                  ? `${r.visibleItems.length.toLocaleString()} of ${r.items.length.toLocaleString()} stale listings`
                  : `${r.items.length.toLocaleString()} stale listing${r.items.length !== 1 ? "s" : ""} found`}
                {r.skippedByTraffic > 0 && ` · ${r.skippedByTraffic.toLocaleString()} skipped (getting traffic)`}
                {r.selected.size > 0 && ` · ${r.selected.size} selected`}
              </p>
            </div>
          )}
        </div>
      )}

      {/* Confirm refresh modal (shared relist flow) */}
      {r.pendingRelist && (
        <RefreshConfirmModal items={r.pendingRelist} onConfirm={r.confirmRelist} onCancel={r.cancelRelist} />
      )}

      <Toast toast={r.toast} />
    </>
  );
}
