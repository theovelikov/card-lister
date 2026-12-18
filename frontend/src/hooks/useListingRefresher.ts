import { useListingActions, type ListingActionRow } from "@/hooks/useListingActions";
import { useRevalidateOnFocus } from "@/hooks/useRevalidateOnFocus";
import { useSyncProgress } from "@/hooks/useSyncProgress";
import { useToast } from "@/hooks/useToast";
import {
  getRefresherSettings,
  getRefresherStatus,
  getStaleListings,
  overrideListingMetrics,
  refreshInventoryCache,
  runRefresherNow,
  saveRefresherSettings,
} from "@/lib/api";
import type {
  RefresherLastRun,
  RefresherRunResult,
  RefresherSettingsData,
  RefreshListingResult,
  StaleListingItem,
} from "@/types";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

// ---------------------------------------------------------------------------
// Sorting
// ---------------------------------------------------------------------------

export type RefresherSortKey = "card" | "sku" | "condition" | "quantity" | "views" | "watchers" | "price" | "age";

function sortValue(item: StaleListingItem, key: RefresherSortKey): string | number | null {
  switch (key) {
    case "card":
      return item.aspects?.["Card Name"] || item.title || "";
    case "sku":
      return item.sku || "";
    case "condition":
      return item.condition || "";
    case "quantity":
      return item.quantity;
    case "views":
      return item.views ?? null;
    case "watchers":
      return item.watchers ?? null;
    case "price":
      return item.price ?? null;
    case "age":
      return item.age_days;
  }
}

// ---------------------------------------------------------------------------
// Defaults
// ---------------------------------------------------------------------------

const DEFAULT_SETTINGS: RefresherSettingsData = {
  threshold_days: 90,
  skip_with_sales: false,
  auto_refresh_enabled: false,
  skip_views_over: 50,
  skip_watchers_over: 3,
  reindex_threshold_days: 45,
  refresh_threshold_days: 120,
  cooldown_days: 14,
};

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

