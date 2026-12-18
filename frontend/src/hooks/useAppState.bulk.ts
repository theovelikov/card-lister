import { CONDITIONS, getAvailableFinishes } from "@/types";
import type { Action, AppState } from "./useAppState.types";
import { computePrice } from "./useAppState.types";

export function bulkReducer(state: AppState, action: Action): AppState | null {
  switch (action.type) {
    case "BULK_UPDATE_CONDITION":
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (!state.selectedCardIds.has(c.id) || !c.listing) return c;
          if (c.listing.price_manually_set) {
            return {
              ...c,
              listing: {
                ...c.listing,
                condition: action.condition,
                condition_id: action.conditionId,
                condition_manually_set: true,
              },
            };
          }
          const updatedListing = {
            ...c.listing,
            condition: action.condition,
            condition_id: action.conditionId,
            condition_manually_set: true,
            price_manually_set: false,
          };
          const newPrice = computePrice(updatedListing.card, state.settings, updatedListing.finish, action.condition);
          if (newPrice !== null) updatedListing.price = newPrice;
          return { ...c, listing: updatedListing };
        }),
      };

    case "BULK_UPDATE_FINISH":
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (!state.selectedCardIds.has(c.id) || !c.listing) return c;
          const available = getAvailableFinishes(c.listing.card);
          if (!available.includes(action.finish)) return c;
          const updatedListing = {
            ...c.listing,
            finish: action.finish,
            finish_manually_set: true,
            price_manually_set: false,
          };
          const newPrice = computePrice(updatedListing.card, state.settings, action.finish, updatedListing.condition);
          if (newPrice !== null) updatedListing.price = newPrice;
          return { ...c, listing: updatedListing };
        }),
      };

    case "BULK_UPDATE_LANGUAGE":
      // No re-price: the matched card row is unchanged, and most languages have
      // no TCGplayer data of their own anyway (see UPDATE_LISTING).
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (!state.selectedCardIds.has(c.id) || !c.listing) return c;
          return {
            ...c,
            listing: { ...c.listing, language: action.language, language_manually_set: true },
          };
        }),
      };

    case "BULK_UPDATE_PRICE":
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (!state.selectedCardIds.has(c.id) || !c.listing) return c;
          if (action.floor && (c.listing.price ?? 0) >= action.price) return c;
          return { ...c, listing: { ...c.listing, price: action.price, price_manually_set: true } };
        }),
      };

    case "BULK_UPDATE_SCHEDULE":
      return {
        ...state,
        cards: state.cards.map((c) =>
          state.selectedCardIds.has(c.id) && c.listing
            ? { ...c, listing: { ...c.listing, scheduled_upload_time: action.scheduledTime } }
            : c
        ),
      };

    case "SET_SCHEDULE_INCREMENTAL": {
      const cardIdSet = new Set(action.cardIds);
      const startMs = new Date(action.startTime).getTime();
      const intervalMs = action.intervalMinutes * 60_000;
      let idx = 0;
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (!cardIdSet.has(c.id) || !c.listing) return c;
          const time = new Date(startMs + idx * intervalMs).toISOString();
          idx++;
          return { ...c, listing: { ...c.listing, scheduled_upload_time: time } };
        }),
      };
    }

    case "MARK_PUBLISHED": {
      const idMap = new Map(action.results.map((r) => [r.entry_id, r.listing_id]));
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (!c.listing) return c;
          const listingId = idMap.get(c.id);
          if (listingId === undefined && !idMap.has(c.id)) return c;
          return {
            ...c,
            listing: {
              ...c.listing,
              ebay_published: true,
              ebay_listing_id: listingId ?? undefined,
            },
          };
        }),
      };
    }

    case "BULK_DELETE": {
      const idsToRemove = state.selectedCardIds;
      return {
        ...state,
        cards: state.cards.filter((c) => !idsToRemove.has(c.id)),
        sessions: state.sessions.map((s) => ({
          ...s,
          cardIds: s.cardIds.filter((cid) => !idsToRemove.has(cid)),
        })),
        selectedCardIds: new Set(),
      };
    }

    case "BULK_CLEAR_SCHEDULE":
      return {
        ...state,
        cards: state.cards.map((c) =>
          state.selectedCardIds.has(c.id) && c.listing
            ? { ...c, listing: { ...c.listing, scheduled_upload_time: undefined } }
            : c
        ),
      };

    case "BULK_RESET_PRICE":
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (!state.selectedCardIds.has(c.id) || !c.listing) return c;
          const updatedListing = { ...c.listing, price_manually_set: false };
          const newPrice = computePrice(
            updatedListing.card,
            state.settings,
            updatedListing.finish,
            updatedListing.condition
          );
          if (newPrice !== null) updatedListing.price = newPrice;
          return { ...c, listing: updatedListing };
        }),
      };

    case "BULK_ADJUST_PRICE":
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (!state.selectedCardIds.has(c.id) || !c.listing) return c;
          const currentPrice = c.listing.price ?? 0;
          const newPrice = Math.max(0.01, +(currentPrice + action.amount).toFixed(2));
          return { ...c, listing: { ...c.listing, price: newPrice, price_manually_set: true } };
        }),
      };

    case "BULK_SET_CATALOG_IMAGES":
      // Pictures don't affect price, so nothing to recompute. Cards with no
      // catalog art are skipped: the publish would fall back to their scans
      // anyway, and a flag that does nothing only misleads.
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (!state.selectedCardIds.has(c.id) || !c.listing) return c;
          if (action.enabled && !c.listing.card.image_url_large) return c;
          return { ...c, listing: { ...c.listing, use_catalog_images: action.enabled } };
        }),
      };

    case "BULK_ACCEPT_ESTIMATES":
      // Accept the scan-estimate suggestions (the amber "scan: X" chips) on the
      // selected cards: sub-NM condition estimates and disagreeing finish
      // estimates. Cards whose dropdowns already match keep their "auto" tag.
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (!state.selectedCardIds.has(c.id) || !c.listing || !c.result) return c;
          const updatedListing = { ...c.listing };
          let changed = false;

          const fin = c.result.finish_estimate;
          if (
            fin &&
            fin.finish !== updatedListing.finish &&
            getAvailableFinishes(updatedListing.card).includes(fin.finish)
          ) {
            updatedListing.finish = fin.finish;
            updatedListing.finish_manually_set = true;
            changed = true;
          }
          const cond = c.result.condition_estimate;
          if (cond && cond.condition !== "NM" && cond.condition !== updatedListing.condition) {
            const opt = CONDITIONS.find((o) => o.label === cond.condition);
            if (opt) {
              updatedListing.condition = opt.label;
              updatedListing.condition_id = opt.id;
              updatedListing.condition_manually_set = true;
              changed = true;
            }
          }
          if (!changed) return c;
          if (!updatedListing.price_manually_set) {
            const newPrice = computePrice(
              updatedListing.card,
              state.settings,
              updatedListing.finish,
              updatedListing.condition
            );
            if (newPrice !== null) updatedListing.price = newPrice;
          }
          return { ...c, listing: updatedListing };
        }),
      };

    case "BULK_MARK_PUBLISHED":
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (!state.selectedCardIds.has(c.id) || !c.listing) return c;
          return {
            ...c,
            listing: {
              ...c.listing,
              ebay_published: action.published,
              ...(action.published ? {} : { ebay_listing_id: undefined }),
            },
          };
        }),
      };

    default:
      return null;
  }
}
