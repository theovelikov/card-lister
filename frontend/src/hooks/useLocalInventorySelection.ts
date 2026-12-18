import type { CreateListingResponse } from "@/lib/api";
import { bulkMarkLocationsAvailable, bulkMarkLocationsSold } from "@/lib/api";
import type { InventoryListing } from "@/types";
import { useState } from "react";

interface UseLocalInventorySelectionOptions {
  showToast: (message: string, type: "success" | "error") => void;
  setListings: React.Dispatch<React.SetStateAction<InventoryListing[]>>;
  loadData: () => Promise<void>;
}

export function useLocalInventorySelection({ showToast, setListings, loadData }: UseLocalInventorySelectionOptions) {
  const [selectedLocationIds, setSelectedLocationIds] = useState<Set<number>>(new Set());
  const [bulkProcessing, setBulkProcessing] = useState(false);
  const [moveModalOpen, setMoveModalOpen] = useState(false);

  const selectAllLocations = (locationIds: number[]) => {
    setSelectedLocationIds(new Set(locationIds));
  };

  const deselectAllLocations = () => {
    setSelectedLocationIds(new Set());
  };

  const toggleLocationSelect = (locationId: number) => {
    setSelectedLocationIds((prev) => {
      const next = new Set(prev);
      if (next.has(locationId)) next.delete(locationId);
      else next.add(locationId);
      return next;
    });
  };

  const handleBulkMarkSold = async () => {
    const ids = [...selectedLocationIds];
    if (ids.length === 0) return;
    setBulkProcessing(true);
    try {
      const result = await bulkMarkLocationsSold(ids);

      const soldSet = new Set(ids);
      setListings((prev) =>
        prev.map((l) => {
          const hasMatch = l.locations.some((loc) => soldSet.has(loc.id));
          if (!hasMatch) return l;

          const updatedLocations = l.locations.map((loc) =>
            soldSet.has(loc.id)
              ? { ...loc, status: "sold" as const, sold_at: new Date().toISOString(), order_id: "manual" }
              : loc
          );
          return {
            ...l,
            locations: updatedLocations,
            available_count: updatedLocations.filter((loc) => loc.status === "available").length,
            sold_count: updatedLocations.filter((loc) => loc.status === "sold").length,
          };
        })
      );
      setSelectedLocationIds(new Set());

      const parts: string[] = [`${result.marked} marked sold`];
      if (result.skipped > 0) parts.push(`${result.skipped} skipped`);
      if (result.ebay_errors > 0) parts.push(`${result.ebay_errors} eBay errors`);
      showToast(parts.join(", "), result.ebay_errors > 0 ? "error" : "success");
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Failed to mark sold", "error");
    } finally {
      setBulkProcessing(false);
    }
  };

  const handleBulkMarkAvailable = async () => {
    const ids = [...selectedLocationIds];
    if (ids.length === 0) return;
    setBulkProcessing(true);
    try {
      const result = await bulkMarkLocationsAvailable(ids);

      const revertSet = new Set(ids);
      setListings((prev) =>
        prev.map((l) => {
          const hasMatch = l.locations.some((loc) => revertSet.has(loc.id));
          if (!hasMatch) return l;

          const updatedLocations = l.locations.map((loc) =>
            revertSet.has(loc.id) ? { ...loc, status: "available" as const, sold_at: null, order_id: null } : loc
          );
          return {
            ...l,
            locations: updatedLocations,
            available_count: updatedLocations.filter((loc) => loc.status === "available").length,
            sold_count: updatedLocations.filter((loc) => loc.status === "sold").length,
          };
        })
      );
      setSelectedLocationIds(new Set());

      const parts: string[] = [`${result.reverted} reverted to available`];
      if (result.skipped > 0) parts.push(`${result.skipped} skipped`);
      if (result.ebay_errors > 0) parts.push(`${result.ebay_errors} eBay errors`);
      showToast(parts.join(", "), result.ebay_errors > 0 ? "error" : "success");
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Failed to revert", "error");
    } finally {
      setBulkProcessing(false);
    }
  };

  const handleBulkMoveComplete = async (result: { moved: number; conflicts: unknown[] }) => {
    setMoveModalOpen(false);
    setSelectedLocationIds(new Set());
    await loadData();
    const parts: string[] = [`${result.moved} moved`];
    if (result.conflicts.length > 0) parts.push(`${result.conflicts.length} conflicts`);
    showToast(parts.join(", "), result.conflicts.length > 0 ? "error" : "success");
  };

  const handleCreateListingComplete = async (result: CreateListingResponse) => {
    setMoveModalOpen(false);
    setSelectedLocationIds(new Set());
    await loadData();
    const hasSourceError = result.source_updates.some((u) => u.ebay === "error");
    showToast(`Created listing ${result.new_item_id}: ${result.title}`, hasSourceError ? "error" : "success");
  };

  return {
    selectedLocationIds,
    bulkProcessing,
    moveModalOpen,
    setMoveModalOpen,
    selectAllLocations,
    deselectAllLocations,
    toggleLocationSelect,
    handleBulkMarkSold,
    handleBulkMarkAvailable,
    handleBulkMoveComplete,
    handleCreateListingComplete,
  };
}
