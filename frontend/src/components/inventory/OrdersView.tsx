import { useAppInfo } from "@/hooks/useAppInfo";
import { useRevalidateOnFocus } from "@/hooks/useRevalidateOnFocus";
import { useToast } from "@/hooks/useToast";
import type { Order } from "@/types";
import { Check, ExternalLink, Loader2, Printer, Search, ShoppingBag, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { buildFulfillmentDocsHtml } from "./buildPackingSlipHtml";
import { LabelPrinterBadge, LabelPrintProgress } from "./LabelPrinterStatus";
import { OrderCard } from "./OrderCard";
import { PullSheetPanel } from "./PullSheetPanel";
import { RefreshButton } from "./RefreshButton";
import { Toast } from "./Toast";
import { useOrdersCache } from "./useOrdersCache";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

type OrderStatusFilter = "all" | "AWAITING_SHIPMENT" | "SHIPPED" | "CANCELLED" | "PAYMENT_PENDING";

const ORDER_TABS: { key: OrderStatusFilter; label: string }[] = [
  { key: "all", label: "All" },
  { key: "AWAITING_SHIPMENT", label: "Awaiting Shipment" },
  { key: "SHIPPED", label: "Shipped" },
  { key: "CANCELLED", label: "Cancelled" },
  { key: "PAYMENT_PENDING", label: "Pending" },
];

/** Card count for a print subtitle, matching the pull sheet: one row per location. */
function countPullCards(orders: Order[]): number {
  return orders.reduce(
    (cards, order) => cards + order.line_items.reduce((n, li) => n + (li.storage_locations?.length || 1), 0),
    0
  );
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export function OrdersView({ visible = true }: { visible?: boolean }) {
  const { info, loaded } = useAppInfo();
  const ebayConnected = info.ebay.connected;
  const ordersEnabled = loaded && ebayConnected;
  const { toast, showToast } = useToast();

  const { orders, syncInfo, loading, refreshing, loadOrders } = useOrdersCache(showToast, ordersEnabled);
  const [statusFilter, setStatusFilter] = useState<OrderStatusFilter>("AWAITING_SHIPMENT");
  const [customerSearch, setCustomerSearch] = useState("");
  const [printPanel, setPrintPanel] = useState<{ html: string; title: string; subtitle: string } | null>(null);
  const [selectedOrderIds, setSelectedOrderIds] = useState<Set<string>>(new Set());

  useEffect(() => {
    if (ordersEnabled) loadOrders();
  }, [ordersEnabled, loadOrders]);

  // Reload (cheap, cache-backed stale-while-revalidate) when re-entering the
  // tab, so new orders show up without a manual Refresh click.
  const mountedRef = useRef(false);
  useEffect(() => {
    if (!mountedRef.current) {
      mountedRef.current = true;
      return;
    }
    if (visible) loadOrders();
  }, [visible, loadOrders]);

  // Also reload when the user returns to the browser tab (cheap SWR), guarded so
  // it doesn't stack on an in-flight load.
  const busyRef = useRef(false);
  busyRef.current = loading || refreshing;
  useRevalidateOnFocus(() => {
    if (!busyRef.current) loadOrders();
  }, !!visible);

  // The eBay extension emits this only after it captures the post-purchase
  // label PDF and refreshes the backend order cache.
  useEffect(() => {
    const onEbayLabelPurchased = (event: MessageEvent) => {
      if (event.origin !== "https://www.ebay.com" || event.data?.source !== "pcl-ebay-label-purchased") return;
      loadOrders(true);
    };
    window.addEventListener("message", onEbayLabelPurchased);
    return () => window.removeEventListener("message", onEbayLabelPurchased);
  }, [loadOrders]);

  const awaitingOrders = useMemo(() => orders.filter((o) => o.status === "AWAITING_SHIPMENT"), [orders]);
  const visibleOrders = useMemo(() => {
    const query = customerSearch.trim().toLocaleLowerCase();
    return orders.filter((order) => {
      if (statusFilter !== "all" && order.status !== statusFilter) return false;
      if (!query) return true;
      return [order.buyer_name, order.ship_to_name].some((name) => name?.toLocaleLowerCase().includes(query));
    });
  }, [customerSearch, orders, statusFilter]);
  // The Shipped tab is ~942 orders; OrderCard is a tall expandable card, so
  // rendering them all is tens of thousands of nodes. Bound it and let the
  // user extend — the status filter and search are the real navigation.
  const ORDER_PAGE = 40;
  const [orderLimit, setOrderLimit] = useState(ORDER_PAGE);
  useEffect(() => setOrderLimit(ORDER_PAGE), [statusFilter, customerSearch]);
  const shownOrders = useMemo(() => visibleOrders.slice(0, orderLimit), [visibleOrders, orderLimit]);

  const selectedAwaitingIds = useMemo(
    () => awaitingOrders.map((order) => order.order_id).filter((id) => selectedOrderIds.has(id)),
    [awaitingOrders, selectedOrderIds]
  );
  const allAwaitingSelected = awaitingOrders.length > 0 && selectedAwaitingIds.length === awaitingOrders.length;

  // Shipped tab: re-pull the checked orders, or every order the tab shows.
  // Buying the eBay label flips an order to SHIPPED before its cards are pulled.
  const shippedTabOrders = useMemo(
    () => (statusFilter === "SHIPPED" ? visibleOrders : []),
    [statusFilter, visibleOrders]
  );
  const selectedShippedOrders = useMemo(
    () => shippedTabOrders.filter((order) => selectedOrderIds.has(order.order_id)),
    [shippedTabOrders, selectedOrderIds]
  );
  const shippedPullOrders = selectedShippedOrders.length > 0 ? selectedShippedOrders : shippedTabOrders;
  const allShippedSelected = shippedTabOrders.length > 0 && selectedShippedOrders.length === shippedTabOrders.length;

  const toggleAllShipped = useCallback(() => {
    setSelectedOrderIds((current) => {
      const next = new Set(current);
      if (shippedTabOrders.every((order) => next.has(order.order_id))) {
        shippedTabOrders.forEach((order) => next.delete(order.order_id));
      } else {
        shippedTabOrders.forEach((order) => next.add(order.order_id));
      }
      return next;
    });
  }, [shippedTabOrders]);

  const handleShippedPullSheet = useCallback(() => {
    if (shippedPullOrders.length === 0) return;
    setPrintPanel({
      html: buildFulfillmentDocsHtml(shippedPullOrders),
      title: "Shipped Orders — Pull Sheet + Packing Slips",
      subtitle: `${shippedPullOrders.length} orders · ${countPullCards(shippedPullOrders)} cards`,
    });
  }, [shippedPullOrders]);

  const toggleOrderSelection = useCallback((orderId: string) => {
    setSelectedOrderIds((current) => {
      const next = new Set(current);
      if (next.has(orderId)) next.delete(orderId);
      else next.add(orderId);
      return next;
    });
  }, []);

  const toggleAllAwaiting = useCallback(() => {
    setSelectedOrderIds((current) => {
      const next = new Set(current);
      if (awaitingOrders.every((order) => next.has(order.order_id))) {
        awaitingOrders.forEach((order) => next.delete(order.order_id));
      } else {
        awaitingOrders.forEach((order) => next.add(order.order_id));
      }
      return next;
    });
  }, [awaitingOrders]);

  const openEbayBulkShipping = useCallback(() => {
    if (selectedAwaitingIds.length === 0) return;
    const ids = selectedAwaitingIds.map(encodeURIComponent).join(",");
    // Keep the PCL marker in the fragment: eBay canonicalizes the query string
    // during startup, but browser fragments survive those redirects.
    // Keep the opener so the extension can tell this Orders view that eBay
    // produced the post-purchase label. The message uses an exact target origin.
    window.open(`https://www.ebay.com/ship/bulk?t=${ids}#pcl=1`, "_blank");
  }, [selectedAwaitingIds]);

  const handlePackingSlips = useCallback(() => {
    setPrintPanel((prev) =>
      prev
        ? null
        : {
            html: buildFulfillmentDocsHtml(awaitingOrders),
            title: "eBay Fulfillment Docs — Pull Sheet + Packing Slips",
            subtitle: `${awaitingOrders.length} orders · ${countPullCards(awaitingOrders)} cards`,
          }
    );
  }, [awaitingOrders]);

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 size={24} className="animate-spin text-content-muted" />
      </div>
    );
  }

  if (orders.length === 0) {
    return (
      <div className="mx-auto max-w-lg py-16 text-center">
        <ShoppingBag size={32} className="mx-auto mb-4 text-content-muted" />
        <h2 className="text-xl font-bold text-content-primary">No recent orders</h2>
        <p className="mt-2 text-sm text-content-muted">
          {ebayConnected
            ? "Orders from the last 30 days will appear here."
            : "Connect your eBay account and your orders from the last 30 days will appear here."}
        </p>
        {ebayConnected ? (
          <RefreshButton
            onClick={() => loadOrders(true)}
            loading={refreshing}
            variant="secondary"
            size="sm"
            className="mt-4"
          />
        ) : (
          <Link to="/settings/ebay" className="btn-secondary mt-4">
            Connect eBay
          </Link>
        )}
        <Toast toast={toast} />
      </div>
    );
  }

  return (
    <>
      <LabelPrintProgress />

      {/* Sync banner */}
      {syncInfo && (syncInfo.auto_sold > 0 || syncInfo.reverted > 0) && (
        <div className="mb-3 flex items-center gap-2 rounded-lg border border-green-500/20 bg-green-500/5 px-3 py-2 text-xs text-green-600 dark:text-green-400">
          <Check size={13} />
          Auto-synced:
          {syncInfo.auto_sold > 0 && <span>{syncInfo.auto_sold} marked sold</span>}
          {syncInfo.auto_sold > 0 && syncInfo.reverted > 0 && <span>&middot;</span>}
          {syncInfo.reverted > 0 && <span>{syncInfo.reverted} reverted (cancelled)</span>}
        </div>
      )}

      {/* Status filter tabs */}
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          <div className="flex flex-wrap gap-1">
            {ORDER_TABS.map(({ key, label }) => {
              const count = key === "all" ? orders.length : orders.filter((o) => o.status === key).length;
              return (
                <button
                  key={key}
                  onClick={() => setStatusFilter(key)}
                  className={`min-h-9 rounded-md px-3 text-xs font-medium transition-colors md:min-h-0 md:py-1.5 ${
                    statusFilter === key
                      ? "bg-accent/15 text-accent"
                      : "text-content-tertiary hover:text-content-primary"
                  }`}
                >
                  {label}
                  {count > 0 && <span className="ml-1.5 font-mono text-[10px] opacity-70">{count}</span>}
                </button>
              );
            })}
          </div>
          <label className="group relative block w-full md:w-auto">
            <Search
              size={14}
              aria-hidden="true"
              className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-content-faint transition-colors group-focus-within:text-accent"
            />
            <input
              type="search"
              value={customerSearch}
              onChange={(event) => setCustomerSearch(event.target.value)}
              placeholder="Search customer"
              aria-label="Search orders by customer"
              className="h-11 w-full rounded-lg border border-border bg-inset/60 pl-9 pr-8 text-base text-content-primary outline-none transition-colors placeholder:text-content-faint focus:border-accent/60 focus:ring-2 focus:ring-accent/10 md:h-8 md:w-52 md:text-xs"
            />
            {customerSearch && (
              <button
                type="button"
                onClick={() => setCustomerSearch("")}
                aria-label="Clear customer search"
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-content-faint transition-colors hover:bg-surface hover:text-content-primary"
              >
                <X size={13} />
              </button>
            )}
          </label>
          {refreshing && (
            <span
              role="status"
              aria-live="polite"
              className="inline-flex items-center gap-1.5 text-xs text-content-muted"
            >
              <Loader2 size={13} className="animate-spin" />
              Refreshing
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <LabelPrinterBadge />
          {statusFilter !== "SHIPPED" && awaitingOrders.length > 0 && (
            <button
              onClick={handlePackingSlips}
              title="Print the pull sheet and one packing-slip page per buyer/address"
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                printPanel ? "bg-accent/25 text-accent" : "bg-accent text-white hover:bg-accent/90"
              }`}
            >
              <Printer size={13} />
              Print fulfillment docs
            </button>
          )}
          <RefreshButton onClick={() => loadOrders(true)} loading={refreshing} variant="secondary" size="sm" />
        </div>
      </div>

      {statusFilter === "SHIPPED" && shippedTabOrders.length > 0 && (
        <div className="mb-4 flex items-center gap-3 border-b border-border/60 px-1 pb-3">
          <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-content-tertiary transition-colors hover:text-content-primary">
            <input
              type="checkbox"
              checked={allShippedSelected}
              onChange={toggleAllShipped}
              className="h-5 w-5 rounded border-border accent-accent md:h-3.5 md:w-3.5"
            />
            Select all
          </label>
          <button
            onClick={handleShippedPullSheet}
            title={
              selectedShippedOrders.length > 0
                ? "Print the pull sheet and packing slips for the checked orders"
                : "Print the pull sheet and packing slips for every order listed here"
            }
            className="inline-flex min-h-11 items-center gap-1.5 rounded-lg bg-accent px-3 text-xs font-semibold text-white transition-colors hover:bg-accent/90 md:min-h-0 md:py-1.5"
          >
            <Printer size={13} />
            Print fulfillment docs
            <span className="rounded bg-white/15 px-1.5 font-mono text-[10px]">{shippedPullOrders.length}</span>
          </button>
        </div>
      )}

      {/* Selection actions live close to the awaiting-order list. */}
      {statusFilter !== "SHIPPED" && awaitingOrders.length > 0 && (
        <div className="mb-4 flex items-center gap-3 border-b border-border/60 px-1 pb-3">
          <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-content-tertiary transition-colors hover:text-content-primary">
            <input
              type="checkbox"
              checked={allAwaitingSelected}
              onChange={toggleAllAwaiting}
              className="h-5 w-5 rounded border-border accent-accent md:h-3.5 md:w-3.5"
            />
            Select all
          </label>
          <button
            onClick={openEbayBulkShipping}
            disabled={selectedAwaitingIds.length === 0}
            title={
              selectedAwaitingIds.length > 0
                ? "Open selected orders in eBay bulk shipping"
                : "Select at least one awaiting order"
            }
            className="inline-flex min-h-11 items-center gap-1.5 rounded-lg bg-blue-600 px-3 text-xs font-semibold text-white transition-colors hover:bg-blue-500 disabled:cursor-not-allowed disabled:bg-content-muted/15 disabled:text-content-faint md:min-h-0 md:py-1.5"
          >
            <ExternalLink size={13} />
            Ship on eBay
            <span className="rounded bg-white/15 px-1.5 font-mono text-[10px]">{selectedAwaitingIds.length}</span>
          </button>
        </div>
      )}

      {/* Combined pull-sheet and per-buyer/address packing-slip print preview */}
      {printPanel && (
        <PullSheetPanel
          html={printPanel.html}
          title={printPanel.title}
          subtitle={printPanel.subtitle}
          onClose={() => setPrintPanel(null)}
        />
      )}

      <div className="space-y-3">
        {shownOrders.map((order) => (
          <OrderCard
            key={order.order_id}
            order={order}
            showToast={showToast}
            selected={selectedOrderIds.has(order.order_id)}
            onToggleSelected={() => toggleOrderSelection(order.order_id)}
          />
        ))}
        {visibleOrders.length > orderLimit && (
          <button
            onClick={() => setOrderLimit((n) => n + ORDER_PAGE)}
            className="min-h-11 w-full rounded-xl border border-border bg-surface/40 px-4 text-sm font-medium text-content-secondary hover:bg-elevated"
          >
            Show more ({(visibleOrders.length - orderLimit).toLocaleString()} remaining)
          </button>
        )}
        {visibleOrders.length === 0 && (
          <div className="rounded-xl border border-dashed border-border bg-surface/40 px-6 py-12 text-center">
            <Search size={22} className="mx-auto mb-3 text-content-faint" />
            <p className="text-sm font-medium text-content-secondary">No matching customers</p>
            <p className="mt-1 text-xs text-content-muted">Try another name or switch the order status.</p>
          </div>
        )}
      </div>

      <Toast toast={toast} />
    </>
  );
}