export function useListingRefresher(visible?: boolean) {
  const [settings, setSettings] = useState<RefresherSettingsData>(DEFAULT_SETTINGS);
  const [settingsLoaded, setSettingsLoaded] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);

  const [lastRun, setLastRun] = useState<RefresherLastRun | null>(null);
  const [autoRunning, setAutoRunning] = useState(false);
  const [dryRunResult, setDryRunResult] = useState<RefresherRunResult | null>(null);

  const [items, setItems] = useState<StaleListingItem[]>([]);
  const [scanned, setScanned] = useState(false);
  const [scanning, setScanning] = useState(false);

  const [search, setSearch] = useState("");
  const [sortKey, setSortKey] = useState<RefresherSortKey | null>(null);
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");

  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [syncing, setSyncing] = useState(false);
  const syncStatus = useSyncProgress(syncing);

  const [cacheFetchedAt, setCacheFetchedAt] = useState<number | null>(null);
  const [skippedByTraffic, setSkippedByTraffic] = useState(0);
  const [refreshResults, setRefreshResults] = useState<Map<string, RefreshListingResult>>(new Map());

  const { toast, showToast } = useToast();

  // Relist runs through the shared useListingActions hook (same confirm modal,
  // dead-stock guard, toasts, and cooldown as the Performance + Health pages).
  // Rows stay in the table, color-coded by result, and clear from selection.
  const actions = useListingActions(showToast, {
    onRelisted: (results) => {
      setRefreshResults((prev) => {
        const next = new Map(prev);
        for (const r of results) next.set(r.item_id, r);
        return next;
      });
      setSelected((prev) => {
        const next = new Set(prev);
        for (const r of results) next.delete(r.item_id);
        return next;
      });
    },
  });
  const saveTimerRef = useRef<ReturnType<typeof setTimeout>>(undefined);

  // The debounced save reads the latest committed settings from a ref, so a
  // rapid burst of edits coalesces into a single PUT of the final value.
  const settingsRef = useRef(settings);
  settingsRef.current = settings;

  // Refs let the auto-scan effect read the latest scan fn / scanning flag
  // without re-running on every dep change.
  const scanningRef = useRef(false);
  scanningRef.current = scanning;
  const autoScanInFlight = useRef(false);
  const handleScanRef = useRef<((opts?: { autoOnly?: boolean }) => Promise<void>) | null>(null);

  // Load saved settings on mount
  useEffect(() => {
    if (!visible) return;
    getRefresherSettings()
      .then((data) => {
        // Merge over defaults so settings saved before new keys existed still
        // pick up their default values.
        if (data.settings) setSettings({ ...DEFAULT_SETTINGS, ...data.settings });
      })
      .catch(() => {})
      .finally(() => setSettingsLoaded(true));
    getRefresherStatus()
      .then((data) => setLastRun(data.last_run))
      .catch(() => {});
  }, [visible]);

  // Auto-scan the stale list on entry once settings are loaded. autoOnly means
  // it reads the existing cache only — it never kicks off a full eBay sync.
  useEffect(() => {
    if (!visible || !settingsLoaded) return;
    if (scanningRef.current || autoScanInFlight.current) return;
    autoScanInFlight.current = true;
    Promise.resolve(handleScanRef.current?.({ autoOnly: true })).finally(() => {
      autoScanInFlight.current = false;
    });
  }, [visible, settingsLoaded]);

  // Re-read the stale list when the user returns to the browser tab (cheap cache
  // read, never a sync). Skipped while a selection is in progress so refocusing
  // doesn't clear what the user picked.
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  useRevalidateOnFocus(() => {
    if (scanningRef.current || autoScanInFlight.current || selectedRef.current.size > 0) return;
    autoScanInFlight.current = true;
    Promise.resolve(handleScanRef.current?.({ autoOnly: true })).finally(() => {
      autoScanInFlight.current = false;
    });
  }, !!visible && settingsLoaded);

  useEffect(() => {
    return () => {
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    };
  }, []);

  // ---------------------------------------------------------------------------
  // Settings — save on change (debounced). Only the user's updateSetting
  // schedules a PUT, so loading settings on page entry never re-saves + toasts.
  // ---------------------------------------------------------------------------

  const scheduleSave = () => {
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => {
      saveRefresherSettings(settingsRef.current)
        .then(() => showToast("Settings saved", "success"))
        .catch(() => {});
    }, 500);
  };

  const updateSetting = <K extends keyof RefresherSettingsData>(key: K, value: RefresherSettingsData[K]) => {
    setSettings((prev) => {
      const next = { ...prev, [key]: value };
      settingsRef.current = next;
      return next;
    });
    scheduleSave();
  };

  const toggleSettingsOpen = () => setSettingsOpen((prev) => !prev);

  // ---------------------------------------------------------------------------
  // Search + sort
  // ---------------------------------------------------------------------------

  const toggleSort = (key: RefresherSortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir("desc");
    }
  };

  const visibleItems = useMemo(() => {
    let list = items;

    const q = search.trim().toLowerCase();
    if (q) {
      list = list.filter((it) => {
        const aspects = it.aspects || {};
        return [it.title, it.sku, it.item_id, aspects["Card Name"], aspects["Set"], aspects["Card Number"]].some((v) =>
          v?.toLowerCase().includes(q)
        );
      });
    }

    if (sortKey) {
      const dir = sortDir === "asc" ? 1 : -1;
      list = [...list].sort((a, b) => {
        const va = sortValue(a, sortKey);
        const vb = sortValue(b, sortKey);
        // Missing values always sink to the bottom regardless of direction.
        if (va == null && vb == null) return 0;
        if (va == null) return 1;
        if (vb == null) return -1;
        if (typeof va === "string" && typeof vb === "string") return dir * va.localeCompare(vb);
        return dir * (Number(va) - Number(vb));
      });
    }

    return list;
  }, [items, search, sortKey, sortDir]);

  // ---------------------------------------------------------------------------
  // Scan
  // ---------------------------------------------------------------------------

  const handleScan = useCallback(
    async (opts?: { autoOnly?: boolean }) => {
      setScanning(true);
      setSelected(new Set());
      setRefreshResults(new Map());
      try {
        // Read the existing cache — listing ages are computed live from
        // start_time, so a stale cache still yields correct results. Only sync on
        // first run when no cache exists at all; otherwise sync is opt-in.
        const staleCheck = await getStaleListings(
          settings.threshold_days,
          settings.skip_with_sales,
          settings.skip_views_over,
          settings.skip_watchers_over
        );
        if (staleCheck.cache_age_seconds === null) {
          // No cache yet. An auto-scan must never trigger a full eBay sync — bail
          // and leave the empty state so the user can Sync from eBay manually.
          if (opts?.autoOnly) return;
          showToast("No cache yet — syncing from eBay first...", "success");
          await refreshInventoryCache();
          const fresh = await getStaleListings(
            settings.threshold_days,
            settings.skip_with_sales,
            settings.skip_views_over,
            settings.skip_watchers_over
          );
          setItems(fresh.listings);
          setCacheFetchedAt(fresh.cache_fetched_at);
          setSkippedByTraffic(fresh.skipped_by_traffic);
        } else {
          setItems(staleCheck.listings);
          setCacheFetchedAt(staleCheck.cache_fetched_at);
          setSkippedByTraffic(staleCheck.skipped_by_traffic);
        }
        setScanned(true);
      } catch {
        if (!opts?.autoOnly) showToast("Failed to scan listings", "error");
      } finally {
        setScanning(false);
      }
    },
    [settings, showToast]
  );
  handleScanRef.current = handleScan;

  const handleSync = useCallback(async () => {
    setSyncing(true);
    try {
      const result = await refreshInventoryCache();
      const fresh = await getStaleListings(
        settings.threshold_days,
        settings.skip_with_sales,
        settings.skip_views_over,
        settings.skip_watchers_over
      );
      setItems(fresh.listings);
      setCacheFetchedAt(fresh.cache_fetched_at);
      setSkippedByTraffic(fresh.skipped_by_traffic);
      setScanned(true);
      showToast(
        `Synced ${(result.total_items ?? fresh.listings.length).toLocaleString()} listings from eBay`,
        "success"
      );
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Sync failed", "error");
    } finally {
      setSyncing(false);
    }
  }, [settings, showToast]);

  // ---------------------------------------------------------------------------
  // Selection
  // ---------------------------------------------------------------------------

  const toggleSelect = (itemId: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(itemId)) next.delete(itemId);
      else next.add(itemId);
      return next;
    });
  };

  const toggleSelectAll = () => {
    // Operates on the visible (searched/sorted) rows only.
    const allSelected = visibleItems.length > 0 && visibleItems.every((i) => selected.has(i.item_id));
    if (allSelected) {
      setSelected((prev) => {
        const next = new Set(prev);
        visibleItems.forEach((i) => next.delete(i.item_id));
        return next;
      });
    } else {
      setSelected((prev) => new Set([...prev, ...visibleItems.map((i) => i.item_id)]));
    }
  };

  // ---------------------------------------------------------------------------
  // Refresh
  // ---------------------------------------------------------------------------

  // Map selected/visible item_ids to the shared relist rows and open the confirm
  // flow. The shared hook enforces the dead-stock guard, runs the relist, and
  // reports refreshed / skipped (kept) / errors uniformly.
  const handleRefresh = (itemIds: string[]) => {
    const rows: ListingActionRow[] = itemIds
      .map((id) => items.find((i) => i.item_id === id))
      .filter((it): it is StaleListingItem => !!it)
      .map((it) => ({
        item_id: it.item_id,
        name: it.aspects?.["Card Name"] || it.title || it.item_id,
        set: it.aspects?.["Set"],
        image_url: it.image_url,
      }));
    actions.relist(rows);
  };

  // ---------------------------------------------------------------------------
  // Manual metrics override
  // ---------------------------------------------------------------------------

  const updateItemMetrics = useCallback(
    async (itemId: string, patch: { views?: number; watchers?: number }) => {
      try {
        await overrideListingMetrics(itemId, patch);
        setItems((prev) => prev.map((it) => (it.item_id === itemId ? { ...it, ...patch } : it)));
      } catch {
        showToast("Failed to update metrics", "error");
      }
    },
    [showToast]
  );

  // ---------------------------------------------------------------------------
  // Auto re-indexer (tiered): preview (dry-run) or run now
  // ---------------------------------------------------------------------------

  const runAuto = useCallback(
    async (dryRun: boolean) => {
      setAutoRunning(true);
      setDryRunResult(null);
      try {
        const result = await runRefresherNow(dryRun);
        setDryRunResult(result);
        if (dryRun) {
          showToast(`Plan: ${result.soft ?? 0} reindex, ${result.hard ?? 0} relist`, "success");
        } else {
          const soft = result.soft_reindexed ?? 0;
          const hard = result.hard_refreshed ?? 0;
          showToast(`Re-indexed ${soft + hard} listing${soft + hard !== 1 ? "s" : ""}`, "success");
          const status = await getRefresherStatus();
          setLastRun(status.last_run);
        }
      } catch (e) {
        showToast(e instanceof Error ? e.message : "Auto re-index failed", "error");
      } finally {
        setAutoRunning(false);
      }
    },
    [showToast]
  );

  const dismissDryRun = useCallback(() => setDryRunResult(null), []);

  return {
    // State
    settings,
    settingsLoaded,
    settingsOpen,
    items,
    visibleItems,
    search,
    sortKey,
    sortDir,
    scanned,
    scanning,
    selected,
    refreshing: actions.applying,
    syncing,
    syncStatus,
    refreshProgress: actions.progress,
    warnings: actions.warnings,
    cacheFetchedAt,
    skippedByTraffic,
    refreshResults,
    toast,
    lastRun,
    autoRunning,
    dryRunResult,

    // Actions
    updateSetting,
    toggleSettingsOpen,
    runAuto,
    dismissDryRun,
    setSearch,
    toggleSort,
    handleScan,
    handleSync,
    toggleSelect,
    toggleSelectAll,
    handleRefresh,
    updateItemMetrics,
    // Shared relist confirmation (ListingRefresherView renders RefreshConfirmModal).
    pendingRelist: actions.pendingRelist,
    confirmRelist: actions.confirmRelist,
    cancelRelist: actions.cancelRelist,
  };
}
