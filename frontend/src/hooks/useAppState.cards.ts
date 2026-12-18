import { effectiveLanguage } from "@/lib/listingUtils";
import type { CardEntry, EbayExportSettings, IdentificationResponse } from "@/types";
import { displayName, getAvailableFinishes } from "@/types";
import type { Action, AppState } from "./useAppState.types";
import { applyPriceToCard, computePrice, createListingFromResult } from "./useAppState.types";

export function applyIdentificationResult(
  existing: CardEntry,
  result: IdentificationResponse,
  settings: EbayExportSettings
): CardEntry {
  const listing = createListingFromResult(result, settings);
  if (existing.listing) {
    const prev = existing.listing;
    if (prev.scheduled_upload_time) listing.scheduled_upload_time = prev.scheduled_upload_time;
    if (prev.custom_title) listing.custom_title = prev.custom_title;
    if (prev.ebay_published) listing.ebay_published = prev.ebay_published;
    if (prev.ebay_listing_id) listing.ebay_listing_id = prev.ebay_listing_id;
    if (prev.image_urls.length > 0) listing.image_urls = prev.image_urls;
    const newAvailable = getAvailableFinishes(result.top_match.card);
    if (newAvailable.includes(prev.finish)) {
      listing.finish = prev.finish;
      listing.finish_manually_set = prev.finish_manually_set;
    } else {
      listing.finish = newAvailable[0] ?? prev.finish;
    }
    listing.condition = prev.condition;
    listing.condition_id = prev.condition_id;
    listing.condition_manually_set = prev.condition_manually_set;
    // Survive a rescan: the physical card's language doesn't change because we
    // re-ran identification, so a deliberate override must not be thrown away.
    if (prev.language_manually_set) {
      listing.language = prev.language;
      listing.language_manually_set = true;
    }
    if (prev.price_manually_set) {
      listing.price_manually_set = true;
      listing.price = prev.price;
    } else {
      const newPrice = computePrice(result.top_match.card, settings, listing.finish, prev.condition);
      listing.price = newPrice !== null && newPrice > (prev.price ?? 0) ? newPrice : prev.price;
    }
  }
  return { ...existing, status: "identified", result, listing };
}

