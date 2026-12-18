import { Modal } from "@/components/ui/Modal";
import type { CardkingdomValidation, CardkingdomValidationItem } from "@/lib/api";
import { loadSetting, saveSetting } from "@/lib/localStorage";
import { getVariantMarketPrice } from "@/pages/reviewUtils";
import type { EbayListingItem } from "@/types";
import { AlertTriangle, Check, ClipboardCheck, Copy, Loader2, MapPin, XCircle } from "lucide-react";
import { useMemo, useState } from "react";

type Tab = "pull" | "skipped";

const MIN_BUY_PRICE_KEY = "cardkingdom-min-buy-price";
const MIN_BUY_RATE_KEY = "cardkingdom-min-buy-rate";

type PreflightRow = {
  row: CardkingdomValidationItem;
  listing?: EbayListingItem;
  /** Where the card sits in the scanned stack — its storage slot, else scan order. */
  slotLabel: string;
  slotGroup: string;
  slotPosition: number;
  /** TCGplayer market price for the same printing/finish, for a buy-rate gauge. */
  marketPrice: number | null;
  /** Reason this card isn't in the pull list; undefined when it is. */
  skipReason?: string;
};

const SKIP_REASONS: Record<string, string> = {
  not_buying: "Not buying",
  unmatched: "No Card Kingdom match",
  ambiguous: "Ambiguous printing",
  non_english: "Not English",
};

export type PreflightMode = "queue" | "download" | "sell";

