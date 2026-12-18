import { useListSort } from "@/hooks/useListSort";
import { usePersistentState } from "@/hooks/usePersistentState";
import { useToast } from "@/hooks/useToast";
import { getCachedCardkingdomOffers, queueCardkingdomSlots, scanCardkingdomOffers } from "@/lib/api";
import type { CardkingdomOffer, CardkingdomOfferScan } from "@/types";
import { useCallback, useEffect, useMemo, useState } from "react";

/**
 * Deliberately not the preflight modal's keys.
 *
 * The modal filters a handful of cards the user already picked, so it opens
 * with no threshold at all. This view ranks every Magic card on the shelf —
 * where Card Kingdom pays a median 11% of market — so it opens at 50% or the
 * screen is thousands of rows nobody wants. Sharing the keys would have let
 * one surface silently retune the other.
 */
const MIN_CASH_KEY = "cardkingdom-offers-min-cash";
const MIN_RATE_KEY = "cardkingdom-offers-min-rate";
/** Card Kingdom publishes only its cash price; the credit bonus is a setting. */
const CREDIT_MULTIPLIER_KEY = "cardkingdom-credit-multiplier";
/** Postage to Seattle, which the order has to clear before it is worth sending. */
const SHIPPING_COST_KEY = "cardkingdom-shipping-cost";

export const DEFAULT_CREDIT_MULTIPLIER = 1.3;
export const DEFAULT_SHIPPING_COST = 5;

export type OfferFilter = "recommended" | "buying" | "manual" | "not_buying" | "all";
export type OfferSortKey = "rate" | "ck_cash" | "market_price" | "ebay_price" | "card_name" | "days_listed";

/** Fraction of TCGplayer market that Card Kingdom's cash offer represents. */
export function buyRate(offer: Pick<CardkingdomOffer, "ck_cash" | "market_price">): number | null {
  if (!offer.ck_cash || !offer.market_price) return null;
  return offer.ck_cash / offer.market_price;
}

/**
 * Card Kingdom's CSV importer carries only name, edition, foil and quantity —
 * so a printing they catalog under a variation ("Extended Art", "Showcase"),
 * or one that matched more than one of their products, has to be added to the
 * sell cart by hand. Flagging them beats letting the import silently pick the
 * wrong printing.
 */
export function needsManualEntry(offer: CardkingdomOffer): boolean {
  return offer.ck_status === "ambiguous" || (Boolean(offer.ck_variation) && Boolean(offer.ck_cash));
}

const SORT_VALUES: Record<OfferSortKey, (offer: CardkingdomOffer) => number | string> = {
  rate: (offer) => buyRate(offer) ?? -1,
  ck_cash: (offer) => offer.ck_cash ?? -1,
  market_price: (offer) => offer.market_price ?? -1,
  ebay_price: (offer) => offer.ebay_price ?? -1,
  days_listed: (offer) => offer.days_listed ?? -1,
  card_name: (offer) => offer.card_name,
};

