import type { RepairResult } from "@/types";
import { AlertTriangle, ArrowUpDown, Check, X } from "lucide-react";

interface RepairResultBannerProps {
  repairResult: RepairResult;
  onDismiss: () => void;
}

export function RepairResultBanner({ repairResult, onDismiss }: RepairResultBannerProps) {
  const revisedFixes = (repairResult.available_fixes ?? []).filter((f) => f.status === "revised");
  const endedFixes = (repairResult.available_fixes ?? []).filter((f) => f.status === "ended");
  const flaggedFixes = (repairResult.available_fixes ?? []).filter((f) => f.status === "flagged");
  const errorFixes = (repairResult.available_fixes ?? []).filter((f) => f.status === "error");
  const hasAnyResult = repairResult.repaired > 0 || revisedFixes.length > 0 || endedFixes.length > 0;

  return (
    <>
      {/* Orphan repairs */}
      {repairResult.repaired > 0 && (
        <div className="mt-3 rounded-xl border border-green-500/30 bg-green-500/5 p-4">
          <div className="mb-2 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Check size={16} className="text-green-500" />
              <span className="text-sm font-medium text-green-500">
                Repaired {repairResult.repaired} orphaned listing{repairResult.repaired !== 1 && "s"} (
                {repairResult.rows_updated} inventory row{repairResult.rows_updated !== 1 && "s"} reassigned)
              </span>
            </div>
            <button onClick={onDismiss} className="text-content-muted hover:text-content-primary">
              <X size={14} />
            </button>
          </div>
          <div className="space-y-1.5">
            {repairResult.details.map((d, i) => (
              <div key={i} className="rounded-lg border border-border bg-surface px-3 py-2 text-xs">
                <div className="flex items-center gap-2">
                  <span className="text-content-muted">Ended:</span>
                  <span className="truncate text-content-secondary">{d.old_title || d.old_item_id}</span>
                </div>
                <div className="mt-0.5 flex items-center gap-2">
                  <span className="text-content-muted">Merged into:</span>
                  <span className="truncate text-content-primary">{d.new_title || d.new_item_id}</span>
                  <span className="font-mono text-[10px] text-content-faint">
                    ({d.rows_updated} row{d.rows_updated !== 1 && "s"})
                  </span>
                </div>
                {d.ebay_revised && (
                  <div className="mt-0.5 flex items-center gap-2">
                    <span className="text-content-muted">eBay qty:</span>
                    <span className="font-mono text-[10px] text-content-faint">
                      {d.ebay_qty_before} → {d.ebay_qty_after}
                    </span>
                  </div>
                )}
                {!d.ebay_revised && d.ebay_qty_before === d.ebay_qty_after && (
                  <div className="mt-0.5 flex items-center gap-2">
                    <span className="text-content-muted">eBay qty:</span>
                    <span className="font-mono text-[10px] text-content-faint">
                      {d.ebay_qty_after} (already correct)
                    </span>
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Available quantity fixes */}
      {revisedFixes.length > 0 && (
        <div className="mt-3 rounded-xl border border-blue-500/30 bg-blue-500/5 p-4">
          <div className="mb-2 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <ArrowUpDown size={16} className="text-blue-500" />
              <span className="text-sm font-medium text-blue-500">
                Revised {revisedFixes.length} listing{revisedFixes.length !== 1 && "s"} to match local inventory
              </span>
            </div>
            {repairResult.repaired === 0 && (
              <button onClick={onDismiss} className="text-content-muted hover:text-content-primary">
                <X size={14} />
              </button>
            )}
          </div>
          <div className="space-y-1">
            {revisedFixes.map((f) => (
              <div
                key={f.ebay_item_id}
                className="flex items-center gap-3 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs"
              >
                <span className="flex-1 truncate text-content-secondary">{f.title || f.ebay_item_id}</span>
                <span className="flex-shrink-0 font-mono text-content-muted">eBay: {f.ebay_available}</span>
                <span className="flex-shrink-0 font-mono text-blue-500">→ {f.new_ebay_qty ?? f.local_available}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Ended listings (oversold to 0 available) */}
      {endedFixes.length > 0 && (
        <div className="mt-3 rounded-xl border border-blue-500/30 bg-blue-500/5 p-4">
          <div className="mb-2 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Check size={16} className="text-blue-500" />
              <span className="text-sm font-medium text-blue-500">
                Ended {endedFixes.length} sold-out listing{endedFixes.length !== 1 && "s"} (0 available locally)
              </span>
            </div>
            {repairResult.repaired === 0 && revisedFixes.length === 0 && (
              <button onClick={onDismiss} className="text-content-muted hover:text-content-primary">
                <X size={14} />
              </button>
            )}
          </div>
          <div className="space-y-1">
            {endedFixes.map((f) => (
              <div
                key={f.ebay_item_id}
                className="flex items-center gap-3 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs"
              >
                <span className="flex-1 truncate text-content-secondary">{f.title || f.ebay_item_id}</span>
                <span className="flex-shrink-0 font-mono text-content-muted">eBay: {f.ebay_available}</span>
                <span className="flex-shrink-0 font-mono text-blue-500">→ ended</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Flagged (eBay over) */}
      {flaggedFixes.length > 0 && (
        <div className="mt-3 rounded-xl border border-amber-500/30 bg-amber-500/5 p-4">
          <div className="mb-2 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <AlertTriangle size={16} className="text-amber-500" />
              <span className="text-sm font-medium text-amber-500">
                {flaggedFixes.length} listing{flaggedFixes.length !== 1 && "s"} where eBay has more available than local
              </span>
            </div>
          </div>
          <div className="space-y-1">
            {flaggedFixes.map((f) => (
              <div
                key={f.ebay_item_id}
                className="flex items-center gap-3 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs"
              >
                <span className="flex-1 truncate text-content-secondary">{f.title || f.ebay_item_id}</span>
                <span className="flex-shrink-0 font-mono text-amber-500">eBay: {f.ebay_available}</span>
                <span className="flex-shrink-0 font-mono text-content-muted">Local: {f.local_available}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Error fixes */}
      {errorFixes.length > 0 && (
        <div className="mt-3 rounded-xl border border-red-500/30 bg-red-500/5 p-4">
          <div className="mb-2 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <AlertTriangle size={16} className="text-red-400" />
              <span className="text-sm font-medium text-red-400">
                {errorFixes.length} listing{errorFixes.length !== 1 && "s"} failed to revise
              </span>
            </div>
          </div>
          <div className="space-y-1">
            {errorFixes.map((f) => (
              <div key={f.ebay_item_id} className="rounded-lg border border-border bg-surface px-3 py-1.5 text-xs">
                <span className="truncate text-content-secondary">{f.title || f.ebay_item_id}</span>
                {f.error && <span className="ml-2 text-red-400">{f.error}</span>}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* All clear state */}
      {!hasAnyResult &&
        !repairResult.reconciliation?.ebay_over.length &&
        !repairResult.reconciliation?.ebay_under.length &&
        flaggedFixes.length === 0 && (
          <div className="mt-3 flex items-center justify-between rounded-xl border border-border bg-inset px-4 py-3">
            <div className="flex items-center gap-2">
              <Check size={14} className="text-green-500" />
              <span className="text-xs text-content-muted">
                No orphans found, all quantities match — local inventory is in sync with eBay.
              </span>
            </div>
            <button onClick={onDismiss} className="text-content-muted hover:text-content-primary">
              <X size={14} />
            </button>
          </div>
        )}

      {/* Reconciliation discrepancies */}
      {repairResult.reconciliation &&
        (repairResult.reconciliation.ebay_over.length > 0 || repairResult.reconciliation.ebay_under.length > 0) && (
          <div className="mt-3 rounded-xl border border-amber-500/30 bg-amber-500/5 p-4">
            <div className="mb-2 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <AlertTriangle size={16} className="text-amber-500" />
                <span className="text-sm font-medium text-amber-500">Quantity Discrepancies</span>
                <span className="text-xs text-content-muted">
                  ({repairResult.reconciliation.matched} listings matched)
                </span>
              </div>
              <button onClick={onDismiss} className="text-content-muted hover:text-content-primary">
                <X size={14} />
              </button>
            </div>

            {repairResult.reconciliation.ebay_over.length > 0 && (
              <div className="mb-3">
                <p className="mb-1.5 text-[11px] font-medium text-amber-500">
                  eBay has more than local ({repairResult.reconciliation.total_over_gap} cards)
                </p>
                <div className="space-y-1">
                  {repairResult.reconciliation.ebay_over.map((m) => (
                    <div
                      key={m.ebay_item_id}
                      className="flex items-center gap-3 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs"
                    >
                      <span className="flex-1 truncate text-content-secondary">{m.title || m.ebay_item_id}</span>
                      <span className="flex-shrink-0 font-mono text-amber-500">eBay: {m.ebay_qty}</span>
                      <span className="flex-shrink-0 font-mono text-content-muted">Local: {m.local_qty}</span>
                      <span className="flex-shrink-0 font-mono text-red-400">+{m.gap}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {repairResult.reconciliation.ebay_under.length > 0 && (
              <div>
                <p className="mb-1.5 text-[11px] font-medium text-amber-500">
                  Local has more than eBay ({repairResult.reconciliation.total_under_gap} cards)
                </p>
                <div className="space-y-1">
                  {repairResult.reconciliation.ebay_under.map((m) => (
                    <div
                      key={m.ebay_item_id}
                      className="flex items-center gap-3 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs"
                    >
                      <span className="flex-1 truncate text-content-secondary">{m.title || m.ebay_item_id}</span>
                      <span className="flex-shrink-0 font-mono text-content-muted">eBay: {m.ebay_qty}</span>
                      <span className="flex-shrink-0 font-mono text-amber-500">Local: {m.local_qty}</span>
                      <span className="flex-shrink-0 font-mono text-red-400">+{m.gap}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

      {repairResult.reconciliation?.not_in_cache && repairResult.reconciliation.not_in_cache.length > 0 && (
        <div className="mt-3 rounded-xl border border-red-500/30 bg-red-500/5 p-4">
          <div className="mb-2 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <AlertTriangle size={16} className="text-red-400" />
              <span className="text-sm font-medium text-red-400">Local Items Missing From the eBay Cache</span>
              <span className="text-xs text-content-muted">
                ({repairResult.reconciliation.not_in_cache.length} listing
                {repairResult.reconciliation.not_in_cache.length !== 1 && "s"})
              </span>
            </div>
            <button onClick={onDismiss} className="text-content-muted hover:text-content-primary">
              <X size={14} />
            </button>
          </div>
          <p className="mb-2 text-[11px] text-content-muted">
            These items have available inventory rows but no entry in the eBay cache. That means the listing ended{" "}
            <em>or</em> the last sync simply lost it — the seller-list fetch drops live listings. Repair Orphans checks
            each one against eBay and only acts on the ones eBay confirms are gone.
          </p>
          <div className="space-y-1">
            {repairResult.reconciliation.not_in_cache.map((item) => (
              <div
                key={item.ebay_item_id}
                className="flex items-center gap-3 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs"
              >
                <span className="flex-1 truncate text-content-secondary">{item.title || item.ebay_item_id}</span>
                <span className="flex-shrink-0 font-mono text-red-400">{item.local_qty} available</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </>
  );
}