export function CardkingdomPreflightModal<Mode extends PreflightMode = "download">({
  validation,
  listings,
  mode = "download" as Mode,
  busy = false,
  onCancel,
  onConfirm,
}: {
  validation: CardkingdomValidation;
  listings: EbayListingItem[];
  /**
   * "queue" parks the picked cards on the buylist queue so later sessions can
   * join them in one order; "sell" is the queue's own checkout, which stages a
   * Card Kingdom sell order (CSV now, eBay takedown on confirmation);
   * "download" just pulls the CSV. A session can download straight out of
   * "queue" mode.
   */
  mode?: Mode;
  busy?: boolean;
  onCancel: () => void;
  /**
   * Receives the mode's own action — plus "download", which every mode can
   * emit via the escape hatch below. Generic so a caller only has to handle
   * the actions its mode can actually produce.
   */
  onConfirm: (itemIndexes: Set<number>, action: Mode | "download") => void;
}) {
  const [tab, setTab] = useState<Tab>("pull");
  const [pulled, setPulled] = useState<Set<number>>(new Set());
  const [copied, setCopied] = useState(false);
  const [minBuyPrice, setMinBuyPrice] = useState(() => loadSetting(MIN_BUY_PRICE_KEY, 0));
  const [minBuyRate, setMinBuyRate] = useState(() => loadSetting(MIN_BUY_RATE_KEY, 0));

  const updateMinBuyPrice = (value: number) => {
    const clamped = Number.isFinite(value) && value > 0 ? value : 0;
    setMinBuyPrice(clamped);
    saveSetting(MIN_BUY_PRICE_KEY, clamped);
  };

  const updateMinBuyRate = (value: number) => {
    const clamped = Number.isFinite(value) && value > 0 ? value : 0;
    setMinBuyRate(clamped);
    saveSetting(MIN_BUY_RATE_KEY, clamped);
  };

  const { pull, skipped, belowMinimum } = useMemo(() => {
    const decorate = (row: CardkingdomValidationItem): PreflightRow => {
      const listing = listings[row.item_index];
      const storage = listing?.storage;
      return {
        row,
        listing,
        slotLabel: storage ? `${storage.locationLabel} #${storage.position}` : `Scan #${row.item_index + 1}`,
        slotGroup: storage?.locationLabel ?? "",
        slotPosition: storage?.position ?? row.item_index + 1,
        marketPrice: listing ? getVariantMarketPrice(listing.card, listing.finish) : null,
        skipReason: row.accepted_quantity > 0 ? undefined : (SKIP_REASONS[row.status] ?? row.status),
      };
    };
    // Pull order follows the stack, so the accepted cards come out in one pass.
    const bySlot = (a: PreflightRow, b: PreflightRow) =>
      a.slotGroup.localeCompare(b.slotGroup) || a.slotPosition - b.slotPosition;

    // A card with no market price can't be rated, so the rate filter lets it
    // through rather than silently dropping it.
    const belowThreshold = ({ row, marketPrice }: PreflightRow): string | undefined => {
      if ((row.buy_price ?? 0) < minBuyPrice) return `Under $${minBuyPrice.toFixed(2)}`;
      if (minBuyRate > 0 && marketPrice && marketPrice > 0) {
        const rate = ((row.buy_price ?? 0) / marketPrice) * 100;
        if (rate < minBuyRate) return `Under ${minBuyRate}% of market`;
      }
      return undefined;
    };

    const decorated = validation.results.map(decorate).sort(bySlot);
    const accepted = decorated.filter(({ skipReason }) => !skipReason);
    const filtered = accepted.map((entry) => ({ ...entry, skipReason: belowThreshold(entry) }));
    return {
      pull: filtered.filter(({ skipReason }) => !skipReason),
      belowMinimum: filtered.filter(({ skipReason }) => skipReason),
      skipped: decorated.filter(({ skipReason }) => skipReason),
    };
  }, [validation.results, listings, minBuyPrice, minBuyRate]);

  const allSkipped = useMemo(
    () => [...belowMinimum, ...skipped].sort((a, b) => a.slotPosition - b.slotPosition),
    [belowMinimum, skipped]
  );

  const acceptedCards = pull.reduce((sum, { row }) => sum + row.accepted_quantity, 0);
  const acceptedTotal = pull.reduce((sum, { row }) => sum + (row.buy_price ?? 0) * row.accepted_quantity, 0);
  const marketTotal = pull.reduce((sum, { row, marketPrice }) => sum + (marketPrice ?? 0) * row.accepted_quantity, 0);

  const togglePulled = (index: number) => {
    setPulled((current) => {
      const next = new Set(current);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });
  };

  const copyPullList = async () => {
    const text = pull
      .map(
        ({ row, slotLabel, marketPrice }) =>
          `${slotLabel}\t${row.card_name}\t${row.edition}\t${row.finish}\t${row.accepted_quantity}x\t$${(
            row.buy_price ?? 0
          ).toFixed(2)}\t${marketPrice != null ? `$${marketPrice.toFixed(2)}` : ""}`
      )
      .join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard blocked — nothing else to do */
    }
  };

  const rows = tab === "pull" ? pull : allSkipped;
  const pulledCount = pull.filter(({ row }) => pulled.has(row.item_index)).length;
  const pickedIndexes = () => new Set(pull.map(({ row }) => row.item_index));

  return (
    <Modal
      onClose={onCancel}
      closeOnEscape
      panelClassName="flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-border bg-surface shadow-2xl"
    >
      <div className="border-b border-border px-5 pb-3 pt-4">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h2 className="text-lg font-semibold text-content-primary">Card Kingdom buylist preflight</h2>
          {validation.catalog_created_at && (
            <span className="text-xs text-content-tertiary">Buylist as of {validation.catalog_created_at}</span>
          )}
        </div>
        <p className="mt-1 text-sm text-content-secondary">
          <span className="font-medium text-green-500">{acceptedCards}</span> of {validation.requested_cards} cards
          accepted · <span className="font-medium text-content-primary">${acceptedTotal.toFixed(2)}</span> at listed NM
          buy prices
          {marketTotal > 0 && (
            <span className="text-content-tertiary">
              {" "}
              · ${marketTotal.toFixed(2)} TCG market ({Math.round((acceptedTotal / marketTotal) * 100)}%)
            </span>
          )}
        </p>

        <div className="mt-3 flex flex-wrap items-center gap-2">
          <div className="flex rounded-lg border border-border p-0.5">
            <TabButton active={tab === "pull"} onClick={() => setTab("pull")}>
              Pull list ({pull.length})
            </TabButton>
            <TabButton active={tab === "skipped"} onClick={() => setTab("skipped")}>
              Skipped ({allSkipped.length})
            </TabButton>
          </div>

          <label className="flex items-center gap-1.5 text-xs text-content-tertiary" title="Minimum buy price per card">
            Min buy
            <span className="relative">
              <span className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-content-tertiary">
                $
              </span>
              <input
                type="number"
                aria-label="Minimum buy price"
                min={0}
                step={0.05}
                value={minBuyPrice === 0 ? "" : minBuyPrice}
                placeholder="0.00"
                onChange={(e) => updateMinBuyPrice(parseFloat(e.target.value))}
                className="w-20 rounded-lg border border-border-input bg-elevated/40 py-1.5 pl-5 pr-2 text-xs text-content-primary focus:border-accent/60 focus:outline-none"
              />
            </span>
          </label>

          <label
            className="flex items-center gap-1.5 text-xs text-content-tertiary"
            title="Minimum buy price as a share of TCG market — over 100% keeps only cards Card Kingdom pays above market for"
          >
            Min rate
            <span className="relative">
              <input
                type="number"
                aria-label="Minimum percent of market"
                min={0}
                step={5}
                value={minBuyRate === 0 ? "" : minBuyRate}
                placeholder="0"
                onChange={(e) => updateMinBuyRate(parseFloat(e.target.value))}
                className="w-20 rounded-lg border border-border-input bg-elevated/40 py-1.5 pl-2 pr-5 text-xs text-content-primary focus:border-accent/60 focus:outline-none"
              />
              <span className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 text-content-tertiary">
                %
              </span>
            </span>
          </label>

          {belowMinimum.length > 0 && (
            <span className="text-xs text-content-tertiary">{belowMinimum.length} filtered out</span>
          )}

          {tab === "pull" && pull.length > 0 && (
            <>
              <span className="text-xs text-content-tertiary">
                Pulled {pulledCount} of {pull.length}
              </span>
              <button
                className="ml-auto inline-flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs text-content-secondary transition-colors hover:border-accent/50 hover:text-content-primary"
                onClick={copyPullList}
              >
                {copied ? <ClipboardCheck size={13} className="text-green-500" /> : <Copy size={13} />}
                {copied ? "Copied" : "Copy list"}
              </button>
            </>
          )}
        </div>
      </div>

      <div className="overflow-auto px-5 py-3">
        {rows.length === 0 ? (
          <p className="py-8 text-center text-sm text-content-tertiary">
            {tab === "pull"
              ? minBuyPrice > 0
                ? `No accepted card reaches $${minBuyPrice.toFixed(2)}.`
                : "Card Kingdom isn't buying any of these cards."
              : "Every card was accepted."}
          </p>
        ) : (
          <div className="space-y-1.5">
            {rows.map(({ row, listing, slotLabel, marketPrice, skipReason }) => {
              const isPulled = pulled.has(row.item_index);
              const partial = row.status === "partial";
              const buyPrice = row.buy_price ?? 0;
              const buyRate = marketPrice && marketPrice > 0 ? Math.round((buyPrice / marketPrice) * 100) : null;
              return (
                <div
                  key={row.item_index}
                  onClick={tab === "pull" ? () => togglePulled(row.item_index) : undefined}
                  className={`flex items-center gap-3 rounded-lg border p-2 text-sm transition-colors ${
                    tab === "pull" ? "cursor-pointer hover:border-accent/50" : ""
                  } ${isPulled ? "border-border/60 bg-elevated/30 opacity-50" : "border-border"}`}
                >
                  {tab === "pull" && (
                    <span
                      className={`flex h-5 w-5 flex-shrink-0 items-center justify-center rounded border ${
                        isPulled ? "border-green-500 bg-green-500 text-white" : "border-border-input"
                      }`}
                    >
                      {isPulled && <Check size={13} strokeWidth={3} />}
                    </span>
                  )}
                  <span className="inline-flex flex-shrink-0 items-center gap-1 rounded bg-blue-600/80 px-1.5 py-1 font-mono text-[11px] font-medium text-white">
                    <MapPin size={10} />
                    {slotLabel}
                  </span>
                  {listing?.card.image_url_small && (
                    <img
                      src={listing.card.image_url_small}
                      alt=""
                      className="h-11 w-8 flex-shrink-0 rounded-sm object-cover"
                    />
                  )}
                  <div className="min-w-0 flex-1">
                    <div className={`truncate font-medium text-content-primary ${isPulled ? "line-through" : ""}`}>
                      {row.card_name}
                    </div>
                    <div className="truncate text-xs text-content-tertiary">
                      {row.edition} · {row.finish}
                      {row.variation ? ` · ${row.variation}` : ""}
                    </div>
                  </div>

                  <div className="flex-shrink-0 text-right font-mono text-xs">
                    <div className="text-green-500">
                      ${(buyPrice * Math.max(row.accepted_quantity, 1)).toFixed(2)}
                      {row.accepted_quantity > 1 && (
                        <span className="text-content-tertiary">
                          {" "}
                          ({row.accepted_quantity}
                          {partial ? ` of ${row.requested_quantity}` : ""}×)
                        </span>
                      )}
                    </div>
                    <div className="text-content-tertiary">
                      {marketPrice != null ? `mkt $${marketPrice.toFixed(2)}` : "mkt —"}
                      {buyRate != null && ` · ${buyRate}%`}
                    </div>
                  </div>

                  {skipReason && (
                    <span className="flex w-40 flex-shrink-0 items-center justify-end gap-1.5 text-xs text-content-tertiary">
                      {row.status === "ambiguous" ? (
                        <AlertTriangle size={14} className="text-yellow-500" />
                      ) : (
                        <XCircle size={14} className="text-red-500" />
                      )}
                      {skipReason}
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="flex items-center justify-between gap-3 border-t border-border px-5 py-4">
        <p className="text-xs text-content-tertiary">
          {allSkipped.length > 0
            ? `${allSkipped.length} card(s) will be excluded after confirmation.`
            : "All cards matched."}
        </p>
        <div className="flex gap-2">
          <button className="btn-secondary" onClick={onCancel}>
            Cancel
          </button>
          {mode === "queue" && (
            <button
              className="btn-secondary"
              disabled={acceptedCards === 0 || busy}
              onClick={() => onConfirm(pickedIndexes(), "download")}
              title="Skip the queue and download a CSV for just these cards"
            >
              Download now
            </button>
          )}
          <button
            className="btn-primary"
            disabled={acceptedCards === 0 || busy}
            onClick={() => onConfirm(pickedIndexes(), mode)}
          >
            {busy && <Loader2 size={14} className="animate-spin" />}
            {mode === "queue"
              ? `Add ${acceptedCards} to buylist queue`
              : mode === "sell"
                ? `Sell ${acceptedCards} to Card Kingdom`
                : `Download ${acceptedCards} accepted`}
          </button>
        </div>
      </div>
    </Modal>
  );
}

function TabButton({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      onClick={onClick}
      className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
        active ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
      }`}
    >
      {children}
    </button>
  );
}
