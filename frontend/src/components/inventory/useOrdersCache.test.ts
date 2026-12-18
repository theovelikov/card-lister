import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const getOrdersMock = vi.fn();
vi.mock("@/lib/api", () => ({
  getOrders: (...args: unknown[]) => getOrdersMock(...args),
}));

import { useOrdersCache } from "./useOrdersCache";

const showToast = vi.fn();

function payload(stale: boolean, count = 2) {
  return {
    orders: Array.from({ length: count }, (_, i) => ({ order_id: `o${i}`, status: "SHIPPED" })),
    total: count,
    stale,
    sync: { auto_sold: 0, reverted: 0, skipped: 0, warnings: [] },
  };
}

describe("useOrdersCache", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    sessionStorage.clear();
    getOrdersMock.mockReset();
    showToast.mockReset();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("shows loading on first load with no cache", async () => {
    getOrdersMock.mockResolvedValue(payload(false));
    const { result } = renderHook(() => useOrdersCache(showToast));
    expect(result.current.loading).toBe(true);
    await act(async () => {
      await result.current.loadOrders();
    });
    expect(result.current.loading).toBe(false);
    expect(result.current.refreshing).toBe(false);
    expect(result.current.orders).toHaveLength(2);
  });

  it("keeps refreshing=true across poll gaps while server reports stale", async () => {
    sessionStorage.setItem("orders-cache", JSON.stringify({ orders: payload(false).orders, sync: null }));
    getOrdersMock.mockResolvedValue(payload(true));
    const { result } = renderHook(() => useOrdersCache(showToast));

    await act(async () => {
      await result.current.loadOrders();
    });
    // Fetch resolved but server is still syncing in the background: the
    // indicator must stay on during the gap between polls.
    expect(result.current.refreshing).toBe(true);

    // Next poll also stale — still on.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(result.current.refreshing).toBe(true);

    // Server finishes: fresh response turns the indicator off.
    getOrdersMock.mockResolvedValue(payload(false, 3));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000);
    });
    expect(result.current.refreshing).toBe(false);
    expect(result.current.orders).toHaveLength(3);
  });

  it("polls with capped backoff until fresh", async () => {
    sessionStorage.setItem("orders-cache", JSON.stringify({ orders: payload(false).orders, sync: null }));
    getOrdersMock.mockResolvedValue(payload(true));
    const { result } = renderHook(() => useOrdersCache(showToast));

    await act(async () => {
      await result.current.loadOrders();
    });
    const callsAfterFirst = getOrdersMock.mock.calls.length;

    // Long server sync: advance well past the old 3-poll/12s cutoff.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(getOrdersMock.mock.calls.length).toBeGreaterThan(callsAfterFirst + 3);
    expect(result.current.refreshing).toBe(true);
  });

  it("never asks the server for orders while eBay is not connected", async () => {
    getOrdersMock.mockRejectedValue(new Error('API error 502: {"detail":"Not connected to eBay"}'));
    const { result } = renderHook(() => useOrdersCache(showToast, false));

    expect(result.current.loading).toBe(false);
    await act(async () => {
      await result.current.loadOrders(true);
    });
    expect(getOrdersMock).not.toHaveBeenCalled();
    expect(showToast).not.toHaveBeenCalled();
    expect(result.current.orders).toHaveLength(0);
  });

  it("starts loading once eBay is connected", async () => {
    getOrdersMock.mockResolvedValue(payload(false));
    const { result, rerender } = renderHook(({ enabled }) => useOrdersCache(showToast, enabled), {
      initialProps: { enabled: false },
    });
    rerender({ enabled: true });
    await act(async () => {
      await result.current.loadOrders();
    });
    expect(getOrdersMock).toHaveBeenCalledTimes(1);
    expect(result.current.orders).toHaveLength(2);
  });

  it("turns indicator off when a poll errors", async () => {
    sessionStorage.setItem("orders-cache", JSON.stringify({ orders: payload(false).orders, sync: null }));
    getOrdersMock.mockResolvedValue(payload(true));
    const { result } = renderHook(() => useOrdersCache(showToast));

    await act(async () => {
      await result.current.loadOrders();
    });
    expect(result.current.refreshing).toBe(true);

    getOrdersMock.mockRejectedValue(new Error("boom"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000);
    });
    expect(result.current.refreshing).toBe(false);
  });
});
