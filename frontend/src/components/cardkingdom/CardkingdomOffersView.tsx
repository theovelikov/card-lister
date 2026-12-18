import { Toast } from "@/components/inventory/Toast";
import NumberInput from "@/components/ui/NumberInput";
import { useCardkingdomOffers, type OfferFilter, type OfferSortKey } from "@/hooks/useCardkingdomOffers";
import type { CardkingdomOffer } from "@/types";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown, ArrowUp, ArrowUpDown, ListPlus, Loader2, RefreshCw, Search } from "lucide-react";
import { useRef } from "react";
import { CardkingdomOfferRow } from "./CardkingdomOfferRow";

const GRID_COLS = "28px 44px 1fr 80px 80px 80px 64px 70px 52px 52px 34px";

// Card Kingdom's import tool caps a file at 500 line items and 5,000 cards.
const MAX_CSV_LINES = 500;
const MAX_CSV_CARDS = 5000;

const FILTER_CHIPS: { key: OfferFilter; label: string }[] = [
  { key: "recommended", label: "Recommended" },
  { key: "buying", label: "Buying" },
  { key: "manual", label: "Manual entry" },
  { key: "not_buying", label: "Not buying" },
  { key: "all", label: "All" },
];

interface Props {
  onQueued?: () => void;
}

/**
 * What Card Kingdom would pay for the Magic cards already listed on eBay.
 *
 * The verdict column is the buy rate — their cash offer as a share of
 * TCGplayer market. A buylist offer is always a fraction of a card's value, so
 * that fraction, not the raw dollars, is what says whether a sale is worth
 * making. eBay price, listing age and views ride along as context.
 */
