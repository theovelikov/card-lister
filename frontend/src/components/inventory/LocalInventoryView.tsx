import { useEditListing } from "@/hooks/useEditListing";
import { useListSort } from "@/hooks/useListSort";
import { useLocalInventoryEditing } from "@/hooks/useLocalInventoryEditing";
import { useLocalInventoryRepair } from "@/hooks/useLocalInventoryRepair";
import { useLocalInventorySelection } from "@/hooks/useLocalInventorySelection";
import { useToast } from "@/hooks/useToast";
import { getInventoryScanLocations, getInventoryStats, getListingImages, getLocalInventory } from "@/lib/api";
import { codeField, matchesQuery, textField } from "@/lib/fuzzySearch";
import type { InventoryListing, InventoryStats, LocalFilter, LocalSortKey } from "@/types";
import { Download, Loader2, Package, Upload } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { EditListingModal } from "./EditListingModal";
import { InventoryStatsBar } from "./InventoryStatsBar";
import { InventoryTable } from "./InventoryTable";
import { InventoryToolbar } from "./InventoryToolbar";
import { LocationInventoryTable, type LocationRow } from "./LocationInventoryTable";
import { MoveLocationModal } from "./MoveLocationModal";
import { MoveToTcgplayerModal } from "./MoveToTcgplayerModal";
import { PendingMovesPanel } from "./PendingMovesPanel";
import { RepairAuditBanner } from "./RepairAuditBanner";
import { RepairPreviewModal } from "./RepairPreviewModal";
import { RepairResultBanner } from "./RepairResultBanner";
import { Toast } from "./Toast";

/**
 * Last-loaded inventory, kept in memory only.
 *
 * This used to be a sessionStorage cache. The payload is ~7.6 MB, which is
 * past Safari's ~5 MB quota, so every write threw and every read came back
 * empty — the cache never once worked, and we paid a multi-hundred-millisecond
 * JSON.stringify of 7.6 MB on every load for it. A module-level object gives
 * the same "don't flash an empty table on remount" benefit for free.
 *
 * It is only ever used as the initial paint; loadData() still refetches on
 * mount, so nothing here can serve stale inventory.
 */
let lastLoaded: { listings: InventoryListing[]; stats: InventoryStats | null } | null = null;
let scanLocations: Set<string> | null = null;

function addScanAvailability(listings: InventoryListing[], locations: Set<string>): InventoryListing[] {
  return listings.map((listing) => ({
    ...listing,
    locations: listing.locations.map((loc) => ({
      ...loc,
      has_scan: locations.has(loc.storage_location),
    })),
  }));
}

