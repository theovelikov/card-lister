import { useAppInfo } from "@/hooks/useAppInfo";
import {
  armFulfillmentRun,
  armTcgplayerShipping,
  claimPullSheetPrint,
  getFulfillmentRun,
  getLatestFulfillmentRun,
  getTcgplayerOrders,
  getTcgplayerShippingRun,
  importTcgplayerPullSheet,
  markTcgplayerShipped,
  releasePullSheetPrint,
  type FulfillmentRun,
  type TcgplayerOrder,
} from "@/lib/api";
import { printHtml } from "@/lib/browserPrint";
import { compareNatural } from "@/lib/sort";
import type { PullSheetImportResult, PullSheetItem } from "@/types";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  FileText,
  Loader2,
  MapPin,
  Package,
  Printer,
  Truck,
  Upload,
  X,
  Zap,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { buildTcgPullSheetHtml } from "./buildTcgPullSheetHtml";
import { PullSheetUploadHistory } from "./PullSheetUploadHistory";

// The TCGplayer Seller Portal Orders page. The exact path is unconfirmed from
// here — the newer Seller Portal is on sellerportal.tcgplayer.com; update this
// if the live Orders URL differs. Opened WITHOUT noopener so the extension can
// close the tab when done and land the user back in the app.
const TCG_ORDERS_URL =
  "https://sellerportal.tcgplayer.com/orders?orderStatuses=ReadyToShip&fulfillmentTypes=Normal&fulfillmentTypes=InStore&searchRange=LastThreeMonths&page=1&size=100&sortBy=orderDate,asc&qfid=Ready-to-Ship";

