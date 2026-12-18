import { useListingActions, type ListingActionRow } from "@/hooks/useListingActions";
import { useOptimizeFlow } from "@/hooks/useOptimizeFlow";
import { useRevalidateOnFocus } from "@/hooks/useRevalidateOnFocus";
import { useSyncProgress } from "@/hooks/useSyncProgress";
import { useToast } from "@/hooks/useToast";
import {
  checkAnalyticsAuth,
  dropPrices,
  getCachedPerformanceAnalytics,
  getListingTrend,
  getPerformanceAnalytics,
  runMarketBackfill,
  sendOfferToWatchers,
  syncAnalytics,
  syncFinances,
} from "@/lib/api";
import { ApiError } from "@/lib/api/client";
import { batchOp } from "@/lib/batchOp";
import { EBAY_METRICS_LAG_DAYS, isAuditFresh } from "@/lib/freshness";
import type {
  AnalyticsAuthStatus,
  DiagnosisCode,
  ListingDiagnosis,
  ListingTrendPoint,
  PerformanceDashboard,
  RowAction,
} from "@/types";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

export type RangeDays = 30 | 90 | 365;
export type SegmentDim = "set" | "condition" | "price_band";

export const DIAGNOSIS_CHIPS: { key: DiagnosisCode | "all"; label: string }[] = [
  { key: "all", label: "All" },
  { key: "VISIBILITY_PROBLEM", label: "Low visibility" },
  { key: "CLICK_PROBLEM", label: "Low CTR" },
  { key: "CONVERSION_PROBLEM", label: "Low conversion" },
  { key: "WATCHER_NO_BUY", label: "Watchers, no buy" },
];