export function CardkingdomOffersView({ onQueued }: Props) {
  const offers = useCardkingdomOffers(onQueued);
  const scrollRef = useRef<HTMLDivElement>(null);

  const virtualizer = useVirtualizer({
    count: offers.visible.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 60,
    overscan: 12,
  });

  const SortHeader = ({ col, label, align }: { col: OfferSortKey; label: string; align?: "right" }) => {
    const Icon = offers.sortKey !== col ? ArrowUpDown : offers.sortDir === "asc" ? ArrowUp : ArrowDown;
    return (
      <button
        onClick={() => offers.handleSort(col)}
        className={`flex items-center gap-1 px-2 py-2.5 text-[10px] font-semibold uppercase tracking-wider text-content-muted transition-colors hover:text-content-secondary ${
          align === "right" ? "ml-auto flex-row-reverse" : ""
        }`}
      >
        {label}
        <Icon size={10} className={offers.sortKey === col ? "text-accent" : "text-content-faint"} />
      </button>
    );
  };

  const { selectedTotals } = offers;
  const overLineCap = selectedTotals.lines > MAX_CSV_LINES;
  const overCardCap = selectedTotals.count > MAX_CSV_CARDS;
  const allVisibleSelected =
    offers.selectableVisible.length > 0 &&
    offers.selectableVisible.every((offer: CardkingdomOffer) => offers.selected.has(offer.storage_location));

  return (
    <div className="space-y-3">
      <Toast toast={offers.toast} />

      {/* Scan controls + headline totals */}
      <div className="flex flex-wrap items-end justify-between gap-3 rounded-xl border border-overlay/[0.07] bg-overlay/[0.03] px-4 py-3">
        <div className="flex flex-wrap items-center gap-5">
          <Stat label="Listed" value={String(offers.scan?.total_scanned ?? 0)} className="text-content-primary" />
          <Stat label="CK buying" value={String(offers.scan?.total_buying ?? 0)} className="text-accent" />
          <Stat
            label="CK cash"
            value={`$${(offers.scan?.ck_cash_total ?? 0).toFixed(2)}`}
            className="text-green-600 dark:text-green-400"
          />
          <Stat
            label="TCG market"
            value={`$${(offers.scan?.market_total ?? 0).toFixed(2)}`}
            className="text-content-secondary"
          />
        </div>
        <div className="flex items-center gap-3">
          {offers.scan?.catalog_created_at && (
            <span className="text-[11px] text-content-faint">Buylist {offers.scan.catalog_created_at}</span>
          )}
          <button
            className="btn-primary px-3 py-1.5 text-xs"
            disabled={offers.scanning}
            onClick={() => offers.runScan(false)}
          >
            {offers.scanning ? <Loader2 size={13} className="animate-spin" /> : <Search size={13} />}
            {offers.scan ? "Re-scan" : "Scan eBay listings"}
          </button>
          <button
            className="btn-secondary px-3 py-1.5 text-xs"
            disabled={offers.scanning}
            title="Re-pull TCGplayer prices before scanning (slow — one fetch per Magic set)"
            onClick={() => offers.runScan(true)}
          >
            <RefreshCw size={13} />
            Refresh prices
          </button>
        </div>
      </div>

      {/* Thresholds */}
      <div className="flex flex-wrap items-center gap-4 rounded-xl border border-border px-4 py-2.5 text-xs">
        <Threshold label="Min cash" hint="Ignore offers below this">
          <NumberInput
            value={offers.minCash === 0 ? "" : offers.minCash}
            onChange={(value) => offers.setMinCash(value ?? 0)}
            min={0}
            step={0.25}
            prefix="$"
            placeholder="0.00"
            className="w-20"
          />
        </Threshold>
        <Threshold label="Min buy rate" hint="Share of TCG market they pay">
          <div className="flex items-center gap-1">
            <NumberInput
              value={offers.minRate === 0 ? "" : offers.minRate}
              onChange={(value) => offers.setMinRate(value ?? 0)}
              min={0}
              max={200}
              step={5}
              placeholder="0"
              className="w-16"
            />
            <span className="text-content-tertiary">%</span>
          </div>
        </Threshold>
        <Threshold label="Postage" hint="What it costs you to ship the box — the order has to clear it">
          <NumberInput
            value={offers.shippingCost}
            onChange={(value) => offers.setShippingCost(value ?? 0)}
            min={0}
            step={0.5}
            prefix="$"
            className="w-20"
          />
        </Threshold>
        <Threshold label="Credit bonus" hint="Card Kingdom publishes only cash">
          <div className="flex items-center gap-1">
            <span className="text-content-tertiary">×</span>
            <NumberInput
              value={offers.creditMultiplier}
              onChange={(value) => offers.setCreditMultiplier(value ?? 1)}
              min={1}
              max={3}
              step={0.05}
              className="w-16"
            />
          </div>
        </Threshold>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap gap-1">
        {FILTER_CHIPS.map(({ key, label }) => (
          <button
            key={key}
            onClick={() => offers.setFilter(key)}
            className={`rounded-lg px-2.5 py-1 text-xs font-medium transition-colors ${
              offers.filter === key ? "bg-accent/15 text-accent" : "text-content-tertiary hover:text-content-primary"
            }`}
          >
            {label} <span className="tabular-nums opacity-60">{offers.counts[key]}</span>
          </button>
        ))}
      </div>

      {/* Bulk bar */}
      <div className="overflow-hidden rounded-xl border border-overlay/[0.07] bg-overlay/[0.03] shadow-panel">
        <div className="h-0.5 bg-gradient-to-r from-amber-400 to-accent" />
        <div className="flex flex-col gap-2 px-4 py-2.5 md:flex-row md:items-center md:gap-5">
          <div className="flex min-w-0 flex-1 items-center gap-5">
            <Stat label="Selected" value={String(selectedTotals.count)} className="text-accent" />
            <Stat
              label="Cash"
              value={`$${selectedTotals.cash.toFixed(2)}`}
              className="text-green-600 dark:text-green-400"
            />
            <Stat
              label="Credit"
              value={`$${(selectedTotals.cash * offers.creditMultiplier).toFixed(2)}`}
              className="text-content-secondary"
            />
            <Stat label="CSV lines" value={`${selectedTotals.lines}`} className="text-content-secondary" />
            <Stat
              label="After postage"
              value={`$${(selectedTotals.cash - offers.shippingCost).toFixed(2)}`}
              className={
                selectedTotals.cash > offers.shippingCost ? "text-green-600 dark:text-green-400" : "text-red-500"
              }
            />
          </div>
          <button
            className="btn-primary flex-shrink-0 px-3 py-1.5 text-xs"
            disabled={selectedTotals.count === 0 || offers.queueing || overLineCap || overCardCap}
            onClick={offers.queueSelected}
          >
            {offers.queueing ? <Loader2 size={13} className="animate-spin" /> : <ListPlus size={13} />}
            Add {selectedTotals.count > 0 ? selectedTotals.count : ""} to pull queue
          </button>
        </div>
        {(overLineCap || overCardCap) && (
          <p className="border-t border-amber-500/30 bg-amber-500/10 px-4 py-1.5 text-xs text-amber-600 dark:text-amber-400">
            Card Kingdom imports at most {MAX_CSV_LINES} lines and {MAX_CSV_CARDS.toLocaleString()} cards per file —
            this selection is {selectedTotals.lines} lines / {selectedTotals.count} cards. Split it into two orders.
          </p>
        )}
      </div>

      {/* Table */}
      <div className="overflow-x-auto rounded-xl border border-border bg-surface">
        <div
          className="grid min-w-[900px] items-center border-b border-border"
          style={{ gridTemplateColumns: GRID_COLS }}
        >
          <div className="flex items-center justify-center px-1 py-2.5">
            <input
              type="checkbox"
              checked={allVisibleSelected}
              disabled={offers.selectableVisible.length === 0}
              onChange={offers.toggleSelectAll}
              className="accent-accent disabled:opacity-30"
            />
          </div>
          <div />
          <SortHeader col="card_name" label="Card" />
          <SortHeader col="ck_cash" label="CK cash" align="right" />
          <div className="px-2 py-2.5 text-right text-[10px] font-semibold uppercase tracking-wider text-content-muted">
            Credit
          </div>
          <SortHeader col="market_price" label="TCG mkt" align="right" />
          <SortHeader col="rate" label="Rate" align="right" />
          <SortHeader col="ebay_price" label="eBay" align="right" />
          <SortHeader col="days_listed" label="Age" align="right" />
          <div className="px-2 py-2.5 text-right text-[10px] font-semibold uppercase tracking-wider text-content-muted">
            Views
          </div>
          <div />
        </div>

        {offers.loading ? (
          <div className="flex justify-center py-16 text-content-tertiary">
            <Loader2 size={20} className="animate-spin" />
          </div>
        ) : offers.visible.length === 0 ? (
          <p className="px-4 py-16 text-center text-sm text-content-tertiary">
            {offers.scan
              ? "Nothing here. Card Kingdom pays a small fraction of market on most cards — try lowering the minimum buy rate, or the Buying filter."
              : "No scan yet. Hit Scan eBay listings to price your Magic against today's buylist."}
          </p>
        ) : (
          <div
            ref={scrollRef}
            className="min-w-[900px] overflow-auto"
            style={{ maxHeight: "calc(100dvh - 480px)", minHeight: 240 }}
          >
            <div style={{ height: virtualizer.getTotalSize(), position: "relative" }}>
              {virtualizer.getVirtualItems().map((virtualRow) => {
                const offer = offers.visible[virtualRow.index];
                return (
                  <CardkingdomOfferRow
                    key={offer.storage_location}
                    offer={offer}
                    isSelected={offers.selected.has(offer.storage_location)}
                    creditMultiplier={offers.creditMultiplier}
                    gridCols={GRID_COLS}
                    onToggleSelect={offers.toggleSelect}
                    style={{
                      position: "absolute",
                      top: 0,
                      left: 0,
                      width: "100%",
                      height: virtualRow.size,
                      transform: `translateY(${virtualRow.start}px)`,
                    }}
                  />
                );
              })}
            </div>
          </div>
        )}

        <div className="border-t border-border px-4 py-2">
          <p className="text-xs text-content-faint">
            {offers.visible.length.toLocaleString()} card{offers.visible.length !== 1 ? "s" : ""}
            {offers.selected.size > 0 && ` · ${offers.selected.size} selected`}
            {offers.scan && ` · scanned in ${offers.scan.scan_duration_seconds}s`}
          </p>
        </div>
      </div>
    </div>
  );
}

function Stat({ label, value, className }: { label: string; value: string; className: string }) {
  return (
    <div>
      <p className="text-[10px] font-medium text-content-muted">{label}</p>
      <p className={`font-mono text-base font-bold tabular-nums ${className}`}>{value}</p>
    </div>
  );
}

function Threshold({ label, hint, children }: { label: string; hint: string; children: React.ReactNode }) {
  return (
    <label className="flex items-center gap-2" title={hint}>
      <span className="font-medium text-content-secondary">{label}</span>
      {children}
    </label>
  );
}