export function cardReducer(state: AppState, action: Action): AppState | null {
  switch (action.type) {
    case "ADD_CARDS":
      return { ...state, cards: [...state.cards, ...action.cards] };

    case "UPDATE_CARD":
      return {
        ...state,
        cards: state.cards.map((c) => (c.id === action.id ? { ...c, ...action.updates } : c)),
      };

    case "REMOVE_CARD": {
      const removedCard = state.cards.find((c) => c.id === action.id);
      const nextSelected = new Set(state.selectedCardIds);
      nextSelected.delete(action.id);
      const nextSessions = removedCard
        ? state.sessions.map((s) =>
            s.id === removedCard.sessionId ? { ...s, cardIds: s.cardIds.filter((cid) => cid !== action.id) } : s
          )
        : state.sessions;
      return {
        ...state,
        cards: state.cards.filter((c) => c.id !== action.id),
        sessions: nextSessions,
        selectedCardIds: nextSelected,
      };
    }

    case "CLEAR_CARDS":
      return {
        ...state,
        cards: [],
        sessions: [],
        selectedCardIds: new Set(),
        activeSessionId: null,
        activeSessionName: null,
        activeSessionLanguage: "en",
      };

    case "SET_IDENTIFICATION": {
      const existing = state.cards.find((c) => c.id === action.id);
      if (!existing) return state;
      const updated = applyIdentificationResult(existing, action.result, state.settings);
      return {
        ...state,
        cards: state.cards.map((c) => (c.id === action.id ? updated : c)),
      };
    }

    case "UPDATE_LISTING":
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (c.id !== action.id || !c.listing) return c;
          const updatedListing = { ...c.listing, ...action.listing };
          const finishChanged = "finish" in action.listing && action.listing.finish !== c.listing.finish;
          const conditionChanged = "condition" in action.listing && action.listing.condition !== c.listing.condition;
          const languageChanged = "language" in action.listing && action.listing.language !== c.listing.language;
          if (finishChanged) updatedListing.finish_manually_set = true;
          if (conditionChanged) updatedListing.condition_manually_set = true;
          // Deliberately NOT a re-price trigger: language doesn't change which
          // card row we matched, so the cached variant price is still the best
          // number we have (German/Spanish have no TCGplayer data at all).
          if (languageChanged) updatedListing.language_manually_set = true;
          if ("price" in action.listing) {
            updatedListing.price_manually_set = true;
          } else if (finishChanged || conditionChanged) {
            updatedListing.price_manually_set = false;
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

    case "ASSIGN_STORAGE":
      return {
        ...state,
        cards: state.cards.map((c) =>
          c.id === action.id
            ? {
                ...c,
                storage: action.storage,
                listing: c.listing ? { ...c.listing, storage: action.storage } : c.listing,
              }
            : c
        ),
      };

    case "ENRICH_PRICES": {
      const priceMap = action.prices;
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (!c.result) return c;

          const topId = c.result.top_match.card.id;
          const topPrice = priceMap[topId];
          const updatedTopCard = topPrice
            ? applyPriceToCard(c.result.top_match.card, topPrice)
            : c.result.top_match.card;

          const updatedAlts = c.result.alternatives.map((alt) => {
            const altPrice = priceMap[alt.card.id];
            return altPrice ? { ...alt, card: applyPriceToCard(alt.card, altPrice) } : alt;
          });

          const updatedResult: IdentificationResponse = {
            ...c.result,
            top_match: { ...c.result.top_match, card: updatedTopCard },
            alternatives: updatedAlts,
          };

          let updatedListing = c.listing;
          if (updatedListing && topPrice) {
            const enrichedCard = applyPriceToCard(updatedListing.card, topPrice);
            const availableFinishes = getAvailableFinishes(enrichedCard);
            const finishStillAvailable = availableFinishes.includes(updatedListing.finish);
            const enrichedFinish = finishStillAvailable
              ? updatedListing.finish
              : (availableFinishes[0] ?? updatedListing.finish);
            if (updatedListing.price_manually_set) {
              updatedListing = {
                ...updatedListing,
                card: enrichedCard,
                finish: enrichedFinish,
                finish_manually_set: finishStillAvailable ? updatedListing.finish_manually_set : false,
              };
            } else {
              const newPrice = computePrice(enrichedCard, state.settings, enrichedFinish, updatedListing.condition);
              updatedListing = {
                ...updatedListing,
                card: enrichedCard,
                finish: enrichedFinish,
                finish_manually_set: finishStillAvailable ? updatedListing.finish_manually_set : false,
                price: newPrice !== null ? newPrice : updatedListing.price,
              };
            }
          }

          return { ...c, result: updatedResult, listing: updatedListing };
        }),
      };
    }

    case "APPLY_EXISTING_LISTINGS": {
      const matchMap = action.matches;
      return {
        ...state,
        cards: state.cards.map((c) => {
          if (!c.listing) return c;
          const lang = effectiveLanguage(state.activeSessionLanguage, c.listing.card.language, c.listing.language);
          const key = `${displayName(c.listing.card)}|${c.listing.card.set_name}|${c.listing.card.number}|${c.listing.finish}|${c.listing.condition}|${lang}`;
          const match = matchMap[key];
          if (!match) return c;

          const updatedListing = { ...c.listing };
          if (match.exact_match) {
            updatedListing.existing_listing = match.exact_match;
            if (!c.listing.price_manually_set && match.exact_match.price != null) {
              updatedListing.price = match.exact_match.price;
              updatedListing.ebay_listing_id = match.exact_match.ebay_item_id;
            }
          }
          if (match.related.length > 0) {
            updatedListing.related_listings = match.related;
          }
          return { ...c, listing: updatedListing };
        }),
      };
    }

    default:
      return null;
  }
}