export function useCardkingdomOffers(onQueued?: () => void) {
  const { toast, showToast } = useToast();
  const [scan, setScan] = useState<CardkingdomOfferScan | null>(null);
  const [loading, setLoading] = useState(true);
  const [scanning, setScanning] = useState(false);
  const [queueing, setQueueing] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [filter, setFilter] = usePersistentState<OfferFilter>("cardkingdom-offer-filter", "recommended");
  const [minCash, setMinCash] = usePersistentState(MIN_CASH_KEY, 0);
  const [minRate, setMinRate] = usePersistentState(MIN_RATE_KEY, 50);
  const [creditMultiplier, setCreditMultiplier] = usePersistentState(CREDIT_MULTIPLIER_KEY, DEFAULT_CREDIT_MULTIPLIER);
  const [shippingCost, setShippingCost] = usePersistentState(SHIPPING_COST_KEY, DEFAULT_SHIPPING_COST);
  const { sortKey, sortDir, handleSort } = useListSort<OfferSortKey>("rate", "desc");

  useEffect(() => {
    getCachedCardkingdomOffers()
      .then(setScan)
      .catch(() => showToast("Couldn't load the last buylist scan", "error"))
      .finally(() => setLoading(false));
  }, [showToast]);

  const runScan = useCallback(
    async (forceEnrich = false) => {
      setScanning(true);
      try {
        setScan(await scanCardkingdomOffers(forceEnrich));
        setSelected(new Set());
      } catch (err) {
        showToast(err instanceof Error ? err.message : "Buylist scan failed", "error");
      } finally {
        setScanning(false);
      }
    },
    [showToast]
  );

  const offers = useMemo(() => scan?.items ?? [], [scan]);

  /** Card Kingdom is buying it, and it clears both thresholds. */
  const isRecommended = useCallback(
    (offer: CardkingdomOffer) => {
      if (!offer.ck_cash || offer.ck_cash < minCash) return false;
      const rate = buyRate(offer);
      return minRate <= 0 || (rate !== null && rate * 100 >= minRate);
    },
    [minCash, minRate]
  );

  const counts = useMemo(
    () => ({
      recommended: offers.filter(isRecommended).length,
      buying: offers.filter((offer) => offer.ck_cash).length,
      manual: offers.filter(needsManualEntry).length,
      not_buying: offers.filter((offer) => !offer.ck_cash).length,
      all: offers.length,
    }),
    [offers, isRecommended]
  );

  const visible = useMemo(() => {
    const matches: Record<OfferFilter, (offer: CardkingdomOffer) => boolean> = {
      recommended: isRecommended,
      buying: (offer) => Boolean(offer.ck_cash),
      manual: needsManualEntry,
      not_buying: (offer) => !offer.ck_cash,
      all: () => true,
    };
    const rows = offers.filter(matches[filter]);
    if (!sortKey) return rows;
    const read = SORT_VALUES[sortKey];
    return [...rows].sort((a, b) => {
      const left = read(a);
      const right = read(b);
      const cmp = typeof left === "string" ? left.localeCompare(right as string) : left - (right as number);
      return sortDir === "asc" ? cmp : -cmp;
    });
  }, [offers, filter, isRecommended, sortKey, sortDir]);

  const toggleSelect = useCallback((slot: string) => {
    setSelected((current) => {
      const next = new Set(current);
      if (!next.delete(slot)) next.add(slot);
      return next;
    });
  }, []);

  const selectableVisible = useMemo(() => visible.filter((offer) => offer.ck_cash && !offer.queued), [visible]);

  const toggleSelectAll = useCallback(() => {
    setSelected((current) => {
      const allSelected =
        selectableVisible.length > 0 && selectableVisible.every((offer) => current.has(offer.storage_location));
      return allSelected ? new Set() : new Set(selectableVisible.map((offer) => offer.storage_location));
    });
  }, [selectableVisible]);

  const selectedTotals = useMemo(() => {
    const rows = offers.filter((offer) => selected.has(offer.storage_location));
    return {
      count: rows.length,
      cash: rows.reduce((sum, offer) => sum + (offer.ck_cash ?? 0), 0),
      market: rows.reduce((sum, offer) => sum + (offer.market_price ?? 0), 0),
      // Card Kingdom caps an import at 500 lines / 5,000 cards, and a line is
      // one printing — so distinct printings, not copies, is the count to watch.
      lines: new Set(rows.map((offer) => `${offer.card_id}|${offer.finish}`)).size,
    };
  }, [offers, selected]);

  const queueSelected = useCallback(async () => {
    if (selected.size === 0) return;
    setQueueing(true);
    const slots = [...selected];
    try {
      const result = await queueCardkingdomSlots(slots);
      setScan((current) =>
        current
          ? {
              ...current,
              items: current.items.map((offer) =>
                selected.has(offer.storage_location) ? { ...offer, queued: true } : offer
              ),
            }
          : current
      );
      setSelected(new Set());
      onQueued?.();
      showToast(`${result.added + result.updated} card(s) added to the pull queue`, "success");
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Couldn't queue those cards", "error");
    } finally {
      setQueueing(false);
    }
  }, [selected, onQueued, showToast]);

  return {
    toast,
    scan,
    loading,
    scanning,
    queueing,
    runScan,
    visible,
    counts,
    filter,
    setFilter,
    minCash,
    setMinCash,
    minRate,
    setMinRate,
    creditMultiplier,
    setCreditMultiplier,
    shippingCost,
    setShippingCost,
    sortKey,
    sortDir,
    handleSort,
    selected,
    toggleSelect,
    toggleSelectAll,
    selectableVisible,
    selectedTotals,
    queueSelected,
  };
}
