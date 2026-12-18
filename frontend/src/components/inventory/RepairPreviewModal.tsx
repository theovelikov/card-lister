import { Modal } from "@/components/ui/Modal";
import { useAppInfo } from "@/hooks/useAppInfo";
import { codeField, matchesQuery, textField } from "@/lib/fuzzySearch";
import type {
  AvailableMismatch,
  DiscrepancySummary,
  DuplicateSlot,
  FalseEnded,
  MixedIdentityListing,
  OversoldOrder,
  RepairProposal,
  SyncGap,
  UnmatchedOrphan,
} from "@/types";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUpDown,
  Check,
  ExternalLink,
  Loader2,
  Package,
  Pencil,
  RotateCcw,
  Search,
  X,
} from "lucide-react";
import { useMemo, useState } from "react";

type FilterTab = "oversold" | "orphans" | "qty" | "false-ended" | "duplicate-slots" | "mixed-identity" | "all";
type QtySubTab = "all" | "under" | "over";

function EbayLink({ itemId, title }: { itemId: string; title: string }) {
  return (
    <a
      href={`https://www.ebay.com/itm/${itemId}`}
      target="_blank"
      rel="noopener noreferrer"
      className="group inline-flex items-center gap-1 truncate text-xs hover:underline"
    >
      {title || itemId}
      <ExternalLink size={10} className="flex-shrink-0 opacity-0 transition-opacity group-hover:opacity-100" />
    </a>
  );
}

function matchesSearch(
  q: string,
  textFields: (string | null | undefined)[],
  codeFields: (string | null | undefined)[]
): boolean {
  return matchesQuery(q, [...textFields.map(textField), ...codeFields.map(codeField)]);
}

interface RepairPreviewModalProps {
  repairPreview: RepairProposal[];
  unmatchedOrphans: UnmatchedOrphan[];
  availableMismatches: AvailableMismatch[];
  falseEnded: FalseEnded[];
  duplicateSlots: DuplicateSlot[];
  oversoldOrders: OversoldOrder[];
  syncGaps: SyncGap[];
  mixedIdentity: MixedIdentityListing[];
  summary: DiscrepancySummary | null;
  repairAction: "idle" | "confirming" | "queueing-relist";
  onConfirm: (types: string[]) => void;
  onQueueRelist: (ebayItemIds: string[]) => void;
  onEdit?: (mismatch: AvailableMismatch) => void;
  onClose: () => void;
}

