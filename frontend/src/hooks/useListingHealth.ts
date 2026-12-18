import { useListingActions, type ListingActionRow } from "@/hooks/useListingActions";
import { useOptimizeFlow } from "@/hooks/useOptimizeFlow";
import { useRevalidateOnFocus } from "@/hooks/useRevalidateOnFocus";
import { useToast } from "@/hooks/useToast";
import { getCachedListingHealth, getHealthFixPreviews, runListingHealth } from "@/lib/api";
import { batchOp } from "@/lib/batchOp";
import { isAuditFresh } from "@/lib/freshness";
import type { HealthFixPreview, ListingHealthItem } from "@/types";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type HealthFilter =
  | "all"
  | "issues"
  | "missing_specifics"
  | "bad_title"
  | "condition_mismatch"
  | "single_photo"
  | "optimize"
  | "reindex"
  | "stale";

export const FILTER_CHIPS: { key: HealthFilter; label: string }[] = [
  { key: "all", label: "All" },
  { key: "issues", label: "Needs Work" },
  { key: "missing_specifics", label: "Missing Specifics" },
  { key: "bad_title", label: "Bad Title" },
  { key: "condition_mismatch", label: "Condition" },
  { key: "single_photo", label: "Single Photo" },
  { key: "optimize", label: "30-60d" },
  { key: "reindex", label: "60-90d" },
  { key: "stale", label: "90d+" },
];

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

