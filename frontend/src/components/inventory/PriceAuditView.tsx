import NumberInput from "@/components/ui/NumberInput";
import { useEditListing } from "@/hooks/useEditListing";
import { type AuditFilter, FILTER_CHIPS, usePriceAudit } from "@/hooks/usePriceAudit";
import { getListingImages } from "@/lib/api";
import { relativeTime } from "@/lib/format";
import type { PriceAuditItem } from "@/types";
import { CheckCircle2, CircleDollarSign, HelpCircle, Loader2 } from "lucide-react";
import { useCallback } from "react";
import { EditListingModal } from "./EditListingModal";
import { PriceAuditAutoPanel } from "./PriceAuditAutoPanel";
import { PriceAuditConfirmModal } from "./PriceAuditConfirmModal";
import { PriceAuditHiddenList } from "./PriceAuditHiddenList";
import { PriceAuditStatsRow } from "./PriceAuditStatsRow";
import { PriceAuditTable } from "./PriceAuditTable";
import { RefreshButton } from "./RefreshButton";
import { Toast } from "./Toast";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function chipCount(key: AuditFilter, stats: ReturnType<typeof usePriceAudit>["stats"], hiddenCount: number): number {
  if (key === "all") return stats.checked;
  if (key === "flagged") return stats.flagged;
  if (key === "underpriced") return stats.underpriced;
  if (key === "overpriced") return stats.overpriced;
  if (key === "hidden") return hiddenCount;
  return stats.unmatched;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export function PriceAuditView({ visible }: { visible?: boolean }) {
  const audit = usePriceAudit(visible);

  const { startEditing, modalProps } = useEditListing({
    showToast: audit.showToast,
    onSaved: (itemId, updates) => {
      audit.setItems((prev) =>
        prev.map((it) => {
          if (it.item_id !== itemId) return it;
          const patched = { ...it };
          if (updates.title != null) patched.title = updates.title;
          if (updates.price != null) patched.ebay_price = updates.price;
          if (updates.condition != null) patched.condition = updates.condition;
          return patched;
        })
      );
    },
    onEnded: (itemId) => {
      audit.setItems((prev) => prev.filter((it) => it.item_id !== itemId));
    },
  });

  const handleEditItem = useCallback(
    async (item: PriceAuditItem) => {
      let imageUrls: string[] = item.image_url ? [item.image_url] : [];
      try {
        const resp = await getListingImages(item.item_id);
        if (resp.picture_urls.length > 0) imageUrls = resp.picture_urls;
      } catch {
        // Fall back to thumbnail
      }
      startEditing({
        itemId: item.item_id,
        title: item.title,
        price: item.ebay_price,
        condition: item.condition,
        imageUrls,
      });
    },
    [startEditing]
  );

  // -------------------------------------------------------------------------
  // Render
  // -------------------------------------------------------------------------

  // Pricing config (from the Settings page) the audit target is computed with.
  const adjPhrase = audit.pricingAdjustment ? ` + $${audit.pricingAdjustment.toFixed(2)}` : "";
  const roundPhrase = audit.roundTo99 ? ", rounded to .99" : "";
  const targetFormula = audit.roundTo99
    ? `Target price = floor(market${adjPhrase}) + $0.99.`
    : `Target price = market${adjPhrase}.`;

  return (
    <>
      {/* Description + scan button */}
      <div className="flex items-start justify-between gap-4">
        <div className="flex items-center gap-2">
          <p className="text-sm text-content-muted">
            Compare eBay prices against TCG market{adjPhrase}
            {roundPhrase}
            {audit.scannedAt != null && (
              <span className="text-content-faint"> · Last scanned {relativeTime(audit.scannedAt)}</span>
            )}
          </p>
          <div className="group relative flex items-center">
            <HelpCircle size={13} className="peer cursor-help text-content-muted" />
            <div className="pointer-events-none absolute left-0 top-full z-50 mt-1.5 w-64 rounded-lg border border-border bg-surface p-2.5 text-xs leading-relaxed text-content-secondary opacity-0 shadow-lg transition-opacity peer-hover:opacity-100">
              {targetFormula} Listings priced differently from target are flagged for update.
            </div>
          </div>
        </div>
        <RefreshButton
          onClick={() => audit.handleScan()}
          loading={audit.scanning}
          disabled={audit.scanning || audit.isQueueActive}
        />
      </div>

      {/* Stats row */}
      {audit.scanned && <PriceAuditStatsRow stats={audit.stats} />}

      {/* Daily auto price-update settings + status */}
      {audit.scanned && <PriceAuditAutoPanel visible={visible} />}

      {/* Controls bar */}
      {audit.scanned && (
        <div className="mt-4 flex items-center justify-between gap-3">
          <div className="flex items-center gap-1.5">
            {FILTER_CHIPS.map((chip) => {
              const count = chipCount(chip.key, audit.stats, audit.hiddenCount);
              return (
                <button
                  key={chip.key}
                  onClick={() => audit.setFilter(chip.key)}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                    audit.filter === chip.key
                      ? "bg-accent/15 text-accent"
                      : "text-content-tertiary hover:text-content-primary"
                  }`}
                >
                  {chip.label}
                  {count > 0 && <span className="ml-1 font-mono text-[10px] opacity-60">{count}</span>}
                </button>
              );
            })}
          </div>

          <div className="flex items-center gap-3">
            {audit.filter !== "hidden" && (
              <div className="flex items-center gap-1.5 text-[11px] text-content-muted">
                <span
                  className="text-content-faint"
                  title="Show only listings whose price move (|target − eBay|) falls in this range. A max here also caps Update All, so you can skip big drops from bad market data."
                >
                  Move
                </span>
                <NumberInput
                  value={audit.minChange ?? ""}
                  onChange={audit.setMinChange}
                  min={0}
                  step={audit.changeUnit === "%" ? 1 : 0.5}
                  placeholder="min"
                  prefix={audit.changeUnit === "$" ? "$" : undefined}
                  className="w-[68px]"
                />
                <span className="text-content-faint">–</span>
                <NumberInput
                  value={audit.maxChange ?? ""}
                  onChange={audit.setMaxChange}
                  min={0}
                  step={audit.changeUnit === "%" ? 1 : 0.5}
                  placeholder="max"
                  prefix={audit.changeUnit === "$" ? "$" : undefined}
                  className="w-[68px]"
                />
                <div className="flex overflow-hidden rounded-md border border-border">
                  {(["$", "%"] as const).map((u) => (
                    <button
                      key={u}
                      onClick={() => audit.setChangeUnit(u)}
                      className={`px-1.5 py-1 text-[11px] font-medium transition-colors ${
                        audit.changeUnit === u
                          ? "bg-accent/15 text-accent"
                          : "text-content-tertiary hover:text-content-primary"
                      }`}
                    >
                      {u}
                    </button>
                  ))}
                </div>
                {(audit.minChange != null || audit.maxChange != null) && (
                  <button
                    onClick={() => {
                      audit.setMinChange(undefined);
                      audit.setMaxChange(undefined);
                    }}
                    className="text-content-faint transition-colors hover:text-content-primary"
                    title="Clear range"
                  >
                    Clear
                  </button>
                )}
              </div>
            )}

            <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-content-muted">
              <input
                type="checkbox"
                checked={audit.forceEnrich}
                onChange={(e) => audit.setForceEnrich(e.target.checked)}
                className="accent-accent"
              />
              Force refresh prices
            </label>
          </div>
        </div>
      )}

      {/* Content */}
      {audit.scanning && !audit.scanned ? (
        <div className="flex flex-col items-center justify-center py-20 text-center">
          <Loader2 size={24} className="animate-spin text-content-muted" />
          <p className="mt-3 text-sm text-content-muted">Scanning listings…</p>
        </div>
      ) : !audit.scanned ? (
        <div className="mx-auto max-w-lg py-20 text-center">
          <div className="mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-accent/10">
            <CircleDollarSign size={28} className="text-accent" />
          </div>
          <h2 className="text-xl font-bold text-content-primary">Price Audit</h2>
          <p className="mx-auto mt-2 max-w-sm text-sm text-content-muted">
            Scan your eBay listings against current TCG market prices to catch mispriced cards before arbitrage bots do.
          </p>
          <RefreshButton onClick={() => audit.handleScan()} loading={audit.scanning} size="lg" className="mt-6" />
          <div className="mt-4 flex items-center justify-center gap-2">
            <label className="flex cursor-pointer items-center gap-1.5 text-xs text-content-faint">
              <input
                type="checkbox"
                checked={audit.forceEnrich}
                onChange={(e) => audit.setForceEnrich(e.target.checked)}
                className="accent-accent"
              />
              Force refresh market prices from TCGCSV
            </label>
          </div>
        </div>
      ) : audit.filter === "hidden" ? (
        <PriceAuditHiddenList items={audit.hiddenItems} onUnhide={audit.handleUnhide} />
      ) : audit.filteredItems.length === 0 ? (
        <div className="mx-auto max-w-lg py-16 text-center">
          <div className="mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-emerald-500/10">
            <CheckCircle2 size={28} className="text-emerald-500" />
          </div>
          <h2 className="text-xl font-bold text-content-primary">
            {audit.filter === "all" ? "No listings found" : "No listings match this filter"}
          </h2>
          <p className="mt-2 text-sm text-content-muted">
            {audit.filter === "flagged" && audit.stats.checked > 0
              ? "All listing prices match their TCG market targets."
              : "Try a different filter or scan again."}
          </p>
        </div>
      ) : (
        <PriceAuditTable
          filteredItems={audit.filteredItems}
          stats={audit.stats}
          selected={audit.selected}
          toggleSelect={audit.toggleSelect}
          toggleSelectAll={audit.toggleSelectAll}
          selectableFlagged={audit.selectableFlagged}
          sortKey={audit.sortKey}
          sortDir={audit.sortDir}
          handleSort={audit.handleSort}
          updateStatuses={audit.updateStatuses}
          updateProgress={audit.updateProgress}
          isQueueActive={audit.isQueueActive}
          onUpdate={audit.handleUpdate}
          onEnqueueUpdate={audit.enqueueUpdate}
          onHide={audit.handleHide}
          onEdit={handleEditItem}
        />
      )}

      {modalProps && <EditListingModal {...modalProps} />}

      {audit.pendingUpdateIds && (
        <PriceAuditConfirmModal
          count={audit.pendingUpdateIds.length}
          onConfirm={() => audit.confirmUpdate(audit.pendingUpdateIds ?? [])}
          onCancel={audit.cancelUpdate}
        />
      )}

      <Toast toast={audit.toast} />
    </>
  );
}