export function RepairPreviewModal({
  repairPreview,
  unmatchedOrphans,
  availableMismatches,
  falseEnded,
  duplicateSlots,
  oversoldOrders,
  syncGaps,
  mixedIdentity,
  summary,
  repairAction,
  onConfirm,
  onQueueRelist,
  onEdit,
  onClose,
}: RepairPreviewModalProps) {
  const { devMode } = useAppInfo();
  const orphanCount = repairPreview.length + unmatchedOrphans.length;
  const ebayUnder = availableMismatches.filter((m) => m.direction === "ebay_under");
  const ebayOver = availableMismatches.filter((m) => m.direction === "ebay_over");
  // eBay-over is auto-revised DOWN to local stock — "oversell" always (even to
  // 0, the copy sold), "under_recorded" only when local > 0. Revising an
  // under_recorded listing to 0 would end it while a real untracked card might
  // exist, so those stay flagged for manual review.
  const isOverAutoFixable = (m: AvailableMismatch) => m.subtype === "oversell" || m.local_available > 0;
  const ebayOverFixable = ebayOver.filter(isOverAutoFixable);

  // Oversold is the most serious (a buyer paid with no stock) so it wins the
  // default view when present; otherwise fall back to the prior priority order.
  const computeDefaultTab = (): FilterTab => {
    if (oversoldOrders.length > 0) return "oversold";
    if (falseEnded.length > 0) return "false-ended";
    if (orphanCount > 0) return "orphans";
    if (availableMismatches.length > 0) return "qty";
    return "all";
  };
  const [activeTab, setActiveTab] = useState<FilterTab>(computeDefaultTab);
  const [qtySubTab, setQtySubTab] = useState<QtySubTab>("all");
  const [search, setSearch] = useState("");

  const showOversold = activeTab === "all" || activeTab === "oversold";
  const showOrphans = activeTab === "all" || activeTab === "orphans";
  const showQty = activeTab === "all" || activeTab === "qty";
  const showFalseEnded = activeTab === "all" || activeTab === "false-ended";
  const showDuplicateSlots = activeTab === "all" || activeTab === "duplicate-slots";
  const showMixedIdentity = activeTab === "all" || activeTab === "mixed-identity";

  const q = search.trim();
  const filteredProposals = useMemo(
    () =>
      q
        ? repairPreview.filter((p) => matchesSearch(q, [p.old_title, p.target_title], [p.old_item_id, p.new_item_id]))
        : repairPreview,
    [q, repairPreview]
  );
  const filteredUnmatched = useMemo(
    () => (q ? unmatchedOrphans.filter((u) => matchesSearch(q, [u.title], [u.ebay_item_id])) : unmatchedOrphans),
    [q, unmatchedOrphans]
  );
  const filteredEbayUnder = useMemo(
    () => (q ? ebayUnder.filter((m) => matchesSearch(q, [m.title], [m.ebay_item_id, m.sku])) : ebayUnder),
    [q, ebayUnder]
  );
  const filteredEbayOver = useMemo(
    () => (q ? ebayOver.filter((m) => matchesSearch(q, [m.title], [m.ebay_item_id, m.sku])) : ebayOver),
    [q, ebayOver]
  );
  const filteredFalseEnded = useMemo(
    () => (q ? falseEnded.filter((fe) => matchesSearch(q, [fe.title], [fe.ebay_item_id])) : falseEnded),
    [q, falseEnded]
  );
  const filteredDuplicateSlots = useMemo(
    () =>
      q
        ? duplicateSlots.filter((d) =>
            matchesSearch(
              q,
              [d.storage_location, ...d.rows.map((r) => r.title || r.card_name)],
              d.rows.map((r) => r.ebay_item_id)
            )
          )
        : duplicateSlots,
    [q, duplicateSlots]
  );
  const filteredMixedIdentity = useMemo(
    () =>
      q
        ? mixedIdentity.filter((m) =>
            matchesSearch(
              q,
              [m.title, ...m.variants.flatMap((v) => v.rows.map((r) => r.storage_location))],
              [m.ebay_item_id]
            )
          )
        : mixedIdentity,
    [q, mixedIdentity]
  );
  const filteredOversold = useMemo(
    () =>
      q
        ? oversoldOrders.filter((o) =>
            matchesSearch(q, [o.title, o.ship_to_name, o.buyer_name], [o.ebay_item_id, o.ebay_order_id, o.sku])
          )
        : oversoldOrders,
    [q, oversoldOrders]
  );

  const tabs: { key: FilterTab; label: string; count: number; color: string }[] = [
    { key: "oversold", label: "Oversold", count: oversoldOrders.length, color: "text-red-500" },
    { key: "false-ended", label: "False Ended", count: falseEnded.length, color: "text-purple-400" },
    { key: "orphans", label: "Orphans", count: orphanCount, color: "text-red-400" },
    { key: "qty", label: "Qty Mismatch", count: availableMismatches.length, color: "text-blue-500" },
    { key: "duplicate-slots", label: "Duplicate Slots", count: duplicateSlots.length, color: "text-amber-500" },
    { key: "mixed-identity", label: "Mixed Cards", count: mixedIdentity.length, color: "text-orange-400" },
  ];

  return (
    <Modal
      onClose={onClose}
      backdropClassName="bg-black/50"
      panelClassName="mx-4 flex max-h-[80vh] w-full max-w-2xl flex-col rounded-2xl border border-border bg-surface shadow-xl"
    >
      <>
        {/* Header */}
        <div className="flex items-center justify-between border-b border-border px-5 py-4">
          <div>
            <h3 className="text-base font-semibold text-content-primary">Inventory Repair</h3>
            {summary && (
              <p className="mt-0.5 text-xs text-content-muted">
                {summary.total_checked} checked · {summary.matched_count} matched
              </p>
            )}
          </div>
          <button onClick={onClose} className="p-1 text-content-muted hover:text-content-primary">
            <X size={18} />
          </button>
        </div>

        {/* Filter tabs */}
        <div className="flex items-center gap-1.5 border-b border-border bg-inset/50 px-5 py-2.5">
          <button
            onClick={() => setActiveTab("all")}
            className={`rounded-lg px-2.5 py-1 text-[11px] font-medium transition-colors ${
              activeTab === "all"
                ? "border border-border bg-elevated text-content-primary"
                : "text-content-muted hover:text-content-secondary"
            }`}
          >
            All
          </button>
          {tabs.map(
            (tab) =>
              tab.count > 0 && (
                <button
                  key={tab.key}
                  onClick={() => setActiveTab(tab.key)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[11px] font-medium transition-colors ${
                    activeTab === tab.key
                      ? "border border-border bg-elevated text-content-primary"
                      : "text-content-muted hover:text-content-secondary"
                  }`}
                >
                  {tab.label}
                  <span className={`font-mono ${activeTab === tab.key ? tab.color : "text-content-faint"}`}>
                    {tab.count}
                  </span>
                </button>
              )
          )}
          {summary && summary.matched_count > 0 && (
            <span className="ml-auto inline-flex items-center gap-1 text-[10px] text-content-faint">
              <Check size={10} className="text-green-500" />
              {summary.matched_count} in sync
            </span>
          )}
        </div>

        {/* Search */}
        <div className="border-b border-border px-5 py-2">
          <div className="relative">
            <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-content-faint" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter by title or item ID..."
              className="w-full rounded-lg border border-border bg-inset py-1.5 pl-8 pr-3 text-xs text-content-primary placeholder:text-content-faint focus:border-blue-500/50 focus:outline-none"
            />
            {search && (
              <button
                onClick={() => setSearch("")}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-content-faint hover:text-content-muted"
              >
                <X size={12} />
              </button>
            )}
          </div>
        </div>

        {/* Scrollable content */}
        <div className="flex-1 space-y-3 overflow-y-auto px-5 py-4">
          {/* --- Oversold Orders (paid, no physical copy to fulfill) — detection-only --- */}
          {showOversold && filteredOversold.length > 0 && (
            <>
              <div className="flex items-center gap-2 pt-1">
                <AlertTriangle size={14} className="text-red-500" />
                <p className="text-xs font-semibold text-red-500">
                  Oversold — no stock to fulfill ({filteredOversold.length})
                </p>
              </div>
              <p className="text-[10px] text-content-faint">
                These sales have no physical copy — refund the buyer or source the card. Nothing here is auto-changed.
              </p>
              {filteredOversold.map((o) => (
                <div key={o.ebay_order_id} className="rounded-xl border border-red-500/40 bg-red-500/10 p-3">
                  <p className="text-[10px] font-medium uppercase tracking-wide text-red-400">
                    Paid — no copy to fulfill
                  </p>
                  <a
                    href={`https://www.ebay.com/sh/ord/details?orderid=${encodeURIComponent(o.ebay_order_id)}`}
                    target="_blank"
                    rel="noreferrer"
                    onClick={(e) => e.stopPropagation()}
                    className="group mt-0.5 inline-flex max-w-full items-center gap-1 truncate text-xs font-medium text-content-primary hover:underline"
                  >
                    {o.title || o.ebay_item_id}
                    <ExternalLink
                      size={10}
                      className="flex-shrink-0 opacity-0 transition-opacity group-hover:opacity-100"
                    />
                  </a>
                  <p className="mt-0.5 text-[10px] text-content-muted">
                    {o.ship_to_name || o.buyer_name}
                    {(o.ship_to_city || o.ship_to_state) &&
                      ` · ${[o.ship_to_city, o.ship_to_state].filter(Boolean).join(", ")}`}
                  </p>
                  <div className="mt-1 flex items-center gap-3 font-mono text-[10px] text-content-faint">
                    <span>Ordered {new Date(o.creation_date).toLocaleDateString()}</span>
                    {o.quantity > 1 && <span>qty {o.quantity}</span>}
                  </div>
                </div>
              ))}
              {activeTab === "all" && <div className="border-t border-border" />}
            </>
          )}

          {/* --- Orphan Reassignments --- */}
          {showOrphans &&
            filteredProposals.length > 0 &&
            filteredProposals.map((p, i) => (
              <div key={`r-${i}`} className="rounded-xl border border-border bg-inset p-3">
                <div className="flex items-start gap-3">
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div>
                      <p className="text-[10px] font-medium uppercase tracking-wide text-red-400">
                        Orphaned (ended on eBay)
                      </p>
                      <p className="text-content-secondary">
                        <EbayLink itemId={p.old_item_id} title={p.old_title || p.old_item_id} />
                      </p>
                      <p className="font-mono text-[10px] text-content-faint">
                        {p.available_rows} available row{p.available_rows !== 1 && "s"}
                      </p>
                    </div>
                    <div className="flex items-center gap-1.5 text-content-muted">
                      <ArrowDown size={12} />
                      <span className="text-[10px]">reassign to</span>
                    </div>
                    <div>
                      <p className="text-[10px] font-medium uppercase tracking-wide text-green-500">Active listing</p>
                      <p className="text-content-primary">
                        <EbayLink itemId={p.new_item_id} title={p.target_title || p.new_item_id} />
                      </p>
                      {(() => {
                        // predicted_ebay_qty is computed on the backend with the same
                        // dedupe rule as the actual relink (shared slots don't double
                        // count), so the preview can't drift from execution.
                        const unchanged = p.predicted_ebay_qty === p.target_ebay_qty;
                        return (
                          <p className="font-mono text-[10px] text-content-faint">
                            {unchanged
                              ? `eBay qty: ${p.target_ebay_qty} · unchanged (re-link)`
                              : `eBay qty: ${p.target_ebay_qty} → ${p.predicted_ebay_qty} · local stock differs`}
                          </p>
                        );
                      })()}
                    </div>
                  </div>
                  <span className="mt-1 flex-shrink-0 font-mono text-[10px] text-content-faint">
                    {Math.round(p.similarity * 100)}% match
                  </span>
                </div>
              </div>
            ))}

          {/* --- Unmatched Orphans --- */}
          {showOrphans && filteredUnmatched.length > 0 && (
            <>
              {filteredProposals.length > 0 && <div className="border-t border-border" />}
              <div className="flex items-center gap-2 pt-1">
                <AlertTriangle size={14} className="text-amber-500" />
                <p className="text-xs font-medium text-amber-500">
                  No matching active listing ({filteredUnmatched.length})
                </p>
              </div>
              {filteredUnmatched.map((u, i) => (
                <div key={`u-${i}`} className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3">
                  <div className="flex items-start gap-3">
                    <div className="min-w-0 flex-1 space-y-1">
                      <p className="text-[10px] font-medium uppercase tracking-wide text-red-400">
                        Orphaned (ended on eBay)
                      </p>
                      <p className="text-content-secondary">
                        <EbayLink itemId={u.ebay_item_id} title={u.title || u.ebay_item_id} />
                      </p>
                      <p className="font-mono text-[10px] text-content-faint">
                        {u.available_rows} available row{u.available_rows !== 1 && "s"} · no similar active listing
                      </p>
                    </div>
                    {devMode && (
                      <button
                        type="button"
                        onClick={() => onQueueRelist([u.ebay_item_id])}
                        disabled={repairAction !== "idle" || !u.db_row_ids?.length}
                        title="Add this ended listing to the fee-safe relist queue"
                        className="flex flex-shrink-0 items-center gap-1.5 rounded-lg border border-amber-500/40 px-2.5 py-1.5 text-xs font-medium text-amber-400 transition-colors hover:bg-amber-500/10 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {repairAction === "queueing-relist" ? (
                          <Loader2 size={12} className="animate-spin" />
                        ) : (
                          <RotateCcw size={12} />
                        )}
                        Queue relist
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </>
          )}

          {/* --- Available Quantity Mismatches --- */}
          {showQty && (filteredEbayUnder.length > 0 || filteredEbayOver.length > 0) && (
            <>
              {showOrphans && (filteredProposals.length > 0 || filteredUnmatched.length > 0) && (
                <div className="border-t border-border" />
              )}
              {activeTab === "all" && (
                <div className="flex items-center gap-2 pt-1">
                  <ArrowUpDown size={14} className="text-blue-500" />
                  <p className="text-xs font-medium text-blue-500">
                    Available Quantity Mismatches ({filteredEbayUnder.length + filteredEbayOver.length})
                  </p>
                </div>
              )}

              {/* Sub-tabs for qty direction */}
              {activeTab === "qty" && ebayUnder.length > 0 && ebayOver.length > 0 && (
                <div className="flex items-center gap-1.5 pb-1">
                  {[
                    {
                      key: "all" as QtySubTab,
                      label: "All",
                      count: filteredEbayUnder.length + filteredEbayOver.length,
                    },
                    { key: "under" as QtySubTab, label: "Fewer than local", count: filteredEbayUnder.length },
                    { key: "over" as QtySubTab, label: "More than local", count: filteredEbayOver.length },
                  ].map((t) => (
                    <button
                      key={t.key}
                      onClick={() => setQtySubTab(t.key)}
                      className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[10px] font-medium transition-colors ${
                        qtySubTab === t.key
                          ? "border border-border bg-elevated text-content-primary"
                          : "text-content-muted hover:text-content-secondary"
                      }`}
                    >
                      {t.label} <span className="font-mono text-content-faint">{t.count}</span>
                    </button>
                  ))}
                </div>
              )}

              {qtySubTab !== "over" && filteredEbayUnder.length > 0 && (
                <>
                  {(activeTab === "all" || qtySubTab === "all") && (
                    <p className="text-[10px] text-content-muted">
                      eBay shows fewer available than local — will revise eBay qty up
                    </p>
                  )}
                  {filteredEbayUnder.map((m) => (
                    <div key={m.ebay_item_id} className="rounded-xl border border-blue-500/30 bg-blue-500/5 p-3">
                      <p className="text-content-primary">
                        <EbayLink itemId={m.ebay_item_id} title={m.title || m.ebay_item_id} />
                      </p>
                      <div className="mt-1 flex items-center gap-3 font-mono text-[10px]">
                        <span className="text-content-muted">eBay: {m.ebay_available}</span>
                        <span className="text-blue-500">Local: {m.local_available}</span>
                        <span className="text-green-500">→ will set eBay to {m.local_available}</span>
                      </div>
                    </div>
                  ))}
                </>
              )}

              {qtySubTab !== "under" && filteredEbayOver.filter(isOverAutoFixable).length > 0 && (
                <>
                  {(activeTab === "all" || qtySubTab === "all") && (
                    <p className="mt-2 text-[10px] text-content-muted">
                      eBay shows more available than local — will revise eBay qty down
                    </p>
                  )}
                  {filteredEbayOver.filter(isOverAutoFixable).map((m) => (
                    <div key={m.ebay_item_id} className="rounded-xl border border-blue-500/30 bg-blue-500/5 p-3">
                      <p className="text-content-primary">
                        <EbayLink itemId={m.ebay_item_id} title={m.title || m.ebay_item_id} />
                      </p>
                      <div className="mt-1 flex items-center gap-3 font-mono text-[10px]">
                        <span className="text-content-muted">eBay: {m.ebay_available}</span>
                        <span className="text-blue-500">Local: {m.local_available}</span>
                        {m.local_available === 0 ? (
                          <span className="text-green-500">→ will end listing (out of stock)</span>
                        ) : (
                          <span className="text-green-500">→ will set eBay to {m.local_available}</span>
                        )}
                      </div>
                    </div>
                  ))}
                </>
              )}

              {qtySubTab !== "under" && filteredEbayOver.filter((m) => !isOverAutoFixable(m)).length > 0 && (
                <>
                  {(activeTab === "all" || qtySubTab === "all") && (
                    <p className="mt-2 text-[10px] text-content-muted">
                      eBay lists copies but you track none as available — not auto-fixed, review manually
                    </p>
                  )}
                  {filteredEbayOver
                    .filter((m) => !isOverAutoFixable(m))
                    .map((m) => (
                      <div key={m.ebay_item_id} className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3">
                        <div className="flex items-start justify-between gap-2">
                          <p className="min-w-0 text-content-primary">
                            <EbayLink itemId={m.ebay_item_id} title={m.title || m.ebay_item_id} />
                          </p>
                          {onEdit && (
                            <button
                              onClick={() => onEdit(m)}
                              className="inline-flex flex-shrink-0 rounded p-1.5 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
                              title="Edit listing"
                            >
                              <Pencil size={14} />
                            </button>
                          )}
                        </div>
                        <div className="mt-1 flex items-center gap-3 font-mono text-[10px]">
                          <span className="text-amber-500">eBay: {m.ebay_available}</span>
                          <span className="text-content-muted">Local: {m.local_available}</span>
                          <span className="text-amber-500">+{m.gap} on eBay</span>
                        </div>
                      </div>
                    ))}
                </>
              )}
            </>
          )}

          {/* --- False Ended (ended in DB but listing still active) --- */}
          {showFalseEnded && filteredFalseEnded.length > 0 && (
            <>
              {activeTab === "all" &&
                ((showOrphans && (filteredProposals.length > 0 || filteredUnmatched.length > 0)) ||
                  (showQty && (filteredEbayUnder.length > 0 || filteredEbayOver.length > 0))) && (
                  <div className="border-t border-border" />
                )}
              {activeTab === "all" && (
                <div className="flex items-center gap-2 pt-1">
                  <AlertTriangle size={14} className="text-purple-400" />
                  <p className="text-xs font-medium text-purple-400">
                    False Ended — marked ended locally but still active on eBay ({filteredFalseEnded.length})
                  </p>
                </div>
              )}
              {filteredFalseEnded.map((fe) => (
                <div key={fe.ebay_item_id} className="rounded-xl border border-purple-500/30 bg-purple-500/5 p-3">
                  <p className="text-content-primary">
                    <EbayLink itemId={fe.ebay_item_id} title={fe.title || fe.ebay_item_id} />
                  </p>
                  <div className="mt-1 flex items-center gap-3 font-mono text-[10px]">
                    <span className="text-purple-400">
                      {fe.ended_rows} ended row{fe.ended_rows !== 1 && "s"}
                    </span>
                    <span className="text-green-500">→ will restore to available/sold</span>
                  </div>
                </div>
              ))}
            </>
          )}

          {/* --- Duplicate Slots (one physical slot tracked under 2+ listings) --- */}
          {showDuplicateSlots && filteredDuplicateSlots.length > 0 && (
            <>
              {activeTab === "all" && <div className="border-t border-border" />}
              <div className="flex items-center gap-2 pt-1">
                <AlertTriangle size={14} className="text-amber-500" />
                <p className="text-xs font-medium text-amber-500">
                  Duplicate slots — same storage location on more than one listing ({filteredDuplicateSlots.length})
                </p>
              </div>
              <p className="text-[10px] text-content-faint">
                A slot holds one physical card. Review these and re-label or clear the wrong row — they aren&apos;t
                auto-fixed.
              </p>
              {filteredDuplicateSlots.map((d) => (
                <div key={d.storage_location} className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3">
                  <p className="font-mono text-[11px] font-medium text-amber-400">{d.storage_location}</p>
                  <div className="mt-1.5 space-y-1">
                    {d.rows.map((r) => (
                      <div key={r.id} className="flex items-center gap-2">
                        <Package size={11} className="flex-shrink-0 text-content-faint" />
                        <EbayLink itemId={r.ebay_item_id} title={r.title || r.card_name || r.ebay_item_id} />
                        {r.finish && <span className="font-mono text-[10px] text-content-faint">{r.finish}</span>}
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </>
          )}

          {/* --- Mixed cards (one listing selling two different printings) --- */}
          {showMixedIdentity && filteredMixedIdentity.length > 0 && (
            <>
              {activeTab === "all" && <div className="border-t border-border" />}
              <div className="flex items-center gap-2 pt-1">
                <AlertTriangle size={14} className="text-orange-400" />
                <p className="text-xs font-medium text-orange-400">
                  Mixed cards — one listing, more than one printing ({filteredMixedIdentity.length})
                </p>
              </div>
              <p className="text-[10px] text-content-faint">
                The slots on these listings advertise different finishes or card numbers, so which copy ships is a coin
                flip. Splitting one off means creating a new eBay listing — do it from the slot&apos;s row in Inventory.
              </p>
              {filteredMixedIdentity.map((m) => (
                <div key={m.ebay_item_id} className="rounded-xl border border-orange-400/30 bg-orange-400/5 p-3">
                  <EbayLink itemId={m.ebay_item_id} title={m.title || m.ebay_item_id} />
                  <div className="mt-1.5 space-y-1">
                    {m.variants.map((v) => (
                      <div key={`${v.finish}-${v.card_number}`} className="flex items-start gap-2">
                        <Package size={11} className="mt-0.5 flex-shrink-0 text-content-faint" />
                        <div className="min-w-0">
                          <span className="font-mono text-[10px] text-orange-300">
                            {v.finish || "unknown finish"}
                            {v.card_number && ` · #${v.card_number}`}
                          </span>
                          <span className="ml-2 font-mono text-[10px] text-content-faint">
                            {v.rows.map((r) => r.storage_location).join(", ")}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </>
          )}

          {/* --- Sync gaps: our cache lost them, eBay says they're live --- */}
          {activeTab === "all" && syncGaps.length > 0 && (
            <>
              <div className="border-t border-border" />
              <div className="rounded-xl border border-border bg-elevated/40 p-3">
                <p className="text-[11px] text-content-secondary">
                  {syncGaps.length} listing{syncGaps.length !== 1 && "s"} missing from the eBay cache but still Active
                  on eBay.
                </p>
                <p className="mt-1 text-[10px] text-content-faint">
                  Not orphans — the last sync lost them. They are excluded from every repair here and will be
                  re-admitted by the next sync.
                </p>
              </div>
            </>
          )}

          {/* Empty state */}
          {(() => {
            const visibleOversold = showOversold ? filteredOversold.length : 0;
            const visibleOrphans = showOrphans ? filteredProposals.length + filteredUnmatched.length : 0;
            const visibleQty = showQty ? filteredEbayUnder.length + filteredEbayOver.length : 0;
            const visibleFalseEnded = showFalseEnded ? filteredFalseEnded.length : 0;
            const visibleDup = showDuplicateSlots ? filteredDuplicateSlots.length : 0;
            const visibleMixed = showMixedIdentity ? filteredMixedIdentity.length : 0;
            if (visibleOversold + visibleOrphans + visibleQty + visibleFalseEnded + visibleDup + visibleMixed === 0) {
              return (
                <div className="flex items-center justify-center py-8 text-xs text-content-faint">
                  {q ? "No matches for this search" : "No items in this category"}
                </div>
              );
            }
            return null;
          })()}
        </div>

        {/* Footer */}
        {(() => {
          const fixableQty = ebayUnder.length + ebayOverFixable.length;
          const visibleFixable =
            (showOrphans ? repairPreview.length : 0) +
            (showQty ? fixableQty : 0) +
            (showFalseEnded ? falseEnded.length : 0);
          const queueableIds =
            devMode && showOrphans
              ? [
                  ...repairPreview.map((proposal) => proposal.old_item_id),
                  ...unmatchedOrphans.map((orphan) => orphan.ebay_item_id),
                ]
              : [];
          const visibleTypes: string[] = [];
          if (showOrphans && repairPreview.length > 0) visibleTypes.push("orphans");
          if (showQty && fixableQty > 0) visibleTypes.push("qty");
          if (showFalseEnded && falseEnded.length > 0) visibleTypes.push("false_ended");
          return (
            <div className="flex items-center justify-end gap-3 border-t border-border px-5 py-4">
              <button
                onClick={onClose}
                disabled={repairAction !== "idle"}
                className="rounded-lg border border-border px-4 py-2 text-sm font-medium text-content-secondary transition-colors hover:bg-elevated disabled:cursor-not-allowed disabled:opacity-60"
              >
                Cancel
              </button>
              {queueableIds.length > 0 && (
                <button
                  onClick={() => onQueueRelist(queueableIds)}
                  disabled={repairAction !== "idle"}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-accent/40 px-4 py-2 text-sm font-medium text-accent transition-colors hover:bg-accent/10 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {repairAction === "queueing-relist" ? (
                    <Loader2 size={14} className="animate-spin" />
                  ) : (
                    <RotateCcw size={14} />
                  )}
                  {repairAction === "queueing-relist"
                    ? "Queueing..."
                    : `Queue for safe relist (${queueableIds.length})`}
                </button>
              )}
              {visibleFixable > 0 && (
                <button
                  onClick={() => onConfirm(visibleTypes)}
                  disabled={repairAction !== "idle"}
                  className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors disabled:cursor-not-allowed disabled:opacity-60"
                  style={{ backgroundColor: "#0064D2" }}
                >
                  {repairAction === "confirming" ? (
                    <Loader2 size={14} className="animate-spin" />
                  ) : (
                    <Package size={14} />
                  )}
                  {repairAction === "confirming" ? "Repairing..." : `Confirm & Repair (${visibleFixable})`}
                </button>
              )}
            </div>
          );
        })()}
      </>
    </Modal>
  );
}
