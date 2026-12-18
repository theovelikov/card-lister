import { useListSort } from "@/hooks/useListSort";
import { useRevalidateOnFocus } from "@/hooks/useRevalidateOnFocus";
import { useToast } from "@/hooks/useToast";
import {
  getCachedPriceAudit,
  getHiddenAuditItems,
  hideAuditItems,
  runPriceAudit,
  unhideAuditItems,
  updateAuditedPrices,
} from "@/lib/api";
import { isAuditFresh, PRICE_AUDIT_STALE_MS } from "@/lib/freshness";
import type { HiddenAuditItem, PriceAuditItem } from "@/types";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type AuditFilter = "all" | "flagged" | "underpriced" | "overpriced" | "unmatched" | "hidden";
export type SortKey = "title" | "ebay_price" | "market_price" | "target_price" | "difference";

export const FILTER_CHIPS: { key: AuditFilter; label: string }[] = [
  { key: "all", label: "All" },
  { key: "flagged", label: "Flagged" },
  { key: "underpriced", label: "Underpriced" },
  { key: "overpriced", label: "Overpriced" },
  { key: "unmatched", label: "Unmatched" },
  { key: "hidden", label: "Hidden" },
];

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

export function usePriceAudit(visible?: boolean) {
  const [items, setItems] = useState<PriceAuditItem[]>([]);
  const [scanned, setScanned] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [scannedAt, setScannedAt] = useState<number | null>(null);
  // Pricing config the audit target was computed with (from the Settings page).
  const [pricingAdjustment, setPricingAdjustment] = useState<number>(0);
  const [roundTo99, setRoundTo99] = useState<boolean>(true);

  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [forceEnrich, setForceEnrich] = useState(false);
  const [filter, setFilterRaw] = useState<AuditFilter>(() => {
    const saved = localStorage.getItem("price-audit-filter");
    if (saved && ["all", "flagged", "underpriced", "overpriced", "unmatched", "hidden"].includes(saved)) {
      return saved as AuditFilter;
    }
    return "flagged";
  });
  const setFilter = useCallback((f: AuditFilter) => {
    setFilterRaw(f);
    localStorage.setItem("price-audit-filter", f);
  }, []);

  // Change-magnitude window: only show rows whose price move (|target - eBay|)
  // is within [min, max], measured in $ or % of the current eBay price. Lets the
  // user skip big auto-decreases that come from a bad TCGplayer market price —
  // since "Update All" acts on the visible/flagged set, a max here also caps it.
  const [changeUnit, setChangeUnitRaw] = useState<"$" | "%">(
    () => (localStorage.getItem("price-audit-change-unit") as "$" | "%") || "$"
  );
  const readStoredChange = (key: string): number | undefined => {
    const v = localStorage.getItem(key);
    return v != null && v !== "" ? Number(v) : undefined;
  };
  const [minChange, setMinChangeRaw] = useState<number | undefined>(() => readStoredChange("price-audit-min-change"));
  const [maxChange, setMaxChangeRaw] = useState<number | undefined>(() => readStoredChange("price-audit-max-change"));
  const persistChange = (key: string, v: number | undefined) => {
    if (v == null) localStorage.removeItem(key);
    else localStorage.setItem(key, String(v));
  };
  const setChangeUnit = useCallback((u: "$" | "%") => {
    setChangeUnitRaw(u);
    localStorage.setItem("price-audit-change-unit", u);
  }, []);
  const setMinChange = useCallback((v: number | undefined) => {
    setMinChangeRaw(v);
    persistChange("price-audit-min-change", v);
  }, []);
  const setMaxChange = useCallback((v: number | undefined) => {
    setMaxChangeRaw(v);
    persistChange("price-audit-max-change", v);
  }, []);

  const [pendingUpdateIds, setPendingUpdateIds] = useState<string[] | null>(null);

  // Queue-based update system
  const [updateQueue, setUpdateQueue] = useState<string[]>([]);
  const [updateStatuses, setUpdateStatuses] = useState<Map<string, "queued" | "processing">>(new Map());
  const [updateProgress, setUpdateProgress] = useState<{ done: number; total: number } | null>(null);
  const isProcessingRef = useRef(false);
  const itemsRef = useRef(items);
  itemsRef.current = items;
  const updateQueueRef = useRef(updateQueue);
  updateQueueRef.current = updateQueue;

  const isQueueActive = updateQueue.length > 0 || updateStatuses.size > 0;

  // Hidden items
  const [hiddenItems, setHiddenItems] = useState<HiddenAuditItem[]>([]);
  const [hiddenCount, setHiddenCount] = useState(0);

  const { toast, showToast } = useToast();
  const { sortKey, sortDir, handleSort } = useListSort<SortKey>(null);

  // Refs let the [visible] effect read the latest scan fn / in-progress flags
  // without re-running (and re-triggering an auto-scan) on every dep change.
  const scanningRef = useRef(false);
  scanningRef.current = scanning;
  const isQueueActiveRef = useRef(false);
  isQueueActiveRef.current = isQueueActive;
  const autoInFlight = useRef(false);
  const handleScanRef = useRef<((opts?: { silent?: boolean; force?: boolean }) => Promise<void>) | null>(null);
  const scannedAtRef = useRef<number | null>(null);
  scannedAtRef.current = scannedAt;

  // Re-scan when the user returns to the browser tab, if the result has gone
  // stale while they were away (same cheap, silent path as on entry).
  useRevalidateOnFocus(() => {
    if (scanningRef.current || isQueueActiveRef.current || autoInFlight.current) return;
    if (isAuditFresh(scannedAtRef.current, PRICE_AUDIT_STALE_MS)) return;
    autoInFlight.current = true;
    Promise.resolve(handleScanRef.current?.({ silent: true, force: false })).finally(() => {
      autoInFlight.current = false;
    });
  }, !!visible);

  // -------------------------------------------------------------------------
  // Load cached audit on mount, then auto-rescan if it's missing or stale
  // -------------------------------------------------------------------------

  useEffect(() => {
    if (!visible) return;
    let cancelled = false;
    getCachedPriceAudit().then((cached) => {
      if (cancelled) return;
      let fresh = false;
      if (cached && cached.items.length > 0) {
        setItems(cached.items);
        setScannedAt(cached.scanned_at);
        if (cached.pricing_adjustment != null) setPricingAdjustment(cached.pricing_adjustment);
        if (cached.round_to_99 != null) setRoundTo99(cached.round_to_99);
        setScanned(true);
        fresh = isAuditFresh(cached.scanned_at, PRICE_AUDIT_STALE_MS);
      }
      // Auto-rescan on entry when the cached audit is missing/stale. Always the
      // cheap path (force: false — never re-enriches from TCGCSV) and silent so
      // it doesn't toast on its own. Skip while a manual scan / price-update
      // queue is in flight.
      if (!fresh && !scanningRef.current && !isQueueActiveRef.current && !autoInFlight.current) {
        autoInFlight.current = true;
        Promise.resolve(handleScanRef.current?.({ silent: true, force: false })).finally(() => {
          autoInFlight.current = false;
        });
      }
    });
    getHiddenAuditItems()
      .then((resp) => setHiddenCount(resp.total))
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [visible]);

  useEffect(() => {
    if (filter === "hidden") {
      getHiddenAuditItems()
        .then((resp) => {
          setHiddenItems(resp.items);
          setHiddenCount(resp.total);
        })
        .catch(() => {});
    }
  }, [filter]);

  // -------------------------------------------------------------------------
  // Stats
  // -------------------------------------------------------------------------

  const stats = useMemo(() => {
    const checked = items.length;
    let flagged = 0;
    let underpriced = 0;
    let overpriced = 0;
    let correct = 0;
    let unmatched = 0;
    let opportunity = 0;

    for (const it of items) {
      if (it.direction === "underpriced") {
        underpriced++;
        flagged++;
        opportunity += Math.abs(it.difference ?? 0);
      } else if (it.direction === "overpriced") {
        overpriced++;
        flagged++;
      } else if (it.direction === "correct") {
        correct++;
      } else {
        unmatched++;
      }
    }
    return { checked, flagged, underpriced, overpriced, correct, unmatched, opportunity };
  }, [items]);

  // -------------------------------------------------------------------------
  // Filtered + sorted list
  // -------------------------------------------------------------------------

  const filteredItems = useMemo(() => {
    let list = items;
    if (filter === "flagged") list = items.filter((i) => i.needs_update);
    else if (filter === "underpriced") list = items.filter((i) => i.direction === "underpriced");
    else if (filter === "overpriced") list = items.filter((i) => i.direction === "overpriced");
    else if (filter === "unmatched") list = items.filter((i) => i.direction === "unknown");
    else if (filter === "hidden") list = [];

    // Change-magnitude window (|target - eBay|, in $ or % of the eBay price).
    // Items with no computed difference (unmatched / no comps) have no "move",
    // so any active bound excludes them.
    if (minChange != null || maxChange != null) {
      list = list.filter((i) => {
        if (i.difference == null) return false;
        const abs = Math.abs(i.difference);
        const mag = changeUnit === "%" ? (i.ebay_price > 0 ? (abs / i.ebay_price) * 100 : 0) : abs;
        if (minChange != null && mag < minChange) return false;
        if (maxChange != null && mag > maxChange) return false;
        return true;
      });
    }

    if (sortKey) {
      const dir = sortDir === "asc" ? 1 : -1;
      list = [...list].sort((a, b) => {
        const av = a[sortKey] ?? 0;
        const bv = b[sortKey] ?? 0;
        if (typeof av === "string" && typeof bv === "string") return av.localeCompare(bv) * dir;
        return ((av as number) - (bv as number)) * dir;
      });
    }
    return list;
  }, [items, filter, sortKey, sortDir, minChange, maxChange, changeUnit]);

  // -------------------------------------------------------------------------
  // Scan
  // -------------------------------------------------------------------------

  const handleScan = useCallback(
    async (opts?: { silent?: boolean; force?: boolean }) => {
      setScanning(true);
      setSelected(new Set());
      try {
        const result = await runPriceAudit(opts?.force ?? forceEnrich);
        setItems(result.items);
        setScannedAt(result.scanned_at);
        if (result.pricing_adjustment != null) setPricingAdjustment(result.pricing_adjustment);
        if (result.round_to_99 != null) setRoundTo99(result.round_to_99);
        setScanned(true);
        if (!opts?.silent) {
          if (result.total_flagged > 0) {
            showToast(
              `Found ${result.total_flagged} listing${result.total_flagged > 1 ? "s" : ""} needing price updates`,
              "success"
            );
          } else {
            showToast("All prices are up to date", "success");
          }
        }
      } catch (e) {
        // Surface the real reason (backend detail / timeout) instead of a generic
        // failure, so a stalled or erroring scan is actionable.
        let msg = "Failed to run price audit";
        if (e instanceof DOMException && e.name === "AbortError") {
          msg = "Price audit timed out (over 3 min) — try again, or scan without forcing a price refresh";
        } else if (e instanceof Error && e.message) {
          msg = e.message.replace(/^API error \d+:\s*/, "").slice(0, 200);
        }
        showToast(msg, "error");
      } finally {
        setScanning(false);
      }
    },
    [forceEnrich, showToast]
  );
  handleScanRef.current = handleScan;

  // -------------------------------------------------------------------------
  // Hide / Unhide
  // -------------------------------------------------------------------------

  const handleHide = useCallback(
    async (itemIds: string[]) => {
      const toHide = items
        .filter((i) => itemIds.includes(i.item_id))
        .map((i) => ({ item_id: i.item_id, title: i.title }));
      if (toHide.length === 0) return;
      try {
        const result = await hideAuditItems(toHide);
        setItems((prev) => prev.filter((i) => !itemIds.includes(i.item_id)));
        setSelected((prev) => {
          const next = new Set(prev);
          itemIds.forEach((id) => next.delete(id));
          return next;
        });
        setHiddenCount((prev) => prev + result.hidden);
        showToast(`Hidden ${result.hidden} item${result.hidden > 1 ? "s" : ""}`, "success");
      } catch {
        showToast("Failed to hide items", "error");
      }
    },
    [items, showToast]
  );

  const handleUnhide = useCallback(
    async (itemIds: string[]) => {
      try {
        const result = await unhideAuditItems(itemIds);
        setHiddenItems((prev) => prev.filter((i) => !itemIds.includes(i.item_id)));
        setHiddenCount((prev) => Math.max(0, prev - result.unhidden));
        showToast(
          `Restored ${result.unhidden} item${result.unhidden > 1 ? "s" : ""}. Re-scan to see in results.`,
          "success"
        );
      } catch {
        showToast("Failed to unhide items", "error");
      }
    },
    [showToast]
  );

  // -------------------------------------------------------------------------
  // Selection
  // -------------------------------------------------------------------------

  const toggleSelect = useCallback((itemId: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(itemId)) next.delete(itemId);
      else next.add(itemId);
      return next;
    });
  }, []);

  const selectableFlagged = useMemo(
    () => filteredItems.filter((i) => i.needs_update && i.target_price != null),
    [filteredItems]
  );

  const toggleSelectAll = useCallback(() => {
    const allIds = new Set(selectableFlagged.map((i) => i.item_id));
    const allSelected = selectableFlagged.every((i) => selected.has(i.item_id));
    if (allSelected) {
      setSelected((prev) => {
        const next = new Set(prev);
        allIds.forEach((id) => next.delete(id));
        return next;
      });
    } else {
      setSelected((prev) => new Set([...prev, ...allIds]));
    }
  }, [selectableFlagged, selected]);

  // -------------------------------------------------------------------------
  // Update prices (queue system)
  // -------------------------------------------------------------------------

  const handleUpdate = useCallback((itemIds: string[]) => {
    if (itemIds.length === 0) return;
    setPendingUpdateIds(itemIds);
  }, []);

  const enqueueUpdate = useCallback((itemIds: string[]) => {
    setUpdateQueue((prev) => {
      const existing = new Set(prev);
      const newIds = itemIds.filter((id) => !existing.has(id));
      if (newIds.length === 0) return prev;
      return [...prev, ...newIds];
    });
    setUpdateStatuses((prev) => {
      const next = new Map(prev);
      let changed = false;
      for (const id of itemIds) {
        if (!next.has(id)) {
          next.set(id, "queued");
          changed = true;
        }
      }
      return changed ? next : prev;
    });
    setUpdateProgress((prev) => {
      const addCount = itemIds.length;
      if (!prev) return { done: 0, total: addCount };
      return { ...prev, total: prev.total + addCount };
    });
  }, []);

  const confirmUpdate = useCallback(
    (itemIds: string[]) => {
      setPendingUpdateIds(null);
      enqueueUpdate(itemIds);
    },
    [enqueueUpdate]
  );

  const cancelUpdate = useCallback(() => {
    setPendingUpdateIds(null);
  }, []);

  // Process queue
  useEffect(() => {
    if (updateQueue.length === 0 || isProcessingRef.current) return;
    isProcessingRef.current = true;

    (async () => {
      while (updateQueueRef.current.length > 0) {
        const itemId = updateQueueRef.current[0];

        setUpdateStatuses((prev) => {
          const next = new Map(prev);
          next.set(itemId, "processing");
          return next;
        });

        const item = itemsRef.current.find((i) => i.item_id === itemId);
        if (!item || item.target_price == null) {
          setUpdateQueue((prev) => prev.slice(1));
          setUpdateStatuses((prev) => {
            const next = new Map(prev);
            next.delete(itemId);
            return next;
          });
          setUpdateProgress((prev) => (prev ? { ...prev, done: prev.done + 1 } : null));
          continue;
        }

        try {
          const result = await updateAuditedPrices([{ item_id: itemId, price: item.target_price }]);
          const wasUpdated = result.results.some((r) => r.item_id === itemId && r.status === "updated");

          if (wasUpdated) {
            setItems((prev) => prev.filter((i) => i.item_id !== itemId));
            setSelected((prev) => {
              const next = new Set(prev);
              next.delete(itemId);
              return next;
            });
          } else {
            const errMsg = result.results.find((r) => r.item_id === itemId)?.error;
            showToast(`Update failed: ${errMsg || "unknown error"}`, "error");
          }
        } catch {
          showToast("Price update failed", "error");
        }

        setUpdateQueue((prev) => prev.slice(1));
        setUpdateStatuses((prev) => {
          const next = new Map(prev);
          next.delete(itemId);
          return next;
        });
        setUpdateProgress((prev) => (prev ? { ...prev, done: prev.done + 1 } : null));
      }

      isProcessingRef.current = false;
      setUpdateProgress(null);
    })();
  }, [updateQueue, showToast]);

  // -------------------------------------------------------------------------
  // Return value
  // -------------------------------------------------------------------------

  return {
    // Data
    items,
    setItems,
    scanned,
    scanning,
    scannedAt,
    pricingAdjustment,
    roundTo99,
    stats,
    filteredItems,
    hiddenItems,
    hiddenCount,

    // Filter / sort
    filter,
    setFilter,
    minChange,
    maxChange,
    changeUnit,
    setMinChange,
    setMaxChange,
    setChangeUnit,
    sortKey,
    sortDir,
    handleSort,

    // Selection
    selected,
    toggleSelect,
    toggleSelectAll,
    selectableFlagged,

    // Scan
    forceEnrich,
    setForceEnrich,
    handleScan,

    // Hide
    handleHide,
    handleUnhide,

    // Update queue
    updateStatuses,
    updateProgress,
    isQueueActive,
    handleUpdate,
    enqueueUpdate,
    pendingUpdateIds,
    confirmUpdate,
    cancelUpdate,

    // Toast
    toast,
    showToast,
  };
}
