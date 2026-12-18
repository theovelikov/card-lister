import { getOrders } from "@/lib/api";
import type { Order, OrderSyncInfo } from "@/types";
import { useCallback, useEffect, useRef, useState } from "react";

// When the server returns stale-but-cached orders (revalidating in the
// background), keep polling until it reports fresh. The server-side sync can
// take minutes (full eBay fetch + inventory sync), so back off but don't give
// up early — bailing while still stale kills the loading indicator mid-sync.
const REVALIDATE_DELAY_MS = 4000;
const REVALIDATE_MAX_DELAY_MS = 15000;
const MAX_REVALIDATIONS = 40;

function revalidateDelay(attempt: number): number {
  return Math.min(REVALIDATE_DELAY_MS * (attempt + 1), REVALIDATE_MAX_DELAY_MS);
}

// ---------------------------------------------------------------------------
// sessionStorage helpers for stale-while-revalidate
// ---------------------------------------------------------------------------
const ORDERS_CACHE_KEY = "orders-cache";

function readOrdersCache(): { orders: Order[]; sync: OrderSyncInfo | null } | null {
  try {
    const raw = sessionStorage.getItem(ORDERS_CACHE_KEY);
    if (!raw) return null;
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

function writeOrdersCache(orders: Order[], sync: OrderSyncInfo | null): void {
  try {
    sessionStorage.setItem(ORDERS_CACHE_KEY, JSON.stringify({ orders, sync }));
  } catch {
    /* quota exceeded */
  }
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

export function useOrdersCache(showToast: (message: string, type: "success" | "error") => void, enabled = true) {
  const cached = readOrdersCache();
  const hasCachedRef = useRef(!!cached);
  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;
  const [orders, setOrders] = useState<Order[]>(cached?.orders ?? []);
  const [syncInfo, setSyncInfo] = useState<OrderSyncInfo | null>(cached?.sync ?? null);
  const [loading, setLoading] = useState(!cached);
  const [refreshing, setRefreshing] = useState(false);
  // True while the server is revalidating in the background (it served stale
  // cached orders instantly, so `refreshing` alone flips off too fast to see).
  const [revalidating, setRevalidating] = useState(false);
  const revalidateTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const loadOrders = useCallback(
    async (force = false, revalidateAttempt = 0) => {
      if (!enabledRef.current) return;
      const hasCached = hasCachedRef.current;
      if (!hasCached) setLoading(true);
      else setRefreshing(true);
      try {
        const data = await getOrders(30, force);
        const newOrders = data.orders ?? [];
        const newSync = data.sync ?? null;
        setOrders(newOrders);
        setSyncInfo(newSync);
        writeOrdersCache(newOrders, newSync);
        hasCachedRef.current = true;
        // Server is revalidating in the background — poll again shortly to
        // pick up the fresh data, bounded so we don't poll forever.
        if (data.stale && revalidateAttempt < MAX_REVALIDATIONS) {
          setRevalidating(true);
          if (revalidateTimer.current) clearTimeout(revalidateTimer.current);
          revalidateTimer.current = setTimeout(() => {
            loadOrders(false, revalidateAttempt + 1);
          }, revalidateDelay(revalidateAttempt));
        } else {
          setRevalidating(false);
        }
      } catch (e) {
        setRevalidating(false);
        if (!hasCached) {
          showToast(e instanceof Error ? e.message : "Failed to fetch orders", "error");
          setOrders([]);
        }
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [showToast]
  );

  // Cancel any pending revalidation poll on unmount.
  useEffect(
    () => () => {
      if (revalidateTimer.current) clearTimeout(revalidateTimer.current);
    },
    []
  );

  return {
    orders,
    syncInfo,
    loading: enabled && loading,
    refreshing: refreshing || revalidating,
    loadOrders,
  } as const;
}