export function useListingHealth(visible?: boolean) {
  const [items, setItems] = useState<ListingHealthItem[]>([]);
  const [scanned, setScanned] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [scannedAt, setScannedAt] = useState<number | null>(null);

  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState<HealthFilter>("issues");

  const [applying, setApplying] = useState(false);
  const [applyProgress, setApplyProgress] = useState<string | null>(null);

  // Proposed-change previews keyed by item_id, shown inline per row and reused by
  // the Optimize modal (one computation feeds both). Prefetched in the background
  // for the fixable rows the user is looking at.
  const [previewMap, setPreviewMap] = useState<Record<string, HealthFixPreview>>({});
  const previewMapRef = useRef<Record<string, HealthFixPreview>>({});
  previewMapRef.current = previewMap;
  const previewInFlight = useRef<Set<string>>(new Set());

  const { toast, showToast } = useToast();
  // Shared re-index / relist (Health keeps rows in place; stats refresh on the
  // next scan, so no row-drop callbacks).
  const actions = useListingActions(showToast);

  // Optimize titles/specifics — shared preview→apply flow (also used by the
  // Performance tab). Applied rows are removed from the list + deselected.
  const onOptimized = useCallback((succeeded: Set<string>) => {
    setItems((prev) => prev.filter((it) => !succeeded.has(it.item_id)));
    setSelected((prev) => {
      const next = new Set(prev);
      succeeded.forEach((id) => next.delete(id));
      return next;
    });
  }, []);
  const optimize = useOptimizeFlow({ showToast, onApplied: onOptimized, setApplying, setApplyProgress });
  const { fetchPreviews: openOptimizePreviews } = optimize;

  // Refs so the [visible] effect reads the latest scan fn / in-progress flags
  // without re-running on every dep change.
  const scanningRef = useRef(false);
  scanningRef.current = scanning;
  const applyingRef = useRef(false);
  applyingRef.current = applying;
  const autoInFlight = useRef(false);
  const handleScanRef = useRef<((opts?: { silent?: boolean }) => Promise<void>) | null>(null);
  const scannedAtRef = useRef<number | null>(null);
  scannedAtRef.current = scannedAt;

  // Re-scan when the user returns to the browser tab, if the result went stale
  // while they were away (same cheap, silent path as on entry).
  useRevalidateOnFocus(() => {
    if (scanningRef.current || applyingRef.current || autoInFlight.current) return;
    if (isAuditFresh(scannedAtRef.current)) return;
    autoInFlight.current = true;
    Promise.resolve(handleScanRef.current?.({ silent: true })).finally(() => {
      autoInFlight.current = false;
    });
  }, !!visible);

  // Load cached results on mount, then auto-rescan if missing or stale
  useEffect(() => {
    if (!visible) return;
    let cancelled = false;
    getCachedListingHealth().then((cached) => {
      if (cancelled) return;
      let fresh = false;
      if (cached && cached.items.length > 0) {
        setItems(cached.items);
        setScannedAt(cached.scanned_at);
        setScanned(true);
        fresh = isAuditFresh(cached.scanned_at);
      }
      if (!fresh && !scanningRef.current && !applyingRef.current && !autoInFlight.current) {
        autoInFlight.current = true;
        Promise.resolve(handleScanRef.current?.({ silent: true })).finally(() => {
          autoInFlight.current = false;
        });
      }
    });
    return () => {
      cancelled = true;
    };
  }, [visible]);

  // ---------------------------------------------------------------------------
  // Stats
  // ---------------------------------------------------------------------------

  const stats = useMemo(() => {
    let issues = 0;
    let missingSpecifics = 0;
    let badTitle = 0;
    let conditionMismatch = 0;
    let singlePhoto = 0;
    let optimize = 0;
    let reindex = 0;
    let stale = 0;

    for (const it of items) {
      if (it.health_score < 70) issues++;
      if (it.issues.some((i) => i.type === "missing_specifics")) missingSpecifics++;
      if (it.issues.some((i) => i.type === "title_short" || i.type === "title_broken" || i.type === "title_weak"))
        badTitle++;
      if (it.issues.some((i) => i.type === "condition_mismatch")) conditionMismatch++;
      if (it.issues.some((i) => i.type === "single_photo")) singlePhoto++;
      if (it.age_days >= 30 && it.age_days < 60) optimize++;
      if (it.age_days >= 60 && it.age_days < 90) reindex++;
      if (it.age_days >= 90) stale++;
    }
    return {
      total: items.length,
      issues,
      missingSpecifics,
      badTitle,
      conditionMismatch,
      singlePhoto,
      optimize,
      reindex,
      stale,
    };
  }, [items]);

  // ---------------------------------------------------------------------------
  // Filtered list
  // ---------------------------------------------------------------------------

  const filteredItems = useMemo(() => {
    switch (filter) {
      case "issues":
        return items.filter((i) => i.health_score < 70);
      case "missing_specifics":
        return items.filter((i) => i.issues.some((is) => is.type === "missing_specifics"));
      case "bad_title":
        return items.filter((i) =>
          i.issues.some((is) => is.type === "title_short" || is.type === "title_broken" || is.type === "title_weak")
        );
      case "condition_mismatch":
        return items.filter((i) => i.issues.some((is) => is.type === "condition_mismatch"));
      case "single_photo":
        return items.filter((i) => i.issues.some((is) => is.type === "single_photo"));
      case "optimize":
        return items.filter((i) => i.age_days >= 30 && i.age_days < 60);
      case "reindex":
        return items.filter((i) => i.age_days >= 60 && i.age_days < 90);
      case "stale":
        return items.filter((i) => i.age_days >= 90);
      default:
        return items;
    }
  }, [items, filter]);

  // ---------------------------------------------------------------------------
  // Scan
  // ---------------------------------------------------------------------------

  const handleScan = useCallback(
    async (opts?: { silent?: boolean }) => {
      setScanning(true);
      setSelected(new Set());
      setPreviewMap({});
      previewInFlight.current.clear();
      try {
        const result = await runListingHealth();
        setItems(result.items);
        setScannedAt(result.scanned_at);
        setScanned(true);
        if (!opts?.silent) {
          if (result.total_fixable > 0) {
            showToast(
              `Found ${result.total_fixable} listing${result.total_fixable > 1 ? "s" : ""} with optimization opportunities`,
              "success"
            );
          } else {
            showToast("All listings are well-optimized", "success");
          }
        }
      } catch {
        showToast("Failed to run health scan", "error");
      } finally {
        setScanning(false);
      }
    },
    [showToast]
  );
  handleScanRef.current = handleScan;

  // ---------------------------------------------------------------------------
  // Selection
  // ---------------------------------------------------------------------------

  const selectableItems = useMemo(() => filteredItems.filter((i) => i.has_fix_available), [filteredItems]);

  const toggleSelect = (itemId: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(itemId)) next.delete(itemId);
      else next.add(itemId);
      return next;
    });
  };

  const toggleSelectAll = () => {
    const allIds = new Set(selectableItems.map((i) => i.item_id));
    const allSelected = selectableItems.every((i) => selected.has(i.item_id));
    if (allSelected) {
      setSelected((prev) => {
        const next = new Set(prev);
        allIds.forEach((id) => next.delete(id));
        return next;
      });
    } else {
      setSelected((prev) => new Set([...prev, ...allIds]));
    }
  };

  // ---------------------------------------------------------------------------
  // Inline preview prefetch (proposed title per row)
  // ---------------------------------------------------------------------------

  // Fetch proposed-change previews for the given items (fixable + not already
  // cached / in flight) and merge them into previewMap as each chunk lands.
  const prefetchPreviews = useCallback(async (targetItems: ListingHealthItem[]) => {
    const ids = targetItems
      .filter((it) => it.has_fix_available)
      .map((it) => it.item_id)
      .filter((id) => !previewMapRef.current[id] && !previewInFlight.current.has(id));
    if (ids.length === 0) return;

    ids.forEach((id) => previewInFlight.current.add(id));
    try {
      await batchOp(ids, getHealthFixPreviews, {
        batchSize: 20,
        onProgress: () => {},
        onBatchDone: ({ previews: p }) => {
          setPreviewMap((prev) => {
            const next = { ...prev };
            for (const pv of p) next[pv.item_id] = pv;
            return next;
          });
        },
      });
    } finally {
      ids.forEach((id) => previewInFlight.current.delete(id));
    }
  }, []);

  // Prefetch previews for the rows currently in view (bounded to the active
  // filter) so each fixable row can show its proposed title inline.
  useEffect(() => {
    if (!scanned) return;
    prefetchPreviews(filteredItems);
  }, [filteredItems, scanned, prefetchPreviews]);

  // ---------------------------------------------------------------------------
  // Fix flow
  // ---------------------------------------------------------------------------

  const handleFixSelected = useCallback(async () => {
    const ids = Array.from(selected).filter((id) => items.find((i) => i.item_id === id)?.has_fix_available);
    if (ids.length === 0) return;
    // Reuse the rows we've already prefetched for the inline proposed titles.
    const existing = ids.map((id) => previewMapRef.current[id]).filter((p): p is HealthFixPreview => !!p);
    await openOptimizePreviews(ids, existing);
  }, [selected, items, openOptimizePreviews]);

  const handleApplyFixes = optimize.applyFixes;

  // Re-index / Relist go through the shared useListingActions hook (same rules,
  // toasts, and dead-stock relist guard as the Performance + Refresher pages).
  const selectedRefreshable = useCallback((): ListingActionRow[] => {
    return Array.from(selected)
      .map((id) => items.find((i) => i.item_id === id))
      .filter((it): it is ListingHealthItem => !!it && it.age_days >= 60)
      .map((it) => ({
        item_id: it.item_id,
        name: it.card_name || it.title || it.item_id,
        set: it.set_name ?? undefined,
        image_url: it.image_url ?? undefined,
      }));
  }, [selected, items]);

  const handleReindex = useCallback(() => {
    const rows = selectedRefreshable();
    if (rows.length) actions.reindex(rows);
  }, [selectedRefreshable, actions]);

  const handleRelist = useCallback(() => {
    const rows = selectedRefreshable();
    if (rows.length) actions.relist(rows);
  }, [selectedRefreshable, actions]);

  // ---------------------------------------------------------------------------
  // Filter count helper
  // ---------------------------------------------------------------------------

  const filterCount = (key: HealthFilter): number => {
    switch (key) {
      case "all":
        return stats.total;
      case "issues":
        return stats.issues;
      case "missing_specifics":
        return stats.missingSpecifics;
      case "bad_title":
        return stats.badTitle;
      case "condition_mismatch":
        return stats.conditionMismatch;
      case "single_photo":
        return stats.singlePhoto;
      case "optimize":
        return stats.optimize;
      case "reindex":
        return stats.reindex;
      case "stale":
        return stats.stale;
    }
  };

  return {
    // State
    items,
    scanned,
    scanning,
    scannedAt,
    selected,
    filter,
    previews: optimize.previews,
    previewMap,
    loadingPreviews: optimize.loadingPreviews,
    applying: applying || actions.applying,
    applyProgress: applyProgress ?? actions.progress,
    toast,

    // Derived
    stats,
    filteredItems,
    selectableItems,
    filterCount,

    // Actions
    setFilter,
    handleScan,
    toggleSelect,
    toggleSelectAll,
    handleFixSelected,
    handleApplyFixes,
    handleReindex,
    handleRelist,
    dismissPreviews: optimize.dismissPreviews,
    // Shared relist confirmation (ListingHealthView renders RefreshConfirmModal).
    pendingRelist: actions.pendingRelist,
    confirmRelist: actions.confirmRelist,
    cancelRelist: actions.cancelRelist,
  };
}
