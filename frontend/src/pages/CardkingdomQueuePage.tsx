import { CardkingdomOffersView } from "@/components/cardkingdom/CardkingdomOffersView";
import { PendingSellOrderPanel } from "@/components/cardkingdom/PendingSellOrderPanel";
import { Toast } from "@/components/inventory/Toast";
import { PageTabs, type PageTabItem } from "@/components/PageTabs";
import { CardkingdomPreflightModal } from "@/components/review/CardkingdomPreflightModal";
import { Modal } from "@/components/ui/Modal";
import { usePersistentState } from "@/hooks/usePersistentState";
import { useToast } from "@/hooks/useToast";
import {
  clearCardkingdomQueue,
  getCardkingdomQueue,
  initiateCardkingdomSell,
  removeFromCardkingdomQueue,
  validateCardkingdomBuylist,
  type CardkingdomQueueRow,
  type CardkingdomValidation,
} from "@/lib/api";
import { getVariantMarketPrice } from "@/pages/reviewUtils";
import { Crown, ExternalLink, ListChecks, Loader2, MapPin, Search, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

type Tab = "offers" | "queue";

const TABS: PageTabItem<Tab>[] = [
  { key: "offers", label: "eBay listings", icon: Search },
  { key: "queue", label: "Pull queue", icon: ListChecks },
];

/** The queue stores a slot as "MTG1-2 #9"; everything else keys it "MTG1-2-9". */
const SLOT_LABEL = /^(.*) #(\d+)$/;

function slotLocation(row: CardkingdomQueueRow): string | null {
  const match = SLOT_LABEL.exec(row.storage_label ?? "");
  return match ? `${match[1]}-${match[2]}` : (row.item.custom_label ?? null);
}

/** Split for a pull-order sort; unslotted cards go last. */
function slotSortKey(row: CardkingdomQueueRow): [string, number] {
  const match = SLOT_LABEL.exec(row.storage_label ?? "");
  return match ? [match[1], Number(match[2])] : ["￿", 0];
}

export default function CardkingdomQueuePage() {
  const { toast, showToast } = useToast();
  const [rows, setRows] = useState<CardkingdomQueueRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [validating, setValidating] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [preflight, setPreflight] = useState<CardkingdomValidation | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const [tab, setTab] = usePersistentState<Tab>("cardkingdom-tab", "offers");
  // Bumped whenever the queue or an order changes, so the pending-order panel
  // and the offers scan both re-read rather than showing a stale view.
  const [refreshKey, setRefreshKey] = useState(0);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const queue = await getCardkingdomQueue();
      setRows(queue.items);
    } catch {
      showToast("Couldn't load the buylist queue", "error");
    } finally {
      setLoading(false);
    }
  }, [showToast]);

  useEffect(() => {
    load();
  }, [load]);

  // Pull order: the physical stack, so one pass through the boxes collects the
  // whole order. Grouped by box so the page reads the way the cards are stored.
  const groups = useMemo(() => {
    const sorted = [...rows].sort((a, b) => {
      const [groupA, posA] = slotSortKey(a);
      const [groupB, posB] = slotSortKey(b);
      return groupA.localeCompare(groupB) || posA - posB;
    });
    const byGroup = new Map<string, CardkingdomQueueRow[]>();
    for (const row of sorted) {
      const label = row.storage_label?.replace(/ #\d+$/, "") ?? "No storage slot";
      const bucket = byGroup.get(label);
      if (bucket) bucket.push(row);
      else byGroup.set(label, [row]);
    }
    return [...byGroup.entries()];
  }, [rows]);

  const totalCards = rows.reduce((sum, row) => sum + row.quantity, 0);
  const marketTotal = rows.reduce(
    (sum, row) => sum + (getVariantMarketPrice(row.item.card, row.finish) ?? 0) * row.quantity,
    0
  );

  const runPreflight = async () => {
    if (rows.length === 0) return;
    setValidating(true);
    try {
      // Prices and buy limits move daily, so the queue is priced when it ships,
      // never from what it was worth on the day each card was added.
      setPreflight(await validateCardkingdomBuylist(rows.map((row) => row.item)));
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Preflight failed", "error");
    } finally {
      setValidating(false);
    }
  };

  // Staging an order re-prices the cards against that day's buylist, writes the
  // CSV and parks the order — but leaves every listing live. eBay only hears
  // about it once the user confirms on the pending-order panel that Card
  // Kingdom really took them.
  const handleExport = async (itemIndexes: Set<number>) => {
    if (!preflight) return;
    const slots = preflight.results
      .filter((result) => result.accepted_quantity > 0 && itemIndexes.has(result.item_index))
      .map((result) => slotLocation(rows[result.item_index]))
      .filter((slot): slot is string => Boolean(slot));
    if (slots.length === 0) return;

    setExporting(true);
    try {
      const { rejected } = await initiateCardkingdomSell(slots);
      setPreflight(null);
      setTab("queue");
      setRefreshKey((key) => key + 1);
      if (rejected.length > 0) {
        showToast(`${rejected.length} card(s) Card Kingdom isn't buying were left off the order`, "info");
      }
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Could not stage the sell order", "error");
    } finally {
      setExporting(false);
    }
  };

  const handleRemove = async (row: CardkingdomQueueRow) => {
    setBusyKey(row.queue_key);
    try {
      await removeFromCardkingdomQueue([row.queue_key]);
      setRows((current) => current.filter((r) => r.queue_key !== row.queue_key));
      setRefreshKey((key) => key + 1);
    } catch {
      showToast("Couldn't remove that card", "error");
    } finally {
      setBusyKey(null);
    }
  };

  const handleClear = async () => {
    setConfirmClear(false);
    try {
      const { removed } = await clearCardkingdomQueue();
      setRows([]);
      showToast(`Queue cleared — ${removed} card(s) removed`, "success");
    } catch {
      showToast("Couldn't clear the queue", "error");
    }
  };

  return (
    <div className="mx-auto max-w-[70rem] px-3 py-2 md:px-6 md:py-8">
      <Toast toast={toast} />

      {preflight && (
        <CardkingdomPreflightModal
          validation={preflight}
          listings={rows.map((row) => row.item)}
          mode="sell"
          busy={exporting}
          onCancel={() => setPreflight(null)}
          onConfirm={handleExport}
        />
      )}

      {confirmClear && (
        <Modal
          onClose={() => setConfirmClear(false)}
          closeOnEscape
          panelClassName="w-full max-w-md rounded-xl border border-border bg-surface p-5 shadow-2xl"
        >
          <h2 className="text-lg font-semibold text-content-primary">Clear the buylist queue?</h2>
          <p className="mt-2 text-sm text-content-secondary">
            {rows.length} card(s) will be dropped from the queue. Do this once the order is submitted — the cards
            themselves and their listings are untouched.
          </p>
          <div className="mt-4 flex justify-end gap-2">
            <button className="btn-secondary" onClick={() => setConfirmClear(false)}>
              Keep queue
            </button>
            <button
              className="inline-flex items-center gap-1.5 rounded-lg bg-red-600 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-red-700"
              onClick={handleClear}
            >
              <Trash2 size={14} />
              Clear queue
            </button>
          </div>
        </Modal>
      )}

      <div className="mb-4 flex flex-col gap-3 md:mb-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight text-content-primary">
              <Crown size={22} className="text-amber-400" />
              Card Kingdom buylist
            </h1>
            <p className="mt-1 text-sm text-content-secondary">
              Price your Magic against what Card Kingdom is paying today, then pull and sell it as one order.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <a
              href="https://www.cardkingdom.com/purchasing/mtg_singles"
              target="_blank"
              rel="noopener noreferrer"
              className="btn-secondary px-3 py-1.5 text-xs"
            >
              <ExternalLink size={13} />
              Card Kingdom
            </a>
            {tab === "queue" && (
              <button
                className="btn-primary px-3 py-1.5 text-xs"
                disabled={rows.length === 0 || validating}
                onClick={runPreflight}
              >
                {validating ? <Loader2 size={13} className="animate-spin" /> : <Crown size={13} />}
                Price and sell {rows.length > 0 ? `(${rows.length})` : ""}
              </button>
            )}
          </div>
        </div>

        <PageTabs<Tab>
          tabs={TABS.map((item) =>
            item.key === "queue" && rows.length > 0
              ? {
                  ...item,
                  badge: <span className="ml-1 font-mono text-[11px] tabular-nums opacity-60">{rows.length}</span>,
                }
              : item
          )}
          active={tab}
          onChange={setTab}
          activeClass="bg-amber-500/15 text-amber-500"
        />

        <PendingSellOrderPanel
          refreshKey={refreshKey}
          onChanged={() => {
            load();
            setRefreshKey((key) => key + 1);
          }}
        />

        {tab === "queue" && (
          <div className="flex flex-wrap items-center gap-5 rounded-xl border border-overlay/[0.07] bg-overlay/[0.03] px-4 py-2.5">
            <Stat label="Queued" value={String(rows.length)} className="text-accent" />
            <Stat label="Cards" value={String(totalCards)} className="text-accent" />
            <Stat
              label="TCG market"
              value={`$${marketTotal.toFixed(2)}`}
              className="text-green-600 dark:text-green-400"
            />
          </div>
        )}
      </div>

      {tab === "offers" ? (
        <CardkingdomOffersView
          onQueued={() => {
            load();
            setRefreshKey((key) => key + 1);
          }}
        />
      ) : loading ? (
        <div className="flex justify-center py-16 text-content-tertiary">
          <Loader2 size={20} className="animate-spin" />
        </div>
      ) : rows.length === 0 ? (
        <p className="py-16 text-center text-sm text-content-tertiary">
          Nothing queued yet. Pick cards on the eBay listings tab, or hit Card Kingdom buylist in a Magic session.
        </p>
      ) : (
        <div className="space-y-5">
          {groups.map(([label, groupRows]) => (
            <div key={label}>
              <h2 className="mb-1.5 text-xs font-semibold uppercase tracking-wider text-content-tertiary">
                {label} · {groupRows.length}
              </h2>
              <div className="space-y-1.5">
                {groupRows.map((row) => (
                  <div
                    key={row.queue_key}
                    className="flex items-center gap-3 rounded-lg border border-border p-2 text-sm"
                  >
                    <span className="inline-flex flex-shrink-0 items-center gap-1 rounded bg-blue-600/80 px-1.5 py-1 font-mono text-[11px] font-medium text-white">
                      <MapPin size={10} />
                      {row.storage_label ?? "unslotted"}
                    </span>
                    {row.item.card.image_url_small && (
                      <img
                        src={row.item.card.image_url_small}
                        alt=""
                        className="h-11 w-8 flex-shrink-0 rounded-sm object-cover"
                      />
                    )}
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-medium text-content-primary">{row.card_name}</div>
                      <div className="truncate text-xs text-content-tertiary">
                        {row.edition} · {row.finish}
                        {row.quantity > 1 && ` · ${row.quantity}×`}
                      </div>
                    </div>
                    <span className="flex-shrink-0 text-right font-mono text-xs text-content-tertiary">
                      {(() => {
                        const market = getVariantMarketPrice(row.item.card, row.finish);
                        return market != null ? `mkt $${market.toFixed(2)}` : "mkt —";
                      })()}
                    </span>
                    <button
                      className="flex-shrink-0 rounded p-1 text-content-tertiary transition-colors hover:bg-overlay/[0.06] hover:text-red-500"
                      title="Remove from queue"
                      disabled={busyKey === row.queue_key}
                      onClick={() => handleRemove(row)}
                    >
                      {busyKey === row.queue_key ? <Loader2 size={14} className="animate-spin" /> : <X size={14} />}
                    </button>
                  </div>
                ))}
              </div>
            </div>
          ))}
          <div className="flex justify-end pt-2">
            <button
              className="inline-flex items-center gap-1.5 rounded p-1 text-xs text-content-tertiary transition-colors hover:text-red-500"
              onClick={() => setConfirmClear(true)}
            >
              <Trash2 size={13} />
              Clear queue
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function Stat({ label, value, className }: { label: string; value: string; className: string }) {
  return (
    <div>
      <p className="text-[10px] font-medium text-content-muted">{label}</p>
      <p className={`font-mono text-lg font-bold tabular-nums ${className}`}>{value}</p>
    </div>
  );
}
