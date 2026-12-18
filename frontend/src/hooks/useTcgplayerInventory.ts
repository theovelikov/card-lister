import { useListSort } from "@/hooks/useListSort";
import {
  bulkRemoveTcgplayerInventory,
  getTcgplayerInventory,
  getTcgplayerInventoryStats,
  getTcgplayerLocationSections,
  markTcgplayerAvailable,
  markTcgplayerSold,
} from "@/lib/api";
import { downloadCsv } from "@/lib/download";
import { codeField, matchesQuery, textField } from "@/lib/fuzzySearch";
import type { InventoryStats, TcgplayerInventoryListing } from "@/types";
import { useCallback, useEffect, useMemo, useState } from "react";

type SortKey = "name" | "set" | "location" | "available" | "sold";
type StatusFilter = "all" | "available" | "sold" | "pending";

export function useTcgplayerInventory(refreshKey?: number, initialSections?: string[]) {
  const [listings, setListings] = useState<TcgplayerInventoryListing[]>([]);
  const [stats, setStats] = useState<InventoryStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [locationFilters, setLocationFilters] = useState<string[]>([]);
  const [setFilter, setSetFilter] = useState("");
  const [conditionFilter, setConditionFilter] = useState("");
  const [finishFilter, setFinishFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());
  const { sortKey, sortDir, handleSort, setSortKey, setSortDir } = useListSort<SortKey>("name");

  const [sections, setSections] = useState<string[]>([]);
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [showFinishModal, setShowFinishModal] = useState(false);
  const [pendingCsv, setPendingCsv] = useState<{ csv: string; label: string } | null>(null);
  const [actionLoading, setActionLoading] = useState(false);
  const [pendingRemoveIds, setPendingRemoveIds] = useState<number[] | null>(null);

  useEffect(() => {
    getTcgplayerLocationSections()
      .then((r) => setSections(r.sections))
      .catch(() => {});
  }, []);

  // Drill-down entry point (e.g. from the Churn tab): when the parent supplies a
  // section to focus, apply it as the location filter. Only fires when the value
  // actually changes, so user-chosen filters are never clobbered afterward.
  useEffect(() => {
    if (initialSections && initialSections.length > 0) {
      setLocationFilters(initialSections);
      setSelectedIds(new Set());
    }
  }, [initialSections]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const prefixes = locationFilters.length > 0 ? locationFilters : undefined;
      const [inv, st] = await Promise.all([getTcgplayerInventory(prefixes), getTcgplayerInventoryStats()]);
      setListings(inv.listings);
      setStats(st);
    } catch (e) {
      console.error("Failed to load TCGPlayer inventory:", e);
    } finally {
      setLoading(false);
    }
  }, [locationFilters]);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  const filtered = useMemo(() => {
    let items = listings;
    if (setFilter) {
      items = items.filter((l) => l.set_name === setFilter);
    }
    if (conditionFilter) {
      items = items.filter((l) => (l.condition || "") === conditionFilter);
    }
    if (finishFilter) {
      items = items.filter((l) => (l.finish || "") === finishFilter);
    }
    if (statusFilter !== "all") {
      items = items.filter((l) => {
        if (statusFilter === "available") return l.available_count > 0;
        if (statusFilter === "sold") return l.sold_count > 0;
        return (l.pending_count ?? 0) > 0;
      });
    }
    if (search) {
      items = items.filter((l) =>
        matchesQuery(search, [
          textField(l.card_name),
          textField(l.set_name),
          codeField(l.card_number),
          codeField(l.tcgplayer_sku_id),
        ])
      );
    }
    // Representative storage location for each SKU = its lowest slot (natural order).
    const repLoc = (l: TcgplayerInventoryListing): string => {
      let min: string | null = null;
      for (const loc of l.locations) {
        if (min === null || loc.storage_location.localeCompare(min, undefined, { numeric: true }) < 0) {
          min = loc.storage_location;
        }
      }
      return min ?? "";
    };
    items = [...items].sort((a, b) => {
      let cmp = 0;
      if (sortKey === "name") cmp = a.card_name.localeCompare(b.card_name);
      else if (sortKey === "set") cmp = a.set_name.localeCompare(b.set_name);
      else if (sortKey === "location") cmp = repLoc(a).localeCompare(repLoc(b), undefined, { numeric: true });
      else if (sortKey === "available") cmp = a.available_count - b.available_count;
      else if (sortKey === "sold") cmp = a.sold_count - b.sold_count;
      return sortDir === "asc" ? cmp : -cmp;
    });
    return items;
  }, [listings, search, setFilter, conditionFilter, finishFilter, statusFilter, sortKey, sortDir]);

  // Sets with their available-card counts, so the dropdown shows how much is
  // movable per set (e.g. "Surging Sparks (908)").
  const sets = useMemo(() => {
    const counts = new Map<string, number>();
    for (const l of listings) {
      if (!l.set_name) continue;
      counts.set(l.set_name, (counts.get(l.set_name) ?? 0) + l.available_count);
    }
    return [...counts.entries()].map(([name, count]) => ({ name, count })).sort((a, b) => a.name.localeCompare(b.name));
  }, [listings]);

  const conditions = useMemo(() => {
    const values = new Set<string>();
    for (const l of listings) {
      if (l.condition) values.add(l.condition);
    }
    return [...values].sort((a, b) => a.localeCompare(b));
  }, [listings]);

  const finishes = useMemo(() => {
    const values = new Set<string>();
    for (const l of listings) {
      if (l.finish) values.add(l.finish);
    }
    return [...values].sort((a, b) => a.localeCompare(b));
  }, [listings]);

  const hasActiveFilters =
    Boolean(search) ||
    locationFilters.length > 0 ||
    Boolean(setFilter) ||
    Boolean(conditionFilter) ||
    Boolean(finishFilter) ||
    statusFilter !== "all";

  // Available location ids for the selected set — independent of the search
  // box, so "Remove all in set" always means the entire set.
  const setAvailableIds = useMemo(() => {
    if (!setFilter) return [] as number[];
    const ids: number[] = [];
    for (const l of listings) {
      if (l.set_name !== setFilter) continue;
      for (const loc of l.locations) {
        if (loc.status === "available") ids.push(loc.id);
      }
    }
    return ids;
  }, [listings, setFilter]);

  const allAvailableIds = useMemo(() => {
    const ids = new Set<number>();
    for (const listing of filtered) {
      for (const loc of listing.locations) {
        if (loc.status === "available") ids.add(loc.id);
      }
    }
    return ids;
  }, [filtered]);

  const allSelected = allAvailableIds.size > 0 && [...allAvailableIds].every((id) => selectedIds.has(id));
  const selectableCount = allAvailableIds.size;

  const toggleSelectAll = () => {
    if (allSelected) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(allAvailableIds));
    }
  };

  // Select every available card in the current filtered view (additive).
  const selectAllFiltered = () => {
    setSelectedIds((prev) => new Set([...prev, ...allAvailableIds]));
  };

  const toggleSelectLocation = (locId: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(locId)) next.delete(locId);
      else next.add(locId);
      return next;
    });
  };

  const toggleSelectSku = (listing: TcgplayerInventoryListing) => {
    const availableLocIds = listing.locations.filter((l) => l.status === "available").map((l) => l.id);
    const allChecked = availableLocIds.every((id) => selectedIds.has(id));
    setSelectedIds((prev) => {
      const next = new Set(prev);
      for (const id of availableLocIds) {
        if (allChecked) next.delete(id);
        else next.add(id);
      }
      return next;
    });
  };

  const toggleExpand = (id: string) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleBulkRemove = () => {
    const ids = [...selectedIds];
    if (ids.length === 0) return;
    setPendingRemoveIds(ids);
  };

  const executeBulkRemove = async (ids: number[]) => {
    setPendingRemoveIds(null);
    setActionLoading(true);
    try {
      const result = await bulkRemoveTcgplayerInventory(ids);
      setPendingCsv({ csv: result.removal_csv, label: `Removed ${result.deleted} cards` });
      setSelectedIds(new Set());
      await load();
    } catch (e) {
      console.error("Bulk remove failed:", e);
    } finally {
      setActionLoading(false);
    }
  };

  const handleMarkSold = async (locId: number, orderId: string) => {
    await markTcgplayerSold(locId, orderId);
    await load();
  };

  const handleMarkAvailable = async (locId: number) => {
    await markTcgplayerAvailable([locId]);
    await load();
  };

  const handleFinishComplete = async (csv: string, updated: number, skippedSame: number) => {
    const label = skippedSame
      ? `${updated} cards reassigned, ${skippedSame} already correct`
      : `${updated} cards reassigned`;
    setPendingCsv({ csv, label });
    setSelectedIds(new Set());
    setShowFinishModal(false);
    await load();
  };

  const handleDownloadCsv = () => {
    if (pendingCsv) {
      downloadCsv(pendingCsv.csv, "tcgplayer_correction.csv");
    }
  };

  const handleLocationFilterChange = (values: string[]) => {
    setLocationFilters(values);
    setSelectedIds(new Set());
  };

  const handleSetFilterChange = (v: string | null) => {
    setSetFilter(v ?? "");
    setSelectedIds(new Set());
  };

  const handleConditionFilterChange = (v: string | null) => {
    setConditionFilter(v ?? "");
    setSelectedIds(new Set());
  };

  const handleFinishFilterChange = (v: string | null) => {
    setFinishFilter(v ?? "");
    setSelectedIds(new Set());
  };

  const handleStatusFilterChange = (v: StatusFilter) => {
    setStatusFilter(v);
    setSelectedIds(new Set());
  };

  const handleSortChange = (key: SortKey | null) => {
    setSortKey(key);
    setSortDir("asc");
  };

  const clearAllFilters = () => {
    setSearch("");
    setLocationFilters([]);
    setSetFilter("");
    setConditionFilter("");
    setFinishFilter("");
    setStatusFilter("all");
    setSelectedIds(new Set());
  };

  const handleRemoveSet = () => {
    if (setAvailableIds.length === 0) return;
    setPendingRemoveIds(setAvailableIds);
  };

  return {
    // Data
    listings,
    stats,
    loading,
    filtered,
    sections,
    sets,
    conditions,
    finishes,
    reload: load,

    // Search & filters
    search,
    setSearch,
    locationFilters,
    handleLocationFilterChange,
    setFilter,
    handleSetFilterChange,
    conditionFilter,
    handleConditionFilterChange,
    finishFilter,
    handleFinishFilterChange,
    statusFilter,
    handleStatusFilterChange,
    hasActiveFilters,
    clearAllFilters,
    setAvailableIds,
    handleRemoveSet,

    // Sort
    sortKey,
    sortDir,
    handleSort,
    handleSortChange,
    setSortDir,

    // Selection
    selectedIds,
    allSelected,
    selectableCount,
    toggleSelectAll,
    selectAllFiltered,
    toggleSelectLocation,
    toggleSelectSku,
    setSelectedIds,

    // Expand/collapse
    expandedIds,
    toggleExpand,

    // Actions
    actionLoading,
    showFinishModal,
    setShowFinishModal,
    pendingCsv,
    setPendingCsv,
    pendingRemoveIds,
    setPendingRemoveIds,
    handleBulkRemove,
    executeBulkRemove,
    handleMarkSold,
    handleMarkAvailable,
    handleFinishComplete,
    handleDownloadCsv,
  } as const;
}