export default function TcgplayerPullSheetView({ onInventoryChange }: { onInventoryChange?: () => void } = {}) {
  const { devMode } = useAppInfo();
  const [result, setResult] = useState<PullSheetImportResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [printOpen, setPrintOpen] = useState(false);
  const [shipping, setShipping] = useState(false);
  const [printing, setPrinting] = useState(false);
  const [orders, setOrders] = useState<TcgplayerOrder[]>([]);
  const [selectedOrders, setSelectedOrders] = useState<Set<string>>(new Set());
  const [historyKey, setHistoryKey] = useState(0);
  const [run, setRun] = useState<FulfillmentRun | null>(null);
  const [arming, setArming] = useState(false);
  const [fulfillError, setFulfillError] = useState<string | null>(null);
  const [showShipped, setShowShipped] = useState(false);
  const [shippedNote, setShippedNote] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const autoPrintRunRef = useRef<string | null>(null);

  const refreshOrders = useCallback(async () => {
    try {
      const data = await getTcgplayerOrders();
      setOrders(data.orders);
    } catch {
      // The upload workflow remains usable if the ledger refresh fails.
    }
  }, []);

  useEffect(() => {
    void refreshOrders();
  }, [refreshOrders, historyKey]);

  const stopPolling = useCallback(() => {
    if (pollRef.current !== null) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  useEffect(() => stopPolling, [stopPolling]);

  // Print a completed run's pull sheet, exactly once, no matter which tab (or
  // which trigger — the live poll or a mount-time reconcile) gets here first.
  // The backend claim is the cross-tab lock; on a print failure we release it so
  // a later mount/poll can retry. This is what keeps the pull sheet from being
  // dropped when the arming tab is reloaded or discarded mid-run.
  // Fires at 'imported', not 'done'. The pull sheet is what the operator is
  // standing there waiting for, and it is ready the moment the import lands —
  // holding it until the run is 'done' made them wait out the whole packing-slip
  // round-trip (up to 30s of staring at "Printing slips…") for no reason.
  const printPullSheetForRun = useCallback(async (target: FulfillmentRun) => {
    if (target.status !== "imported" && target.status !== "done") return;
    if (!target.result || target.pull_sheet_printed) return;
    if (autoPrintRunRef.current === target.run_id) return; // already in flight in this tab
    autoPrintRunRef.current = target.run_id;
    // Show what was fulfilled regardless of how the print itself goes.
    setResult(target.result);
    setPrintOpen(true);
    setHistoryKey((k) => k + 1);
    let claimed = false;
    try {
      claimed = await claimPullSheetPrint(target.run_id);
      if (!claimed) return; // another tab already printed it
      await printHtml(buildTcgPullSheetHtml(target.result));
    } catch (e) {
      if (claimed) {
        // Hand the print back so a later mount/poll can try again.
        await releasePullSheetPrint(target.run_id).catch(() => {});
      }
      setError(e instanceof Error ? e.message : "Printing failed");
    } finally {
      autoPrintRunRef.current = null;
    }
  }, []);

  const fulfillInFlight = run !== null && run.status !== "done" && run.status !== "error";
  const readyOrderIds = orders.filter((order) => order.status === "pulled").map((order) => order.order_id);
  const allReadySelected = readyOrderIds.length > 0 && readyOrderIds.every((orderId) => selectedOrders.has(orderId));

  // One-button fulfillment: arm a run, open the portal Orders tab (the extension
  // drives it), then poll the run so the result lands back here inline.
  const handleFulfill = useCallback(async () => {
    setArming(true);
    setFulfillError(null);
    setRun(null);
    stopPolling();
    try {
      const { run_id } = await armFulfillmentRun();
      setRun({
        run_id,
        status: "armed",
        orders_count: null,
        imported_count: null,
        slips_printed: null,
        pull_sheet_printed: null,
        error: null,
        updated_at: null,
        result: null,
      });
      window.open(TCG_ORDERS_URL, "_blank");
      // A run that stops reporting has to surface as a failure. This spinner
      // used to run forever whenever the Orders tab or the extension's worker
      // died mid-run, which reads as "the app is hung".
      const STALL_TICKS = 60; // 3 minutes at 3s
      let lastStatus = "";
      let stalledTicks = 0;
      pollRef.current = setInterval(async () => {
        try {
          const r = await getFulfillmentRun(run_id);
          setRun(r);
          if (r.status === lastStatus) stalledTicks += 1;
          else {
            lastStatus = r.status;
            stalledTicks = 0;
          }
          if (stalledTicks >= STALL_TICKS && r.status !== "done" && r.status !== "error") {
            stopPolling();
            setFulfillError(
              `The Orders tab stopped reporting at "${r.status}". Check the TCGplayer tab — ` +
                "anything already imported is safe, but the packing slips may not have printed."
            );
            return;
          }
          // Don't wait for 'done' — print the sheet the moment the import lands.
          if (r.status === "imported") await printPullSheetForRun(r);
          if (r.status === "done" || r.status === "error") {
            stopPolling();
            if (r.status === "done") {
              await printPullSheetForRun(r);
              onInventoryChange?.();
            }
          }
        } catch {
          // Transient (e.g. tab still working) — keep polling.
        }
      }, 3000);
    } catch (e) {
      setFulfillError(e instanceof Error ? e.message : "Couldn't start fulfillment");
    } finally {
      setArming(false);
    }
  }, [stopPolling, onInventoryChange, printPullSheetForRun]);

  // Reconcile on mount: if the latest run finished but its pull sheet never
  // printed — the arming tab was reloaded, discarded, or navigated away before
  // the poll caught 'done' — print it now. The claim keeps this from doubling up
  // with a still-live poll in another tab.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const latest = await getLatestFulfillmentRun();
        if (cancelled || !latest) return;
        if ((latest.status === "done" || latest.status === "imported") && latest.result && !latest.pull_sheet_printed) {
          await printPullSheetForRun(latest);
        }
      } catch {
        // A failed reconcile just means no recovery print; the app stays usable.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [printPullSheetForRun]);

  const handleFile = async (file: File) => {
    if (!file.name.endsWith(".csv")) {
      setError("Please upload a CSV file");
      return;
    }
    setLoading(true);
    setError(null);
    setResult(null);
    setPrintOpen(false);
    try {
      const data = await importTcgplayerPullSheet(file);
      setResult(data);
      setHistoryKey((k) => k + 1);
      onInventoryChange?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Import failed");
    } finally {
      setLoading(false);
    }
  };

  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer.files[0];
    if (file) handleFile(file);
  };

  const onFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) handleFile(file);
    e.target.value = "";
  };

  const handlePrint = useCallback(async () => {
    if (!result || printing) return;
    setPrinting(true);
    try {
      await printHtml(buildTcgPullSheetHtml(result));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Printing failed");
    } finally {
      setPrinting(false);
    }
  }, [result, printing]);

  const handleTogglePrintView = useCallback(() => {
    setPrintOpen((prev) => !prev);
  }, []);

  const handleMarkShipped = useCallback(async () => {
    const orderIds = [...selectedOrders];
    if (orderIds.length === 0) return;
    setShipping(true);
    setError(null);
    setShippedNote(null);
    try {
      const { run_id } = await armTcgplayerShipping(orderIds);
      window.open(TCG_ORDERS_URL, "_blank");
      for (let attempt = 0; attempt < 100; attempt += 1) {
        await new Promise((resolve) => setTimeout(resolve, 1500));
        const shippingRun = await getTcgplayerShippingRun(run_id);
        if (shippingRun.status === "error") throw new Error(shippingRun.error || "TCGplayer shipping failed");
        if (shippingRun.status === "done") {
          const skipped = shippingRun.unconfirmed ?? [];
          // These were never clicked, so they stay awaiting shipment. Say what
          // to check rather than quietly implying they shipped.
          setShippedNote(
            skipped.length
              ? `Left ${skipped.length} order${skipped.length === 1 ? "" : "s"} awaiting shipment — not found on the TCGplayer page (${skipped.join(", ")}). If you already shipped ${skipped.length === 1 ? "it" : "them"} by hand, mark ${skipped.length === 1 ? "it" : "them"} shipped here.`
              : null
          );
          setSelectedOrders(new Set());
          await refreshOrders();
          onInventoryChange?.();
          return;
        }
      }
      throw new Error("Timed out waiting for the TCGplayer Orders tab");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to mark shipped");
    } finally {
      setShipping(false);
    }
  }, [selectedOrders, onInventoryChange, refreshOrders]);

  // The escape hatch for orders shipped by hand on TCGplayer. The extension
  // deliberately refuses to ship what it can't see on the portal, which left
  // those orders stuck as 'pulled' forever with no way to close them out.
  const handleMarkShippedLocally = useCallback(async () => {
    const orderIds = [...selectedOrders];
    if (orderIds.length === 0) return;
    setShipping(true);
    setError(null);
    setShippedNote(null);
    try {
      await markTcgplayerShipped(orderIds);
      setSelectedOrders(new Set());
      await refreshOrders();
      onInventoryChange?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't mark those orders shipped");
    } finally {
      setShipping(false);
    }
  }, [selectedOrders, onInventoryChange, refreshOrders]);

  const readyOrders = orders.filter((order) => order.status === "pulled");
  const shippedOrders = orders.filter((order) => order.status === "shipped");
  const totalReadyCards = readyOrders.reduce((sum, order) => sum + order.card_count, 0);

  return (
    <div className="mx-auto max-w-5xl space-y-3">
      {/* Hero — the one-button flow, which becomes a live progress tracker mid-run */}
      {devMode && (
        <section className="overflow-hidden rounded-2xl border border-purple-500/15 bg-gradient-to-br from-purple-500/[0.08] via-surface to-surface">
          {fulfillInFlight && run ? (
            <FulfillmentSteps run={run} />
          ) : (
            <div className="flex flex-col gap-4 p-5 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-start gap-3.5">
                <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-purple-500/15 text-purple-300">
                  <Zap size={20} />
                </div>
                <div className="min-w-0">
                  <p className="text-[15px] font-semibold text-content-primary">One-button fulfillment</p>
                  <p className="mt-0.5 max-w-md text-xs leading-relaxed text-content-muted">
                    Opens TCGplayer Orders, pulls the sheet, imports it here, and prints #10 packing slips — then brings
                    you back.
                  </p>
                </div>
              </div>
              <button
                onClick={handleFulfill}
                disabled={arming}
                className="inline-flex shrink-0 items-center justify-center gap-2 self-start rounded-xl bg-purple-500 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-purple-500/20 transition-colors hover:bg-purple-400 disabled:cursor-not-allowed disabled:opacity-50 sm:self-auto"
              >
                {arming ? <Loader2 size={16} className="animate-spin" /> : <Truck size={16} />}
                {arming ? "Starting…" : "Fulfill orders"}
              </button>
            </div>
          )}
          {run && (run.status === "done" || run.status === "error") && (
            <div className="border-t border-overlay/[0.06] px-4 py-3">
              <FulfillmentStatus run={run} />
            </div>
          )}
        </section>
      )}

      {fulfillError && (
        <div className="flex items-center gap-2 rounded-lg bg-red-500/10 px-4 py-3 text-sm text-red-400">
          <AlertTriangle size={16} />
          {fulfillError}
        </div>
      )}

      {shippedNote && (
        <div className="flex items-start gap-2 rounded-lg bg-amber-500/10 px-4 py-3 text-sm text-amber-300">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" />
          {shippedNote}
        </div>
      )}

      {/* Ready to ship — the actionable work queue */}
      {readyOrders.length > 0 && (
        <section className="overflow-hidden rounded-xl border border-overlay/[0.06] bg-surface">
          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
            <label className="flex cursor-pointer items-center gap-2.5">
              <input
                type="checkbox"
                disabled={shipping}
                checked={allReadySelected}
                onChange={(event) => setSelectedOrders(event.target.checked ? new Set(readyOrderIds) : new Set())}
                className="accent-purple-500"
              />
              <span className="text-sm font-semibold text-content-primary">Ready to ship</span>
              <span className="rounded-full bg-amber-500/10 px-2 py-0.5 text-[11px] font-medium text-amber-400">
                {readyOrders.length} order{readyOrders.length === 1 ? "" : "s"} · {totalReadyCards} cards
              </span>
            </label>
            <div className="flex items-center gap-2">
              <button
                onClick={handleMarkShippedLocally}
                disabled={shipping || selectedOrders.size === 0}
                title="For orders you already marked shipped on TCGplayer — records them here without touching the portal."
                className="inline-flex items-center gap-1.5 rounded-lg border border-overlay/[0.08] bg-overlay/[0.02] px-3 py-2 text-xs font-medium text-content-secondary transition-colors hover:bg-overlay/[0.05] disabled:cursor-not-allowed disabled:opacity-40"
              >
                <Check size={13} />
                {devMode ? "Already shipped" : "Mark shipped"}
              </button>
              {devMode && (
                <button
                  onClick={handleMarkShipped}
                  disabled={shipping || selectedOrders.size === 0}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-purple-500 px-3.5 py-2 text-xs font-semibold text-white transition-colors hover:bg-purple-400 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {shipping ? <Loader2 size={13} className="animate-spin" /> : <Truck size={13} />}
                  {shipping
                    ? "Waiting for TCGplayer…"
                    : `Ship selected${selectedOrders.size ? ` (${selectedOrders.size})` : ""}`}
                </button>
              )}
            </div>
          </div>
          <div className="max-h-72 overflow-y-auto border-t border-overlay/[0.06]">
            {readyOrders.map((order) => {
              const selected = selectedOrders.has(order.order_id);
              return (
                <label
                  key={order.order_id}
                  className={`flex cursor-pointer items-center gap-3 border-b border-overlay/[0.04] px-4 py-2.5 transition-colors last:border-0 ${
                    selected ? "bg-purple-500/[0.06]" : "hover:bg-overlay/[0.02]"
                  }`}
                >
                  <input
                    type="checkbox"
                    disabled={shipping}
                    checked={selected}
                    onChange={(event) =>
                      setSelectedOrders((current) => {
                        const next = new Set(current);
                        if (event.target.checked) next.add(order.order_id);
                        else next.delete(order.order_id);
                        return next;
                      })
                    }
                    className="accent-purple-500"
                  />
                  <span className="min-w-0 flex-1 font-mono text-xs text-content-primary">{order.order_id}</span>
                  <span className="flex items-center gap-1.5 text-xs text-content-muted">
                    <Package size={12} />
                    {order.card_count} card{order.card_count === 1 ? "" : "s"}
                  </span>
                </label>
              );
            })}
          </div>
        </section>
      )}

      {/* Shipped — demoted to a collapsed history strip; not actionable */}
      {shippedOrders.length > 0 && (
        <div className="overflow-hidden rounded-xl border border-overlay/[0.06] bg-surface">
          <button
            onClick={() => setShowShipped((prev) => !prev)}
            className="flex w-full items-center gap-2 px-4 py-2.5 text-left transition-colors hover:bg-overlay/[0.02]"
          >
            {showShipped ? (
              <ChevronDown size={14} className="text-content-muted" />
            ) : (
              <ChevronRight size={14} className="text-content-muted" />
            )}
            <span className="text-xs font-medium text-content-secondary">Shipped</span>
            <span className="text-xs text-content-muted">{shippedOrders.length}</span>
          </button>
          {showShipped && (
            <div className="max-h-64 overflow-y-auto border-t border-overlay/[0.04]">
              {shippedOrders.map((order) => (
                <div
                  key={order.order_id}
                  className="flex items-center gap-3 border-b border-overlay/[0.03] px-4 py-2 last:border-0"
                >
                  <span className="min-w-0 flex-1 font-mono text-xs text-content-muted">{order.order_id}</span>
                  <span className="text-xs text-content-muted">
                    {order.card_count} card{order.card_count === 1 ? "" : "s"}
                  </span>
                  <span className="flex items-center gap-1 text-[11px] font-medium text-green-400">
                    <Check size={12} />
                    Shipped
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Manual import — the fallback when you already have a CSV in hand */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={onDrop}
        onClick={() => fileRef.current?.click()}
        className={`flex cursor-pointer items-center justify-center gap-2.5 rounded-lg border border-dashed px-4 py-3 text-xs transition-colors ${
          dragOver
            ? "border-purple-400 bg-purple-500/5 text-purple-300"
            : "border-overlay/[0.08] text-content-muted hover:border-purple-500/30 hover:bg-overlay/[0.01]"
        }`}
      >
        <input ref={fileRef} type="file" accept=".csv" onChange={onFileSelect} className="hidden" />
        {loading ? <Loader2 size={15} className="animate-spin text-purple-400" /> : <Upload size={15} />}
        <span>
          {loading
            ? "Processing pull sheet…"
            : "Or drop a pull sheet CSV here to import manually — exported from TCGplayer Seller Portal"}
        </span>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-lg bg-red-500/10 px-4 py-3 text-sm text-red-400">
          <AlertTriangle size={16} />
          {error}
        </div>
      )}

      {/* Results */}
      {result && (
        <div className="mt-6">
          {result.duplicate && (
            <div className="mb-4 flex items-start gap-2 rounded-lg border border-orange-500/20 bg-orange-500/10 px-4 py-3 text-sm text-orange-300">
              <AlertTriangle size={16} className="mt-0.5 shrink-0" />
              <div>
                <p className="font-medium">Duplicate order detected — inventory was not changed.</p>
                <p className="mt-0.5 text-xs text-orange-300/80">
                  Reused upload #{result.original_upload_id}: {result.already_imported_order_ids?.join(", ")}
                </p>
              </div>
            </div>
          )}
          {/* Summary + actions */}
          <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-wrap gap-x-6 gap-y-2">
              <div>
                <p className="text-xs text-content-muted">Orders</p>
                <p className="text-lg font-semibold text-content-primary">{result.orders_processed}</p>
              </div>
              <div>
                <p className="text-xs text-content-muted">Cards to Pull</p>
                <p className="text-lg font-semibold text-content-primary">
                  {result.items.reduce((s, i) => s + i.quantity, 0)}
                </p>
              </div>
              <div>
                <p className="text-xs text-content-muted">Matched</p>
                <p className="text-lg font-semibold text-green-400">{result.total_matched}</p>
              </div>
              <div>
                <p className="text-xs text-content-muted">Unmatched</p>
                <p
                  className={`text-lg font-semibold ${result.total_unmatched > 0 ? "text-orange-400" : "text-content-muted"}`}
                >
                  {result.total_unmatched}
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <button
                onClick={handleTogglePrintView}
                className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
                  printOpen
                    ? "border-purple-500/30 bg-purple-500/10 text-purple-400"
                    : "border-overlay/[0.08] bg-overlay/[0.02] text-content-secondary hover:bg-overlay/[0.04]"
                }`}
              >
                <FileText size={13} />
                Pull Sheet
              </button>
              {devMode && (
                <button
                  onClick={handleMarkShipped}
                  disabled={shipping}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-green-500/20 bg-green-500/10 px-3 py-1.5 text-xs font-medium text-green-400 transition-colors hover:bg-green-500/20 disabled:opacity-60"
                >
                  {shipping ? <Loader2 size={13} className="animate-spin" /> : <Truck size={13} />}
                  {shipping ? "Marking..." : "Mark Shipped"}
                </button>
              )}
            </div>
          </div>

          {/* Print-ready pull sheet iframe */}
          {printOpen && (
            <div className="mb-4 overflow-hidden rounded-xl border border-overlay/[0.06] bg-surface">
              <div className="flex items-center justify-between border-b border-overlay/[0.06] bg-overlay/[0.02] px-4 py-2">
                <span className="text-xs font-medium text-content-secondary">Pull Sheet — By Location</span>
                <div className="flex items-center gap-2">
                  <button
                    onClick={handlePrint}
                    className="inline-flex items-center gap-1.5 rounded-md bg-purple-500/15 px-2.5 py-1 text-[11px] font-medium text-purple-400 transition-colors hover:bg-purple-500/25"
                  >
                    <Printer size={12} />
                    {printing ? "Sending…" : "Print"}
                  </button>
                  <button
                    onClick={() => setPrintOpen(false)}
                    className="rounded-md p-1 text-content-muted transition-colors hover:bg-overlay/[0.04] hover:text-content-primary"
                  >
                    <X size={14} />
                  </button>
                </div>
              </div>
              <iframe
                ref={iframeRef}
                srcDoc={buildTcgPullSheetHtml(result)}
                className="w-full border-0"
                style={{ height: "600px" }}
                title="TCGPlayer Pull Sheet"
              />
            </div>
          )}

          {/* Pull list table */}
          <div className="overflow-x-auto rounded-lg border border-overlay/[0.06] bg-surface">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-overlay/[0.06] text-left text-xs text-content-muted">
                  <th className="px-3 py-2">Status</th>
                  <th className="px-3 py-2">Card</th>
                  <th className="px-3 py-2">Set</th>
                  <th className="px-3 py-2">Condition</th>
                  <th className="px-3 py-2">Storage Locations</th>
                </tr>
              </thead>
              <tbody>
                {[...result.items]
                  .sort((a, b) => {
                    const locA = a.storage_locations[0] ?? "";
                    const locB = b.storage_locations[0] ?? "";
                    if (!locA && locB) return 1;
                    if (locA && !locB) return -1;
                    if (!locA && !locB) return 0;
                    return compareNatural(locA, locB);
                  })
                  .map((item, i) => (
                    <PullSheetRow key={`${item.sku_id}-${i}`} item={item} />
                  ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Upload history */}
      {!loading && (
        <div className="mt-6">
          <PullSheetUploadHistory refreshKey={historyKey} />
        </div>
      )}
    </div>
  );
}

function FulfillmentSteps({ run }: { run: FulfillmentRun }) {
  const steps = ["Opening Orders", "Importing pull sheet", "Printing slips"];
  let current = 0;
  if (run.status === "running") current = 1;
  else if (run.status === "imported") current = 2;

  return (
    <div className="p-5">
      <p className="mb-4 flex items-center gap-2 text-[15px] font-semibold text-content-primary">
        <Loader2 size={16} className="animate-spin text-purple-300" />
        Fulfilling orders…
      </p>
      <ol className="flex flex-col gap-3 sm:flex-row sm:items-center sm:gap-0">
        {steps.map((label, i) => {
          const done = i < current;
          const active = i === current;
          let circle = "bg-overlay/[0.05] text-content-muted";
          if (done) circle = "bg-purple-500 text-white";
          else if (active) circle = "bg-purple-500/20 text-purple-200 ring-1 ring-purple-400/50";
          return (
            <li key={label} className="flex flex-1 items-center gap-2.5">
              <span
                className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold ${circle}`}
              >
                {done ? <Check size={13} /> : active ? <Loader2 size={12} className="animate-spin" /> : i + 1}
              </span>
              <span
                className={`whitespace-nowrap text-xs ${
                  done || active ? "font-medium text-content-secondary" : "text-content-muted"
                }`}
              >
                {label}
              </span>
              {i < steps.length - 1 && <span className="mx-3 hidden h-px flex-1 bg-overlay/[0.08] sm:block" />}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function FulfillmentStatus({ run }: { run: FulfillmentRun }) {
  const orders = run.orders_count;

  let icon = <Loader2 size={14} className="animate-spin text-purple-400" />;
  let text = "Waiting for the Orders tab — select Ready-to-Ship and pull the sheet…";
  let tone = "border-purple-500/20 bg-purple-500/[0.06] text-content-secondary";

  if (run.status === "running") {
    text = "Running in the Orders tab…";
  } else if (run.status === "imported") {
    text = `Imported${orders != null ? ` ${orders}` : ""} orders — printing packing slips…`;
  } else if (run.status === "done") {
    icon = <Check size={14} className="text-green-400" />;
    text = run.result?.duplicate
      ? `Duplicate order detected — reused the existing import; inventory was not changed${run.slips_printed ? ", slip printed" : ""}.`
      : `Done${orders != null ? ` — ${orders} orders fulfilled` : ""}${run.slips_printed ? ", slips printed" : ""}.`;
    tone = "border-green-500/20 bg-green-500/[0.06] text-green-300";
    // A run that imported but never printed used to read as a plain success.
    // The cards are sold either way, so the missing slips have to be said out loud.
    if (!run.slips_printed) {
      icon = <AlertTriangle size={14} className="text-orange-400" />;
      text = `${text} Packing slips did NOT print — print them from the TCGplayer tab.`;
      tone = "border-orange-500/20 bg-orange-500/[0.06] text-orange-300";
    }
  } else if (run.status === "error") {
    icon = <AlertTriangle size={14} className="text-orange-400" />;
    text = run.error || "Fulfillment failed in the Orders tab.";
    tone = "border-orange-500/20 bg-orange-500/[0.06] text-orange-300";
  }

  return (
    <div className={`flex items-center gap-2 rounded-lg border px-4 py-3 text-sm ${tone}`}>
      {icon}
      {text}
    </div>
  );
}

function PullSheetRow({ item }: { item: PullSheetItem }) {
  const isMatched = item.status === "matched";
  const isHolo = /holo/i.test(item.condition);
  return (
    <tr className={`border-b border-overlay/[0.04] hover:bg-overlay/[0.02]${isHolo ? "font-bold" : ""}`}>
      <td className="px-3 py-2">
        {isMatched ? (
          <span className="flex items-center gap-1 text-xs text-green-400">
            <Check size={12} /> Matched
          </span>
        ) : (
          <span className="flex items-center gap-1 text-xs text-orange-400">
            <AlertTriangle size={12} /> Unmatched
          </span>
        )}
      </td>
      <td className="px-3 py-2 font-medium text-content-primary">
        {item.product_name}
        {item.card_number && <span className="ml-1 text-content-muted">#{item.card_number}</span>}
      </td>
      <td className="px-3 py-2 text-content-secondary">{item.set_name}</td>
      <td className="px-3 py-2 text-content-secondary">{item.condition}</td>
      <td className="px-3 py-2">
        {item.storage_locations.length > 0 ? (
          <div className="flex flex-wrap gap-1">
            {item.storage_locations.map((loc, j) => (
              <span
                key={j}
                className="inline-flex items-center gap-1 rounded bg-purple-500/10 px-1.5 py-0.5 font-mono text-xs text-purple-300"
              >
                <MapPin size={10} />
                {loc}
              </span>
            ))}
          </div>
        ) : (
          <span className="text-xs text-content-muted">&mdash;</span>
        )}
      </td>
    </tr>
  );
}