export function LocalInventoryView({ visible = true }: { visible?: boolean }) {
  const cached = lastLoaded;
  const [listings, setListings] = useState<InventoryListing[]>(cached?.listings ?? []);
  const [stats, setStats] = useState<InventoryStats | null>(cached?.stats ?? null);
  const [loading, setLoading] = useState(!cached);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<LocalFilter>("available");
  const [storageGroups_selected, setStorageGroupsSelected] = useState<string[]>([]);
  const [supertypeFilter, setSupertypeFilter] = useState<string | null>(null);
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());
  const { sortKey, sortDir, setSortKey, setSortDir, handleSort } = useListSort<LocalSortKey>("title");
  const [viewMode, setViewMode] = useState<"card" | "location">("card");
  const [locationSortDir, setLocationSortDir] = useState<"asc" | "desc">("asc");
  const localScrollRef = useRef<HTMLDivElement>(null);
  const locationScrollRef = useRef<HTMLDivElement>(null);
  const [moveToTcgOpen, setMoveToTcgOpen] = useState(false);
  const [pendingMovesKey, setPendingMovesKey] = useState(0);

  const { toast, showToast } = useToast();

  const loadData = useCallback(async () => {
    try {
      const [inv, st] = await Promise.all([getLocalInventory(), getInventoryStats()]);
      const loadedListings = scanLocations ? addScanAvailability(inv.listings, scanLocations) : inv.listings;
      setListings(loadedListings);
      setStats(st);
      lastLoaded = { listings: loadedListings, stats: st };
    } catch {
      if (!lastLoaded) {
        setListings([]);
        setStats(null);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  useEffect(() => {
    if (loading) return;
    let cancelled = false;

    const loadScanAvailability = async () => {
      try {
        const locations = scanLocations ?? new Set(await getInventoryScanLocations());
        scanLocations = locations;
        if (cancelled) return;
        setListings((current) => {
          const enriched = addScanAvailability(current, locations);
          if (lastLoaded) lastLoaded = { ...lastLoaded, listings: enriched };
          return enriched;
        });
      } catch {
        // Scan thumbnails are optional; inventory remains fully usable.
      }
    };

    void loadScanAvailability();
    return () => {
      cancelled = true;
    };
  }, [loading]);

  const mountedRef = useRef(false);
  useEffect(() => {
    if (!mountedRef.current) {
      mountedRef.current = true;
      return;
    }
    if (visible) loadData();
  }, [visible, loadData]);

  // --- Extracted hooks ---

  const { startEditing, modalProps } = useLocalInventoryEditing({
    showToast,
    setListings,
  });

  const repair = useLocalInventoryRepair({
    showToast,
    onDataChanged: loadData,
  });

  // Dedicated edit hook for the repair modal. Reopen the persisted audit after
  // saving so the modal stays available without starting an eBay scan.
  const repairEdit = useEditListing({
    showToast,
    onSaved: () => {
      repair.handleRepairPreview();
    },
  });

  const selection = useLocalInventorySelection({
    showToast,
    setListings,
    loadData,
  });

  // --- Derived data ---

  const toggleExpand = (itemId: string) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(itemId)) next.delete(itemId);
      else next.add(itemId);
      return next;
    });
  };

  const storageGroups = useMemo(() => {
    const groupCounts = new Map<string, number>();
    const inc = (g: string) => groupCounts.set(g, (groupCounts.get(g) ?? 0) + 1);

    for (const l of listings) {
      for (const loc of l.locations) {
        const s = loc.storage_location;
        const m1 = s.match(/^(.+)-\s*\d+$/);
        if (m1) {
          inc(m1[1].trimEnd());
          continue;
        }
        const m2 = s.match(/^(.+?)\s+-\s+\S+$/);
        if (m2) {
          inc(m2[1].trimEnd());
          continue;
        }
        const m3 = s.match(/^([a-zA-Z]+)\d+$/);
        if (m3) {
          inc(m3[1]);
          continue;
        }
        inc(s);
      }
    }
    return [...groupCounts.entries()]
      .filter(([, count]) => count >= 2)
      .map(([g]) => g)
      .sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  }, [listings]);

  const filtered = useMemo(() => {
    let result = listings;

    if (filter === "available") {
      result = result.filter((l) => l.available_count > 0);
    } else if (filter === "sold") {
      result = result.filter((l) => l.sold_count > 0);
    } else if (filter === "shipped") {
      result = result.filter((l) => l.shipped_count > 0);
    } else if (filter === "ended") {
      result = result.filter((l) => l.locations.some((loc) => loc.status === "ended"));
    }

    if (supertypeFilter) {
      result = result.filter((l) => l.supertype === supertypeFilter);
    }

    if (storageGroups_selected.length > 0) {
      const matchesGroup = (s: string) =>
        storageGroups_selected.some(
          (g) => s === g || s.startsWith(g + "-") || s.startsWith(g + " -") || s.startsWith(g + " ")
        );
      result = result
        .map((l) => ({ ...l, locations: l.locations.filter((loc) => matchesGroup(loc.storage_location)) }))
        .filter((l) => l.locations.length > 0);
    }

    if (search) {
      result = result.filter((l) =>
        matchesQuery(search, [
          textField(l.title),
          textField(l.card_name),
          textField(l.set_name),
          codeField(l.ebay_item_id),
          codeField(l.sku),
          ...l.locations.map((loc) => textField(loc.storage_location)),
        ])
      );
    }
    if (sortKey) {
      const dir = sortDir === "asc" ? 1 : -1;
      result = [...result].sort((a, b) => {
        switch (sortKey) {
          case "title":
            return dir * (a.title ?? "").localeCompare(b.title ?? "");
          case "price":
            return dir * ((a.price ?? 0) - (b.price ?? 0));
          case "available":
            return dir * (a.available_count - b.available_count);
          case "sold":
            return dir * (a.sold_count - b.sold_count);
          case "shipped":
            return dir * (a.shipped_count - b.shipped_count);
          case "sold_at":
            return dir * (a.sold_at ?? "").localeCompare(b.sold_at ?? "");
          default:
            return 0;
        }
      });
    }
    return result;
  }, [listings, search, filter, supertypeFilter, storageGroups_selected, sortKey, sortDir]);

  // Flat one-row-per-slot rows for the "By Location" view. Each physical slot
  // becomes its own row so a card stored in two locations appears twice — once
  // in each box's sequence — and gaps in the slot numbers show as visible jumps.
  const locationRows = useMemo<LocationRow[]>(() => {
    if (viewMode !== "location") return [];

    const matchesGroup = (s: string) =>
      storageGroups_selected.length === 0 ||
      storageGroups_selected.some(
        (g) => s === g || s.startsWith(g + "-") || s.startsWith(g + " -") || s.startsWith(g + " ")
      );

    const statusOk = (status: string) => {
      if (filter === "all") return true;
      return status === filter;
    };

    const rows: LocationRow[] = [];
    for (const listing of listings) {
      if (supertypeFilter && listing.supertype !== supertypeFilter) continue;
      for (const loc of listing.locations) {
        if (!matchesGroup(loc.storage_location)) continue;
        if (!statusOk(loc.status)) continue;
        if (
          search &&
          !matchesQuery(search, [
            textField(listing.title),
            textField(listing.card_name),
            textField(listing.set_name),
            codeField(listing.ebay_item_id),
            codeField(listing.sku),
            textField(loc.storage_location),
          ])
        ) {
          continue;
        }
        rows.push({ loc, listing });
      }
    }

    const dir = locationSortDir === "asc" ? 1 : -1;
    rows.sort(
      (a, b) =>
        dir *
        a.loc.storage_location.localeCompare(b.loc.storage_location, undefined, {
          numeric: true,
          sensitivity: "base",
        })
    );
    return rows;
  }, [viewMode, listings, search, filter, supertypeFilter, storageGroups_selected, locationSortDir]);

  // --- Render ---

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 size={24} className="animate-spin text-content-muted" />
      </div>
    );
  }

  if (listings.length === 0) {
    return (
      <div className="mx-auto max-w-lg py-16 text-center">
        <div className="mx-auto mb-6 flex h-16 w-16 items-center justify-center rounded-2xl bg-accent/10">
          <Package size={28} className="text-accent" />
        </div>
        <h2 className="text-xl font-bold text-content-primary">No cards in your inventory yet</h2>
        <p className="mt-2 text-sm text-content-muted">
          Cards you scan and list show up here, with where each one is stored. Start by scanning a batch of cards.
        </p>
        <Link to="/" className="btn-primary mt-6">
          <Upload size={16} />
          Scan cards
        </Link>
        <div className="mt-8 border-t border-overlay/[0.06] pt-5">
          <p className="text-sm text-content-secondary">Already selling cards on eBay?</p>
          <p className="mt-1 text-xs text-content-faint">
            Sync your listings on the eBay Listings tab first, then bring the single cards in here.
          </p>
          <button
            onClick={repair.handleImport}
            disabled={repair.importing}
            className="mt-3 inline-flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors"
            style={{ backgroundColor: "#0064D2" }}
          >
            {repair.importing ? <Loader2 size={16} className="animate-spin" /> : <Download size={16} />}
            {repair.importing ? "Importing..." : "Import my eBay listings"}
          </button>
        </div>
        <Toast toast={toast} />
      </div>
    );
  }

  return (
    <>
      <RepairAuditBanner visible={visible} onOpenRepair={repair.handleRepairPreview} />

      {stats && (
        <InventoryStatsBar
          stats={stats}
          filteredCount={viewMode === "location" ? locationRows.length : filtered.length}
        />
      )}

      <InventoryToolbar
        filter={filter}
        setFilter={setFilter}
        setSortKey={setSortKey}
        setSortDir={setSortDir}
        storageGroups={storageGroups}
        storageGroupsSelected={storageGroups_selected}
        setStorageGroupsSelected={setStorageGroupsSelected}
        supertypeFilter={supertypeFilter}
        setSupertypeFilter={setSupertypeFilter}
        search={search}
        setSearch={setSearch}
        stats={stats}
        repairing={repair.repairing}
        importing={repair.importing}
        repairAction={repair.repairAction}
        onRepairPreview={repair.handleRepairPreview}
      />

      {repair.repairAction !== "idle" && (
        <div className="mt-3 flex items-center gap-3 rounded-xl border border-blue-500/30 bg-blue-500/10 px-4 py-3">
          <Loader2 size={16} className="animate-spin text-blue-500" />
          <span className="text-sm font-medium text-blue-500">
            {repair.repairAction === "confirming" ? "Repairing orphaned listings..." : "Adding to relist queue..."}
          </span>
        </div>
      )}

      {repair.repairResult && (
        <RepairResultBanner repairResult={repair.repairResult} onDismiss={repair.dismissRepairResult} />
      )}

      <PendingMovesPanel onChanged={loadData} refreshKey={pendingMovesKey} />

      {/* View mode: group by card (default) vs. flat one-row-per-slot walk of the
          physical storage order for tracking down missing/misfiled cards. */}
      <div className="mt-4 inline-flex rounded-lg border border-border bg-inset p-0.5">
        {(
          [
            { key: "card", label: "By Card" },
            { key: "location", label: "By Location" },
          ] as const
        ).map(({ key, label }) => (
          <button
            key={key}
            onClick={() => setViewMode(key)}
            className={`rounded-md px-3 py-1 text-xs font-medium transition-colors ${
              viewMode === key ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {viewMode === "location" ? (
        <LocationInventoryTable
          rows={locationRows}
          search={search}
          sortDir={locationSortDir}
          onToggleSortDir={() => setLocationSortDir((d) => (d === "asc" ? "desc" : "asc"))}
          onStartEditing={startEditing}
          scrollRef={locationScrollRef}
          selectedLocationIds={selection.selectedLocationIds}
          onToggleLocationSelect={selection.toggleLocationSelect}
          onSelectAll={selection.selectAllLocations}
          onDeselectAll={selection.deselectAllLocations}
          bulkProcessing={selection.bulkProcessing}
          onBulkMarkSold={selection.handleBulkMarkSold}
          onBulkMarkAvailable={selection.handleBulkMarkAvailable}
          onBulkMove={() => selection.setMoveModalOpen(true)}
          onBulkMoveToTcg={() => setMoveToTcgOpen(true)}
        />
      ) : (
        <InventoryTable
          filtered={filtered}
          search={search}
          sortKey={sortKey}
          sortDir={sortDir}
          onSort={handleSort}
          expandedIds={expandedIds}
          onToggleExpand={toggleExpand}
          onStartEditing={startEditing}
          scrollRef={localScrollRef}
          selectedLocationIds={selection.selectedLocationIds}
          onToggleLocationSelect={selection.toggleLocationSelect}
          onSelectAll={selection.selectAllLocations}
          onDeselectAll={selection.deselectAllLocations}
          bulkProcessing={selection.bulkProcessing}
          onBulkMarkSold={selection.handleBulkMarkSold}
          onBulkMarkAvailable={selection.handleBulkMarkAvailable}
          onBulkMove={() => selection.setMoveModalOpen(true)}
          onBulkMoveToTcg={() => setMoveToTcgOpen(true)}
        />
      )}

      {modalProps && <EditListingModal {...modalProps} />}

      {selection.moveModalOpen && (
        <MoveLocationModal
          selectedLocationIds={selection.selectedLocationIds}
          listings={listings}
          onClose={() => selection.setMoveModalOpen(false)}
          onComplete={selection.handleBulkMoveComplete}
          onCreateComplete={selection.handleCreateListingComplete}
        />
      )}

      {moveToTcgOpen && (
        <MoveToTcgplayerModal
          selectedLocationIds={selection.selectedLocationIds}
          listings={listings}
          onClose={() => setMoveToTcgOpen(false)}
          onComplete={() => {
            setMoveToTcgOpen(false);
            selection.deselectAllLocations();
            loadData();
            setPendingMovesKey((k) => k + 1);
          }}
        />
      )}

      {repair.hasRepairPreview && (
        <RepairPreviewModal
          repairPreview={repair.repairPreview}
          unmatchedOrphans={repair.unmatchedOrphans}
          availableMismatches={repair.availableMismatches}
          falseEnded={repair.falseEnded}
          duplicateSlots={repair.duplicateSlots}
          oversoldOrders={repair.oversoldOrders}
          syncGaps={repair.syncGaps}
          mixedIdentity={repair.mixedIdentity}
          summary={repair.discrepancySummary}
          repairAction={repair.repairAction}
          onConfirm={repair.handleRepairConfirm}
          onQueueRelist={repair.handleQueueRelist}
          onEdit={async (m) => {
            // Prefill the modal with the listing's CURRENT eBay state so the edit
            // registers as a change (useEditListing only sends fields that differ).
            // Prefetch photos so a quantity-only edit can't blank them.
            let imageUrls: string[] = [];
            try {
              imageUrls = (await getListingImages(m.ebay_item_id)).picture_urls;
            } catch {
              // keep imageUrls empty on failure — modal still opens for qty/title edits
            }
            repairEdit.startEditing({
              itemId: m.ebay_item_id,
              title: m.title,
              quantity: m.ebay_available,
              imageUrls,
            });
          }}
          onClose={repair.closeRepairPreview}
        />
      )}

      {/* Rendered last so it overlays the repair modal (both use fixed inset-0 z-50). */}
      {repairEdit.modalProps && <EditListingModal {...repairEdit.modalProps} />}

      <Toast toast={toast} />
    </>
  );
}
