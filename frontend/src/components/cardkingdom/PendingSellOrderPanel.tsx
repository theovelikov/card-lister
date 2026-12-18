import { Modal } from "@/components/ui/Modal";
import { cancelCardkingdomSell, confirmCardkingdomSell, getOpenCardkingdomSellOrders } from "@/lib/api";
import { downloadCsv } from "@/lib/download";
import type { CardkingdomSellOrder } from "@/types";
import { AlertTriangle, Check, Download, ExternalLink, Loader2, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

interface Props {
  /** Called after a confirm or cancel, so the queue and offers can reload. */
  onChanged?: () => void;
  refreshKey?: number;
}

function csvFilename(order: CardkingdomSellOrder): string {
  return `cardkingdom_sell_${order.created_at.slice(0, 10)}.csv`;
}

/**
 * A staged Card Kingdom order, waiting on the user to actually submit it.
 *
 * Nothing has left eBay at this point, and that is the whole point of the
 * panel: Card Kingdom's importer only reports what it will really take once
 * the CSV is uploaded, so the listings stay live until the user confirms the
 * order went through. Cards Card Kingdom refused can be dropped here first, and
 * they simply stay listed.
 */
export function PendingSellOrderPanel({ onChanged, refreshKey }: Props) {
  const [orders, setOrders] = useState<CardkingdomSellOrder[]>([]);
  const [confirming, setConfirming] = useState<CardkingdomSellOrder | null>(null);
  const [dropped, setDropped] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setOrders((await getOpenCardkingdomSellOrders()).orders);
    } catch {
      // Non-fatal: without the list we simply don't show the panel.
    }
  }, []);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  const handleConfirm = async () => {
    if (!confirming) return;
    setBusy(true);
    setError(null);
    try {
      const accepted = confirming.storage_locations.filter((slot) => !dropped.has(slot));
      const result = await confirmCardkingdomSell(confirming.order_id, accepted);
      if (result.failed.length > 0) {
        setError(`${result.ended} listing(s) ended; ${result.failed.length} could not be: ${result.failed.join(", ")}`);
      }
      setConfirming(null);
      setDropped(new Set());
      await load();
      onChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not end those listings");
    } finally {
      setBusy(false);
    }
  };

  const handleCancel = async (order: CardkingdomSellOrder) => {
    setBusy(true);
    setError(null);
    try {
      await cancelCardkingdomSell(order.order_id);
      await load();
      onChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not cancel that order");
    } finally {
      setBusy(false);
    }
  };

  if (orders.length === 0) return null;

  return (
    <div className="space-y-2">
      {error && (
        <div className="flex items-start gap-2 rounded-xl border border-red-300 bg-red-50 px-4 py-2 text-xs text-red-600 dark:border-red-900/50 dark:bg-red-950/20 dark:text-red-400">
          <AlertTriangle size={13} className="mt-0.5 flex-shrink-0" />
          <span className="flex-1">{error}</span>
          <button onClick={() => setError(null)}>
            <X size={12} />
          </button>
        </div>
      )}

      {orders.map((order) => (
        <div key={order.order_id} className="rounded-xl border border-amber-400/40 bg-amber-500/[0.06] px-4 py-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0">
              <p className="text-sm font-semibold text-content-primary">
                Sell order ready — {order.card_count} card{order.card_count !== 1 ? "s" : ""} across {order.line_count}{" "}
                line{order.line_count !== 1 ? "s" : ""}
              </p>
              <p className="mt-0.5 text-xs text-content-secondary">
                Card Kingdom quoted{" "}
                <span className="font-mono font-semibold text-green-600 dark:text-green-400">
                  ${(order.estimated_cash ?? 0).toFixed(2)}
                </span>{" "}
                cash. These cards are <strong>still listed on eBay</strong> — upload the CSV, submit the sell order,
                then confirm here to take them down.
              </p>
            </div>
            <div className="flex flex-shrink-0 items-center gap-2">
              <button
                className="btn-secondary px-3 py-1.5 text-xs"
                onClick={() => downloadCsv(order.csv_content, csvFilename(order))}
              >
                <Download size={13} />
                CSV
              </button>
              <a
                href="https://www.cardkingdom.com/static/csvImport"
                target="_blank"
                rel="noopener noreferrer"
                className="btn-secondary px-3 py-1.5 text-xs"
              >
                <ExternalLink size={13} />
                Import
              </a>
              <button
                className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-amber-500 disabled:opacity-50"
                disabled={busy}
                onClick={() => {
                  setConfirming(order);
                  setDropped(new Set());
                }}
              >
                <Check size={13} />I submitted it
              </button>
              <button
                className="rounded p-1 text-content-tertiary transition-colors hover:text-red-500 disabled:opacity-50"
                title="Abandon this order (listings and queue untouched)"
                disabled={busy}
                onClick={() => handleCancel(order)}
              >
                {busy ? <Loader2 size={14} className="animate-spin" /> : <X size={14} />}
              </button>
            </div>
          </div>
        </div>
      ))}

      {confirming && (
        <Modal
          onClose={() => setConfirming(null)}
          closeOnEscape
          panelClassName="w-full max-w-lg rounded-xl border border-border bg-surface p-5 shadow-2xl"
        >
          <h2 className="flex items-center gap-2 text-lg font-semibold text-content-primary">
            <AlertTriangle size={18} className="text-amber-500" />
            End {confirming.storage_locations.length - dropped.size} eBay listing
            {confirming.storage_locations.length - dropped.size !== 1 ? "s" : ""}?
          </h2>
          <p className="mt-2 text-sm text-content-secondary">
            Only do this once the sell order is submitted on Card Kingdom. Each copy comes off its eBay listing — a
            listing with other copies is reduced rather than ended. Untick anything Card Kingdom refused; it stays
            listed and stays on the pull queue.
          </p>

          <div className="mt-3 max-h-56 space-y-1 overflow-y-auto rounded-lg border border-border p-2">
            {confirming.storage_locations.map((slot) => (
              <label key={slot} className="flex items-center gap-2 px-1 py-0.5 text-sm">
                <input
                  type="checkbox"
                  checked={!dropped.has(slot)}
                  className="accent-accent"
                  onChange={() =>
                    setDropped((current) => {
                      const next = new Set(current);
                      if (!next.delete(slot)) next.add(slot);
                      return next;
                    })
                  }
                />
                <span className="font-mono text-xs text-content-secondary">{slot}</span>
              </label>
            ))}
          </div>

          <div className="mt-4 flex justify-end gap-2">
            <button className="btn-secondary" disabled={busy} onClick={() => setConfirming(null)}>
              Not yet
            </button>
            <button
              className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-amber-500 disabled:opacity-50"
              disabled={busy || confirming.storage_locations.length === dropped.size}
              onClick={handleConfirm}
            >
              {busy ? <Loader2 size={14} className="animate-spin" /> : <Check size={14} />}
              End listings
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}