export function usePerformance(visible?: boolean) {
  const [data, setData] = useState<PerformanceDashboard | null>(null);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const syncStatus = useSyncProgress(syncing);
  const [authStatus, setAuthStatus] = useState<AnalyticsAuthStatus | null>(null);

  const [range, setRange] = useState<RangeDays>(90);
  const [segmentDim, setSegmentDim] = useState<SegmentDim>("set");
  const [diagnosisFilter, setDiagnosisFilter] = useState<DiagnosisCode | "all">("all");

  const [applying, setApplying] = useState(false);
  const [applyProgress, setApplyProgress] = useState<string | null>(null);

  const [trendCache, setTrendCache] = useState<Record<string, ListingTrendPoint[]>>({});

  const { toast, showToast } = useToast();

  // Refs so the [visible] effect reads the latest recompute fn / in-progress
  // flags without re-running on every dep change.
  const refreshingRef = useRef(false);
  refreshingRef.current = refreshing;
  const syncingRef = useRef(false);
  syncingRef.current = syncing;
  const autoInFlight = useRef(false);
  // Auto-pull a fresh eBay sync at most once per mount, so a failed/expensive sync
  // doesn't retrigger on every focus. Reset when the user returns after being away.
  const autoSyncTriedRef = useRef(false);
  const [autoSyncing, setAutoSyncing] = useState(false);
  const handleRefreshRef = useRef<((opts?: { silent?: boolean }) => Promise<void>) | null>(null);
  const handleSyncRef = useRef<((backfill?: boolean, opts?: { silent?: boolean }) => Promise<void>) | null>(null);
  const dataRef = useRef<PerformanceDashboard | null>(null);
  dataRef.current = data;
  const authStatusRef = useRef<AnalyticsAuthStatus | null>(null);
  authStatusRef.current = authStatus;

  // Decide what to auto-run on entry/focus: a real eBay sync when the captured
  // traffic is behind eBay's report-lag floor (once per mount, skipped when
  // re-consent is needed), else a cheap recompute when the dashboard cache is stale.
  // Reads only refs, so it's stable across renders.
  const autoRefresh = useCallback((d: PerformanceDashboard | null) => {
    if (refreshingRef.current || syncingRef.current || autoInFlight.current) return;
    const behindFloor = !!d && d.metrics_stale_days != null && d.metrics_stale_days > EBAY_METRICS_LAG_DAYS;
    if (behindFloor && !autoSyncTriedRef.current && !authStatusRef.current?.needs_reconsent) {
      autoSyncTriedRef.current = true;
      autoInFlight.current = true;
      Promise.resolve(handleSyncRef.current?.(false, { silent: true })).finally(() => {
        autoInFlight.current = false;
      });
    } else if (d && !isAuditFresh(d.computed_at)) {
      autoInFlight.current = true;
      Promise.resolve(handleRefreshRef.current?.({ silent: true })).finally(() => {
        autoInFlight.current = false;
      });
    }
  }, []);

  // Re-compute when the user returns to the browser tab, if the dashboard went
  // stale while they were away. Only when one already exists (a null dashboard
  // means analytics were never synced — recompute can't help; Sync stays manual).
  useRevalidateOnFocus(() => {
    // Returning after being away can warrant a fresh eBay sync again.
    autoSyncTriedRef.current = false;
    autoRefresh(dataRef.current);
  }, !!visible);

  // Load cached dashboard + probe analytics auth on first reveal. The auth
  // probe is a live eBay round-trip (seconds when the token refreshes) — keep
  // it off the loading path so the dashboard renders as soon as the cached
  // payload lands; the re-consent banner just appears when the probe resolves.
  useEffect(() => {
    if (!visible) return;
    let cancelled = false;
    setLoading(true);
    getCachedPerformanceAnalytics()
      .then((cached) => {
        if (cancelled) return;
        if (cached) setData(cached);
        // On entry: pull a fresh eBay sync if the captured traffic is behind eBay's
        // floor, else just recompute a stale dashboard. A null cache means analytics
        // were never synced — recompute can't help, so the user must Sync manually.
        if (cached) autoRefresh(cached);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    checkAnalyticsAuth()
      .then(setAuthStatus)
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [visible, autoRefresh]);

  const handleRefresh = useCallback(
    async (opts?: { silent?: boolean }) => {
      setRefreshing(true);
      try {
        const fresh = await getPerformanceAnalytics(range);
        setData(fresh);
      } catch {
        if (!opts?.silent) showToast("Failed to compute analytics", "error");
      } finally {
        setRefreshing(false);
      }
    },
    [range, showToast]
  );
  handleRefreshRef.current = handleRefresh;

  const handleSync = useCallback(
    async (backfill = false, opts?: { silent?: boolean }) => {
      setSyncing(true);
      if (opts?.silent) setAutoSyncing(true);
      try {
        const result = await syncAnalytics(backfill);
        if (!opts?.silent) {
          showToast(
            `Synced ${result.listings} listings${result.backfilled ? ` · backfilled ${result.account_days}d` : ""}`,
            "success"
          );
        }
        setAuthStatus({ connected: true, needs_reconsent: false });
        await handleRefresh({ silent: opts?.silent });
      } catch (e) {
        if (!opts?.silent) {
          const msg = e instanceof ApiError && e.status === 403 ? "Re-consent required for analytics" : "Sync failed";
          showToast(msg, "error");
        }
        const auth = await checkAnalyticsAuth().catch(() => null);
        if (auth) setAuthStatus(auth);
      } finally {
        setSyncing(false);
        setAutoSyncing(false);
      }
    },
    [handleRefresh, showToast]
  );
  handleSyncRef.current = handleSync;

  // --- Diagnosis grouping ---

  const diagnoses = useMemo(() => {
    const all = data?.diagnoses ?? [];
    return diagnosisFilter === "all" ? all : all.filter((d) => d.diagnosis === diagnosisFilter);
  }, [data, diagnosisFilter]);

  const diagnosisCount = useCallback(
    (key: DiagnosisCode | "all") => {
      const all = data?.diagnoses ?? [];
      return key === "all" ? all.length : all.filter((d) => d.diagnosis === key).length;
    },
    [data]
  );

  const loadTrend = useCallback(
    async (itemId: string) => {
      if (trendCache[itemId]) return;
      try {
        const { series } = await getListingTrend(itemId);
        setTrendCache((prev) => ({ ...prev, [itemId]: series }));
      } catch {
        setTrendCache((prev) => ({ ...prev, [itemId]: [] }));
      }
    },
    [trendCache]
  );

  // --- Actions ---

  const dropFromList = useCallback((ids: Set<string>) => {
    setData((prev) => {
      if (!prev) return prev;
      const diagnoses = prev.diagnoses.filter((d) => !ids.has(d.item_id));
      // The aging panel renders aging.dead_stock, a separate list — drop acted-on
      // rows there too, or they'd linger on screen after a successful action.
      if (!prev.aging) return { ...prev, diagnoses };
      const removed = prev.aging.dead_stock.filter((d) => ids.has(d.item_id));
      const dead_stock = prev.aging.dead_stock.filter((d) => !ids.has(d.item_id));
      return {
        ...prev,
        diagnoses,
        aging: {
          ...prev.aging,
          dead_stock,
          dead_stock_count: Math.max(0, prev.aging.dead_stock_count - removed.length),
          dead_stock_value: Math.max(0, prev.aging.dead_stock_value - removed.reduce((s, d) => s + (d.price ?? 0), 0)),
        },
      };
    });
  }, []);

  // Re-index / relist run through the shared useListingActions hook so they
  // behave identically here, on Listing Health, and on the Refresher page
  // (same dead-stock relist guard, confirm modal, toasts, cooldown).
  const toActionRows = useCallback(
    (rows: ListingDiagnosis[]): ListingActionRow[] =>
      rows.map((r) => ({
        item_id: r.item_id,
        name: r.card_name || r.title || r.item_id,
        set: r.set_name ?? undefined,
        image_url: r.image_url ?? undefined,
      })),
    []
  );

  const actions = useListingActions(showToast, {
    onReindexed: (ids) => dropFromList(new Set(ids)),
    onRelisted: (results) => {
      const refreshed = results.filter((r) => r.status === "refreshed").map((r) => r.item_id);
      if (refreshed.length) dropFromList(new Set(refreshed));
    },
  });

  const runDropPrice = useCallback(
    async (rows: ListingDiagnosis[]) => {
      const drops = rows
        .filter((r) => r.suggested_price && r.suggested_price > 0)
        .map((r) => ({ item_id: r.item_id, new_price: r.suggested_price as number }));
      if (!drops.length) {
        showToast("No suggested prices available", "error");
        return;
      }
      setApplying(true);
      let ok = 0;
      const succeeded = new Set<string>();
      await batchOp(drops, dropPrices, {
        onProgress: (d, t) => setApplyProgress(`Dropping prices... ${d} / ${t}`),
        onBatchDone: (res) => {
          ok += res.applied;
          (res.results || []).filter((r) => r.status === "applied").forEach((r) => succeeded.add(r.item_id));
        },
      });
      if (ok > 0) {
        showToast(`Dropped price on ${ok} listing${ok > 1 ? "s" : ""}`, "success");
        dropFromList(succeeded);
      }
      setApplying(false);
      setApplyProgress(null);
    },
    [dropFromList, showToast]
  );

  const runSendOffer = useCallback(
    async (rows: ListingDiagnosis[], discountPct?: number) => {
      const ids = rows.map((r) => r.item_id);
      // Default the discount to the rows' market-scaled suggestion (5–15%),
      // not a flat 10%, so overpriced watchers get a bigger nudge.
      let pct = discountPct ?? 10;
      if (discountPct == null) {
        const pcts = rows.map((r) => r.suggested_discount_pct).filter((v): v is number => typeof v === "number");
        if (pcts.length) {
          const avg = Math.round(pcts.reduce((a, b) => a + b, 0) / pcts.length);
          pct = Math.min(15, Math.max(5, avg));
        }
      }
      setApplying(true);
      setApplyProgress(`Sending ${pct}% offers to watchers...`);
      try {
        const res = await sendOfferToWatchers(ids, pct);
        if (res.sent > 0) {
          showToast(`Sent ${res.sent} offer${res.sent > 1 ? "s" : ""} at ${pct}% off`, "success");
          dropFromList(new Set(res.results.filter((r) => r.status === "sent").map((r) => r.item_id)));
        }
        if (res.errors > 0) showToast(`${res.errors} offer${res.errors > 1 ? "s" : ""} failed`, "error");
      } catch {
        showToast("Failed to send offers", "error");
      } finally {
        setApplying(false);
        setApplyProgress(null);
      }
    },
    [dropFromList, showToast]
  );

  // Optimize titles/specifics — shared preview→apply flow (also used by Listing
  // Health). Applied rows drop out of the diagnosis/aging lists via dropFromList.
  const optimize = useOptimizeFlow({ showToast, onApplied: dropFromList, setApplying, setApplyProgress });
  const { fetchPreviews: openOptimizePreviews } = optimize;
  const runOptimize = useCallback(
    (rows: ListingDiagnosis[]) => openOptimizePreviews(rows.map((r) => r.item_id)),
    [openOptimizePreviews]
  );

  const [backfilling, setBackfilling] = useState(false);

  const runBackfillMarket = useCallback(async () => {
    setBackfilling(true);
    try {
      const res = await runMarketBackfill();
      showToast(
        res.stamped > 0
          ? `Stamped ${res.stamped} sold items with market prices (${res.unresolved} unresolved)`
          : "No sold items could be matched to market prices",
        res.stamped > 0 ? "success" : "error"
      );
      if (res.stamped > 0) await handleRefresh();
    } catch {
      showToast("Market backfill failed", "error");
    } finally {
      setBackfilling(false);
    }
  }, [handleRefresh, showToast]);

  const [syncingFees, setSyncingFees] = useState(false);

  const runSyncFinances = useCallback(async () => {
    setSyncingFees(true);
    try {
      const res = await syncFinances(365);
      showToast(`Synced fees for ${res.orders_updated} orders`, "success");
      await handleRefresh();
    } catch (e) {
      const msg =
        e instanceof ApiError && e.status === 403
          ? "Re-consent required — reconnect eBay in Settings to enable fee data"
          : "Fee sync failed";
      showToast(msg, "error");
    } finally {
      setSyncingFees(false);
    }
  }, [handleRefresh, showToast]);

  const onRepriceDone = useCallback(
    async (updated: number) => {
      showToast(`Updated ${updated} listing price${updated === 1 ? "" : "s"}`, "success");
      await handleRefresh();
    },
    [handleRefresh, showToast]
  );

  const runAction = useCallback(
    (action: RowAction, rows: ListingDiagnosis[]) => {
      if (!rows.length) return;
      switch (action) {
        case "reindex":
          return actions.reindex(toActionRows(rows));
        case "relist":
          return actions.relist(toActionRows(rows));
        case "drop_price":
          return runDropPrice(rows);
        case "send_offer":
          return runSendOffer(rows);
        case "optimize":
          return runOptimize(rows);
      }
    },
    [actions, toActionRows, runDropPrice, runSendOffer, runOptimize]
  );

  return {
    data,
    loading,
    refreshing,
    syncing,
    autoSyncing,
    syncStatus,
    authStatus,
    range,
    setRange,
    segmentDim,
    setSegmentDim,
    diagnosisFilter,
    setDiagnosisFilter,
    diagnoses,
    diagnosisCount,
    applying: applying || actions.applying,
    applyProgress: applyProgress ?? actions.progress,
    // Relist confirmation (shared) — PerformanceView renders RefreshConfirmModal.
    pendingRelist: actions.pendingRelist,
    confirmRelist: actions.confirmRelist,
    cancelRelist: actions.cancelRelist,
    previews: optimize.previews,
    trendCache,
    toast,
    showToast,
    handleRefresh,
    handleSync,
    loadTrend,
    runAction,
    applyOptimize: optimize.applyFixes,
    backfilling,
    runBackfillMarket,
    syncingFees,
    runSyncFinances,
    onRepriceDone,
    dismissPreviews: optimize.dismissPreviews,
  };
}
