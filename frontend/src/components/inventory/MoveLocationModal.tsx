import { ZoomThumb } from "@/components/review/ZoomThumb";
import { Modal } from "@/components/ui/Modal";
import Select, { type SelectOption } from "@/components/ui/Select";
import { bulkMoveLocations, createListingFromLocations, getInventoryCache, previewNewListing } from "@/lib/api";
import type { BulkMoveResponse, CreateListingResponse, NewListingPreview } from "@/lib/api/inventory";
import { codeField, scoreQuery, textField } from "@/lib/fuzzySearch";
import type { InventoryCacheItem, InventoryListing } from "@/types";
import { CONDITIONS, displayName } from "@/types";
import { AlertTriangle, ArrowLeft, ArrowRight, Check, Loader2, Plus, Search, X } from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";

interface MoveLocationModalProps {
  selectedLocationIds: Set<number>;
  listings: InventoryListing[];
  onClose: () => void;
  onComplete: (result: BulkMoveResponse) => void;
  onCreateComplete: (result: CreateListingResponse) => void;
}

const CONDITION_OPTIONS: SelectOption[] = CONDITIONS.map((c) => ({ label: c.label, value: c.label }));

export function MoveLocationModal({
  selectedLocationIds,
  listings,
  onClose,
  onComplete,
  onCreateComplete,
}: MoveLocationModalProps) {
  const selectedLocations = useMemo(() => {
    const locs: {
      id: number;
      storage_location: string;
      listingTitle: string;
      sourceItemId: string | null;
      cardName: string;
    }[] = [];
    for (const listing of listings) {
      for (const loc of listing.locations) {
        if (selectedLocationIds.has(loc.id)) {
          locs.push({
            id: loc.id,
            storage_location: loc.storage_location,
            listingTitle: listing.title ?? listing.card_name,
            sourceItemId: listing.ebay_item_id,
            cardName: listing.card_name,
          });
        }
      }
    }
    return locs;
  }, [listings, selectedLocationIds]);

  const sourceItemIds = useMemo(
    () => new Set(selectedLocations.map((l) => l.sourceItemId).filter(Boolean)),
    [selectedLocations]
  );

  const locationIds = useMemo(() => [...selectedLocationIds], [selectedLocationIds]);

  // --- Shared / view state ---
  const [view, setView] = useState<"move" | "create">("move");

  // --- Move-view state ---
  const [cacheItems, setCacheItems] = useState<InventoryCacheItem[]>([]);
  const [loadingCache, setLoadingCache] = useState(true);
  const [search, setSearch] = useState(() => selectedLocations[0]?.cardName ?? "");
  const [selectedTarget, setSelectedTarget] = useState<string | null>(null);
  const [moving, setMoving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // --- Create-view state ---
  const [preview, setPreview] = useState<NewListingPreview | null>(null);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [finish, setFinish] = useState("");
  const [condition, setCondition] = useState("");
  const [price, setPrice] = useState("");
  const [priceTouched, setPriceTouched] = useState(false);
  const [creating, setCreating] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [existingDismissed, setExistingDismissed] = useState(false);

  useEffect(() => {
    getInventoryCache(true)
      .then((resp) => setCacheItems(resp.items ?? []))
      .catch(() => setError("Failed to load listings"))
      .finally(() => setLoadingCache(false));
  }, []);

  const filteredTargets = useMemo(() => {
    const candidates = cacheItems.filter((item) => !sourceItemIds.has(item.item_id));
    const q = search.trim();
    if (!q) return candidates.slice(0, 100);
    // Rank by relevance so the best matches survive the 100-item cap.
    return candidates
      .map((item) => ({
        item,
        score: scoreQuery(q, [textField(item.title), codeField(item.item_id), codeField(item.sku)]),
      }))
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score)
      .slice(0, 100)
      .map((x) => x.item);
  }, [cacheItems, search, sourceItemIds]);

  const loadPreview = async (overrides?: { finish?: string; condition?: string }) => {
    setLoadingPreview(true);
    setPreviewError(null);
    setExistingDismissed(false);
    try {
      const p = await previewNewListing(locationIds, overrides);
      setPreview(p);
      setFinish(p.finish);
      setCondition(p.condition);
      if (!priceTouched) {
        setPrice(p.price != null ? String(p.price) : "");
      }
    } catch (e) {
      setPreviewError(e instanceof Error ? e.message : "Failed to load preview");
    } finally {
      setLoadingPreview(false);
    }
  };

  const enterCreateView = () => {
    setView("create");
    setConfirming(false);
    if (!preview) loadPreview();
  };

  const handleFinishChange = (val: string | null) => {
    if (!val) return;
    setFinish(val);
    loadPreview({ finish: val, condition });
  };

  const handleConditionChange = (val: string | null) => {
    if (!val) return;
    setCondition(val);
    loadPreview({ finish, condition: val });
  };

  const handleMove = async () => {
    if (!selectedTarget) return;
    setMoving(true);
    setError(null);
    try {
      const result = await bulkMoveLocations(locationIds, selectedTarget);
      onComplete(result);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Move failed");
    } finally {
      setMoving(false);
    }
  };

  const handleCreate = async () => {
    const priceNum = parseFloat(price);
    if (!finish || !condition || !(priceNum > 0)) return;
    setCreating(true);
    setPreviewError(null);
    try {
      const result = await createListingFromLocations({
        location_ids: locationIds,
        finish,
        condition,
        price: priceNum,
      });
      onCreateComplete(result);
    } catch (e) {
      setPreviewError(e instanceof Error ? e.message : "Create failed");
      setConfirming(false);
    } finally {
      setCreating(false);
    }
  };

  const switchToMoveWithTarget = (itemId: string) => {
    setSelectedTarget(itemId);
    // Search by the resolved card name so the matching listing surfaces in the list.
    setSearch(preview?.card ? displayName(preview.card) : (selectedLocations[0]?.cardName ?? ""));
    setConfirming(false);
    setView("move");
  };

  const count = selectedLocationIds.size;
  const exactMatch = preview?.existing?.exact_match ?? null;
  const hasBlockingExactMatch = !!exactMatch && !exactMatch.is_source && !existingDismissed;
  const priceNum = parseFloat(price);
  const priceValid = price.trim() !== "" && !Number.isNaN(priceNum) && priceNum > 0;
  const priceRequired = preview != null && preview.price == null;
  const canCreate =
    !!preview?.resolved &&
    !loadingPreview &&
    !creating &&
    priceValid &&
    !!finish &&
    !!condition &&
    !hasBlockingExactMatch;

  const finishOptions: SelectOption[] = (preview?.finish_options ?? []).map((f) => ({ label: f, value: f }));

  const headerTitle =
    view === "move"
      ? `Move ${count} location${count !== 1 ? "s" : ""} to another listing`
      : `Create new listing for ${count} cop${count !== 1 ? "ies" : "y"}`;

  function renderCreateBody(): ReactNode {
    if (loadingPreview && !preview) {
      return (
        <div className="flex items-center justify-center py-12">
          <Loader2 size={20} className="animate-spin text-content-muted" />
        </div>
      );
    }
    if (previewError && !preview) {
      return <p className="py-12 text-center text-sm text-red-400">{previewError}</p>;
    }
    if (!preview) {
      return <p className="py-12 text-center text-sm text-content-muted">Preparing new listing…</p>;
    }

    const card = preview.card;
    const scanLocation = selectedLocations[0]?.storage_location;
    const identityParts = card
      ? [displayName(card), card.set_name, card.number ? `#${card.number}` : null, preview.language].filter(Boolean)
      : [];
    // Show the photo the listing will actually carry, not whatever the slot scanned —
    // a legacy sub-500px scan is skipped in favour of the existing listing picture.
    const listingImage =
      preview.image_candidates[0] ??
      (scanLocation ? `/api/inventory/scan-preview?location=${encodeURIComponent(scanLocation)}` : null);
    const isStockArt = preview.image_source === "catalog";

    return (
      <div className="space-y-4">
        {/* Identity */}
        <div className="flex items-start gap-3">
          {listingImage && (
            <div className="relative flex-shrink-0">
              <ZoomThumb
                src={listingImage}
                hoverSrc={card?.image_url_large}
                alt={card ? displayName(card) : "Listing photo"}
                sizeClass="h-20 w-14"
                cardId={card?.id}
              />
              {isStockArt && (
                <span className="absolute inset-x-0 bottom-0 rounded-b bg-amber-500/90 px-1 py-px text-center text-[9px] font-semibold text-black">
                  Stock art
                </span>
              )}
            </div>
          )}
          <div className="min-w-0 flex-1">
            {card ? (
              <>
                <p className="text-sm font-semibold text-content-primary">{identityParts.join(" · ")}</p>
                <p className="mt-0.5 text-[11px] text-content-faint">
                  Resolved from {preview.resolution_source === "scan" ? "card scan" : "listing identity"}
                </p>
              </>
            ) : (
              <p className="text-sm font-medium text-content-secondary">
                Could not identify this card — cannot create a listing.
              </p>
            )}
          </div>
        </div>

        {/* Warnings */}
        {preview.warnings.length > 0 && (
          <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2">
            <ul className="space-y-1">
              {preview.warnings.map((w, i) => (
                <li key={i} className="flex items-start gap-1.5 text-xs text-amber-400">
                  <AlertTriangle size={12} className="mt-0.5 flex-shrink-0" />
                  <span>{w}</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {/* Non-source exact-match banner */}
        {!!exactMatch && !exactMatch.is_source && (
          <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2.5">
            <p className="text-xs font-medium text-amber-300">
              A matching listing already exists — move there instead.
            </p>
            <p className="mt-0.5 truncate font-mono text-[11px] text-amber-400/80">
              {exactMatch.ebay_item_id}
              {exactMatch.price != null && <> · ${exactMatch.price.toFixed(2)}</>} · qty {exactMatch.quantity}
            </p>
            <div className="mt-2 flex items-center gap-2">
              <button
                onClick={() => switchToMoveWithTarget(exactMatch.ebay_item_id)}
                className="inline-flex items-center gap-1 rounded-md bg-amber-500/20 px-2.5 py-1 text-[11px] font-medium text-amber-200 transition-colors hover:bg-amber-500/30"
              >
                <ArrowRight size={12} />
                Move there instead
              </button>
              {!existingDismissed && (
                <button
                  onClick={() => setExistingDismissed(true)}
                  className="rounded-md px-2.5 py-1 text-[11px] font-medium text-content-muted transition-colors hover:text-content-secondary"
                >
                  Create anyway
                </button>
              )}
            </div>
          </div>
        )}

        {/* Related listings note */}
        {preview.existing.related.length > 0 && (
          <p className="text-[11px] text-content-faint">
            {preview.existing.related.length} related listing{preview.existing.related.length !== 1 ? "s" : ""} for this
            card already exist.
          </p>
        )}

        {/* Finish + Condition */}
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-content-muted">Finish</label>
            <Select
              options={finishOptions}
              value={finish || null}
              onChange={handleFinishChange}
              isSearchable={false}
              isDisabled={finishOptions.length === 0 || loadingPreview}
              compact
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-content-muted">Condition</label>
            <Select
              options={CONDITION_OPTIONS}
              value={condition || null}
              onChange={handleConditionChange}
              isSearchable={false}
              isDisabled={loadingPreview}
              compact
            />
          </div>
        </div>

        {/* Price */}
        <div>
          <label className="mb-1 block text-xs font-medium text-content-muted">
            Price {priceRequired && <span className="text-red-400">(required — no market price)</span>}
          </label>
          <div className="relative w-40">
            <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-sm text-content-faint">
              $
            </span>
            <input
              type="number"
              step="0.01"
              min="0"
              value={price}
              onChange={(e) => {
                setPrice(e.target.value);
                setPriceTouched(true);
              }}
              placeholder={preview.price != null ? preview.price.toFixed(2) : "0.00"}
              className="input-field w-full pl-7 text-sm"
            />
          </div>
        </div>

        {/* Live title preview */}
        <div>
          <label className="mb-1 block text-xs font-medium text-content-muted">Listing title</label>
          <div className="flex items-center gap-2 rounded-lg border border-border bg-elevated/50 px-3 py-2">
            {loadingPreview && <Loader2 size={12} className="flex-shrink-0 animate-spin text-content-muted" />}
            <p className="text-sm text-content-primary">{preview.title || "—"}</p>
          </div>
        </div>

        {/* Inline create error */}
        {previewError && preview && <p className="text-xs text-red-400">{previewError}</p>}
      </div>
    );
  }

  // --- Body ---
  let body: ReactNode;
  if (view === "move") {
    body = (
      <>
        {/* Target search */}
        <div className="border-b border-border px-5 py-3">
          <div className="relative">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-content-faint" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              onFocus={(e) => e.target.select()}
              placeholder="Search target listing by title, SKU, or item ID..."
              className="input-field w-full pl-9 text-sm"
              autoFocus
            />
          </div>
        </div>

        {/* Target listing list */}
        <div className="min-h-0 flex-1 overflow-y-auto px-2 py-2">
          {loadingCache ? (
            <div className="flex items-center justify-center py-12">
              <Loader2 size={20} className="animate-spin text-content-muted" />
            </div>
          ) : filteredTargets.length === 0 ? (
            <div className="flex flex-col items-center gap-3 py-12 text-center">
              <p className="text-sm text-content-muted">
                {search ? "No listings match your search" : "No available target listings"}
              </p>
              <button
                onClick={enterCreateView}
                className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-elevated px-3 py-2 text-xs font-medium text-content-secondary transition-colors hover:border-accent hover:text-content-primary"
              >
                <Plus size={13} />
                No listings match — create a new listing for this card
              </button>
            </div>
          ) : (
            <div className="space-y-0.5">
              {filteredTargets.map((item) => {
                const isSelected = selectedTarget === item.item_id;
                return (
                  <button
                    key={item.item_id}
                    onClick={() => setSelectedTarget(isSelected ? null : item.item_id)}
                    className={`flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left transition-colors ${
                      isSelected ? "bg-accent/15 ring-1 ring-accent/40" : "hover:bg-elevated"
                    }`}
                  >
                    {item.image_url ? (
                      <img src={item.image_url} alt="" className="h-10 w-8 flex-shrink-0 rounded object-cover" />
                    ) : (
                      <div className="h-10 w-8 flex-shrink-0 rounded bg-elevated" />
                    )}
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-medium text-content-primary">{item.title}</p>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <p className="font-mono text-[11px] text-content-faint">
                          {item.item_id} &middot; qty {item.quantity}
                          {item.price != null && <> &middot; ${item.price.toFixed(2)}</>}
                        </p>
                        {item.resolved_condition && (
                          <span className="rounded bg-elevated px-1.5 py-0.5 text-[10px] font-medium text-content-muted">
                            {item.resolved_condition}
                          </span>
                        )}
                        {item.aspects?.Finish && (
                          <span className="rounded bg-elevated px-1.5 py-0.5 text-[10px] font-medium text-content-muted">
                            {item.aspects.Finish}
                          </span>
                        )}
                      </div>
                    </div>
                    {isSelected && <Check size={16} className="flex-shrink-0 text-accent" />}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </>
    );
  } else {
    body = <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">{renderCreateBody()}</div>;
  }

  // --- Footer ---
  let footer: ReactNode;
  if (view === "move") {
    footer = (
      <div className="flex items-center justify-between gap-2 border-t border-border px-5 py-3">
        <button
          onClick={enterCreateView}
          className="inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-medium text-content-secondary transition-colors hover:bg-elevated"
        >
          <Plus size={14} />
          Create New Listing…
        </button>
        <div className="flex items-center gap-2">
          <button
            onClick={onClose}
            className="rounded-lg px-4 py-2 text-sm font-medium text-content-secondary transition-colors hover:bg-elevated"
          >
            Cancel
          </button>
          <button
            onClick={handleMove}
            disabled={!selectedTarget || moving}
            className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors disabled:opacity-50"
            style={{ backgroundColor: "#0064D2" }}
          >
            {moving ? <Loader2 size={14} className="animate-spin" /> : <ArrowRight size={14} />}
            {moving ? "Moving..." : "Move Locations"}
          </button>
        </div>
      </div>
    );
  } else if (confirming) {
    footer = (
      <div className="flex items-center justify-between gap-2 border-t border-border px-5 py-3">
        <p className="text-sm text-content-secondary">
          Lists on eBay for <span className="font-semibold text-content-primary">${priceNum.toFixed(2)}</span> — Create?
        </p>
        <div className="flex items-center gap-2">
          <button
            onClick={() => setConfirming(false)}
            disabled={creating}
            className="rounded-lg px-4 py-2 text-sm font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            onClick={handleCreate}
            disabled={creating}
            className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors disabled:opacity-50"
            style={{ backgroundColor: "#0064D2" }}
          >
            {creating ? <Loader2 size={14} className="animate-spin" /> : <Check size={14} />}
            {creating ? "Creating..." : "Confirm & Create"}
          </button>
        </div>
      </div>
    );
  } else {
    footer = (
      <div className="flex items-center justify-between gap-2 border-t border-border px-5 py-3">
        <button
          onClick={() => setView("move")}
          className="inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-medium text-content-secondary transition-colors hover:bg-elevated"
        >
          <ArrowLeft size={14} />
          Back to move
        </button>
        <div className="flex items-center gap-2">
          <button
            onClick={onClose}
            className="rounded-lg px-4 py-2 text-sm font-medium text-content-secondary transition-colors hover:bg-elevated"
          >
            Cancel
          </button>
          <button
            onClick={() => setConfirming(true)}
            disabled={!canCreate}
            className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors disabled:opacity-50"
            style={{ backgroundColor: "#0064D2" }}
          >
            <Plus size={14} />
            Create New Listing
          </button>
        </div>
      </div>
    );
  }

  return (
    <Modal
      onClose={onClose}
      panelClassName="flex max-h-[85dvh] w-full max-w-2xl flex-col rounded-xl border border-border bg-surface shadow-2xl"
    >
      <>
        {/* Header */}
        <div className="flex items-center justify-between border-b border-border px-5 py-4">
          <h3 className="text-base font-semibold text-content-primary">{headerTitle}</h3>
          <button
            onClick={onClose}
            className="rounded p-1 text-content-muted transition-colors hover:text-content-secondary"
          >
            <X size={16} />
          </button>
        </div>

        {/* Selected locations summary */}
        <div className="border-b border-border bg-elevated/50 px-5 py-3">
          <p className="mb-1.5 text-xs font-medium text-content-muted">
            {view === "move" ? "Moving from:" : "Copies:"}
          </p>
          <div className="flex max-h-20 flex-wrap gap-1.5 overflow-y-auto">
            {selectedLocations.map((loc) => (
              <span
                key={loc.id}
                className="inline-flex items-center gap-1 rounded-md bg-accent/10 px-2 py-0.5 text-[11px] font-medium text-accent"
              >
                {loc.storage_location}
              </span>
            ))}
          </div>
        </div>

        {body}

        {/* Move-view error */}
        {view === "move" && error && (
          <div className="border-t border-red-500/20 bg-red-500/10 px-5 py-2">
            <p className="text-xs text-red-400">{error}</p>
          </div>
        )}

        {footer}
      </>
    </Modal>
  );
}
