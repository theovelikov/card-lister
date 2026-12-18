import {
  makeCard,
  makeCardEntry,
  makeFinishEstimate,
  makeIdentificationResponse,
  makeIdentificationResult,
  makeListingItem,
  makeUploadSession,
} from "@/__tests__/fixtures/cards";
import { AppProvider, useAppState } from "@/hooks/useAppState";
import { applyPriceToCard } from "@/hooks/useAppState.types";
import { getVariantMarketPrice } from "@/pages/reviewUtils";
import type { CardEntry } from "@/types";
import { getAvailableFinishes } from "@/types";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";

vi.mock("@/lib/sessionStorage", () => ({
  saveSession: vi.fn(),
  getSession: vi.fn().mockResolvedValue(null),
  setActiveSessionId: vi.fn(),
  getActiveSessionId: vi.fn(() => null),
  clearActiveSessionId: vi.fn(),
  deserializeCards: vi.fn(async (cards: unknown[]) => cards),
  serializeCards: vi.fn(async (cards: unknown[]) => cards),
}));

function renderAppHook() {
  return renderHook(() => useAppState(), {
    wrapper: ({ children }: { children: ReactNode }) => <AppProvider>{children}</AppProvider>,
  });
}

describe("useAppState", () => {
  describe("REMOVE_CARD", () => {
    it("removes card from state", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({ id: "c1" });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({ type: "REMOVE_CARD", id: "c1" });
      });
      expect(result.current.state.cards).toHaveLength(0);
    });

    it("clears removed card from selection", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({ id: "c1", status: "identified" });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
      });
      expect(result.current.state.selectedCardIds.has("c1")).toBe(true);

      act(() => {
        result.current.dispatch({ type: "REMOVE_CARD", id: "c1" });
      });
      expect(result.current.state.selectedCardIds.has("c1")).toBe(false);
    });

    it("updates session cardIds when removing a card", () => {
      const { result } = renderAppHook();
      const session = makeUploadSession({ id: "s1", cardIds: ["c1", "c2"] });
      const card = makeCardEntry({ id: "c1", sessionId: "s1" });

      act(() => {
        result.current.dispatch({ type: "ADD_SESSION", session });
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({ type: "REMOVE_CARD", id: "c1" });
      });

      const updatedSession = result.current.state.sessions.find((s) => s.id === "s1");
      expect(updatedSession?.cardIds).toEqual(["c2"]);
    });
  });

  describe("CLEAR_CARDS", () => {
    it("resets cards, sessions, selection, and active session", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({ id: "c1" });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
      });
      act(() => {
        result.current.dispatch({ type: "CLEAR_CARDS" });
      });

      expect(result.current.state.cards).toHaveLength(0);
      expect(result.current.state.sessions).toHaveLength(0);
      expect(result.current.state.selectedCardIds.size).toBe(0);
      expect(result.current.state.activeSessionId).toBeNull();
      expect(result.current.state.activeSessionName).toBeNull();
    });
  });

  describe("SET_IDENTIFICATION", () => {
    it("creates listing with guessed finish and computed price", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({ id: "c1", status: "uploading", result: undefined, listing: undefined });
      const identResult = makeIdentificationResponse({
        top_match: makeIdentificationResult({
          card: makeCard({
            rarity: "Common",
            tcgplayer_price_market: 1.5,
          }),
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "SET_IDENTIFICATION",
          id: "c1",
          result: identResult,
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.status).toBe("identified");
      expect(updated?.listing).toBeDefined();
      expect(updated?.listing?.finish).toBe("Normal");
      expect(updated?.listing?.price).toBeGreaterThan(0);
    });

    it("guesses Holo finish for Holo Rare rarity", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({ id: "c1", status: "uploading", result: undefined, listing: undefined });
      const identResult = makeIdentificationResponse({
        top_match: makeIdentificationResult({
          card: makeCard({ rarity: "Holo Rare", tcgplayer_price_market: 5.0 }),
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "SET_IDENTIFICATION",
          id: "c1",
          result: identResult,
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.finish).toBe("Holo");
    });

    it("falls back to available finish when default_finish is not available for the card", () => {
      const { result } = renderAppHook();
      // Set default_finish to "Reverse Holo" in settings
      act(() => {
        result.current.dispatch({
          type: "UPDATE_SETTINGS",
          settings: { default_finish: "Reverse Holo" },
        });
      });

      const card = makeCardEntry({ id: "c1", status: "uploading", result: undefined, listing: undefined });
      // Ultra Rare only allows "Holo" — "Reverse Holo" should NOT be used
      const identResult = makeIdentificationResponse({
        top_match: makeIdentificationResult({
          card: makeCard({ rarity: "Ultra Rare", tcgplayer_price_market: 20.0 }),
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "SET_IDENTIFICATION",
          id: "c1",
          result: identResult,
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      // Reverse Holo is not available for Ultra Rare; should fall back to Holo
      expect(updated?.listing?.finish).toBe("Holo");
    });

    it("prefers the front-scan finish estimate over the guess when default_finish is auto", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({ id: "c1", status: "uploading", result: undefined, listing: undefined });
      // Common → guessFinish yields "Normal", but the estimate says Reverse Holo,
      // which IS available for a Common, so the estimate should win.
      const identResult = makeIdentificationResponse({
        top_match: makeIdentificationResult({
          card: makeCard({ rarity: "Common", tcgplayer_price_market: 1.5 }),
        }),
        finish_estimate: makeFinishEstimate({ finish: "Reverse Holo" }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({ type: "SET_IDENTIFICATION", id: "c1", result: identResult });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.finish).toBe("Reverse Holo");
    });

    it("ignores the finish estimate when it is not available for the card", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({ id: "c1", status: "uploading", result: undefined, listing: undefined });
      // Ultra Rare only allows "Holo"; the estimate's Reverse Holo is invalid, so
      // it must fall through to the rarity-based guess ("Holo").
      const identResult = makeIdentificationResponse({
        top_match: makeIdentificationResult({
          card: makeCard({ rarity: "Ultra Rare", tcgplayer_price_market: 20.0 }),
        }),
        finish_estimate: makeFinishEstimate({ finish: "Reverse Holo" }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({ type: "SET_IDENTIFICATION", id: "c1", result: identResult });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.finish).toBe("Holo");
    });

    it("lets an explicit default_finish override the finish estimate", () => {
      const { result } = renderAppHook();
      act(() => {
        result.current.dispatch({ type: "UPDATE_SETTINGS", settings: { default_finish: "Normal" } });
      });

      const card = makeCardEntry({ id: "c1", status: "uploading", result: undefined, listing: undefined });
      const identResult = makeIdentificationResponse({
        top_match: makeIdentificationResult({
          card: makeCard({ rarity: "Common", tcgplayer_price_market: 1.5 }),
        }),
        finish_estimate: makeFinishEstimate({ finish: "Reverse Holo" }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({ type: "SET_IDENTIFICATION", id: "c1", result: identResult });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      // Explicit user default wins over the front-scan estimate.
      expect(updated?.listing?.finish).toBe("Normal");
    });
  });

  describe("UPDATE_LISTING", () => {
    it("sets price_manually_set when price is in payload", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({ id: "c1" });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "UPDATE_LISTING",
          id: "c1",
          listing: { price: 9.99 },
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.price).toBe(9.99);
      expect(updated?.listing?.price_manually_set).toBe(true);
    });

    it("recalculates price on finish change", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        listing: makeListingItem({
          card: makeCard({
            rarity: "Rare",
            tcgplayer_price_market: 5.0,
            tcgplayer_prices: {
              holofoil: { market: 10.0 },
              reverse_holofoil: { market: 3.0 },
            },
          }),
          finish: "Holo",
          price: 10.0,
          condition: "NM",
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "UPDATE_LISTING",
          id: "c1",
          listing: { finish: "Reverse Holo" },
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.price_manually_set).toBe(false);
      expect(updated?.listing?.price).toBe(3.99);
    });

    it("recalculates price on condition change", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        listing: makeListingItem({
          card: makeCard({ tcgplayer_price_market: 10.0 }),
          finish: "Normal",
          condition: "NM",
          price: 10.0,
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "UPDATE_LISTING",
          id: "c1",
          listing: { condition: "LP" },
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.price_manually_set).toBe(false);
      // LP multiplier = 0.85, so 10.0 * 0.85 = 8.5, rounded to .99
      expect(updated?.listing?.price).toBe(8.99);
    });
  });

  describe("TOGGLE_SELECT / SELECT_ALL / DESELECT_ALL", () => {
    it("selects all provided ids", () => {
      const { result } = renderAppHook();

      act(() => {
        result.current.dispatch({
          type: "SELECT_ALL",
          ids: ["c1", "c2", "c3"],
        });
      });
      expect(result.current.state.selectedCardIds.size).toBe(3);
    });

    it("deselects all", () => {
      const { result } = renderAppHook();

      act(() => {
        result.current.dispatch({
          type: "SELECT_ALL",
          ids: ["c1", "c2"],
        });
      });
      act(() => {
        result.current.dispatch({ type: "DESELECT_ALL" });
      });
      expect(result.current.state.selectedCardIds.size).toBe(0);
    });
  });

  describe("BULK_UPDATE_CONDITION", () => {
    it("recalculates price for non-manually-set cards", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        listing: makeListingItem({
          card: makeCard({ tcgplayer_price_market: 10.0 }),
          condition: "NM",
          price: 10.0,
          price_manually_set: false,
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
      });
      act(() => {
        result.current.dispatch({
          type: "BULK_UPDATE_CONDITION",
          condition: "MP",
          conditionId: 5000,
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.condition).toBe("MP");
      // MP multiplier = 0.70, so 10.0 * 0.70 = 7.0, rounded to .99
      expect(updated?.listing?.price).toBe(7.99);
    });

    it("keeps price unchanged for manually-set price cards", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        listing: makeListingItem({
          card: makeCard({ tcgplayer_price_market: 10.0 }),
          condition: "NM",
          price: 25.0,
          price_manually_set: true,
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
      });
      act(() => {
        result.current.dispatch({
          type: "BULK_UPDATE_CONDITION",
          condition: "HP",
          conditionId: 6000,
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.condition).toBe("HP");
      expect(updated?.listing?.price).toBe(25.0);
    });
  });

  describe("BULK_UPDATE_FINISH", () => {
    it("applies finish only if available for the card", () => {
      const { result } = renderAppHook();
      // Ultra Rare only allows "Holo"
      const card = makeCardEntry({
        id: "c1",
        listing: makeListingItem({
          card: makeCard({ rarity: "Ultra Rare" }),
          finish: "Holo",
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
      });
      act(() => {
        result.current.dispatch({
          type: "BULK_UPDATE_FINISH",
          finish: "Normal",
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      // Normal is not available for Ultra Rare, so finish should remain Holo
      expect(updated?.listing?.finish).toBe("Holo");
    });

    it("applies finish when it is available", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        listing: makeListingItem({
          card: makeCard({ rarity: "Common" }),
          finish: "Normal",
          price: 1.0,
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
      });
      act(() => {
        result.current.dispatch({
          type: "BULK_UPDATE_FINISH",
          finish: "Reverse Holo",
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.finish).toBe("Reverse Holo");
    });
  });

  describe("BULK_UPDATE_PRICE", () => {
    it("sets price and marks as manually set", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({ id: "c1" });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
      });
      act(() => {
        result.current.dispatch({ type: "BULK_UPDATE_PRICE", price: 15.0 });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.price).toBe(15.0);
      expect(updated?.listing?.price_manually_set).toBe(true);
    });
  });

  describe("MARK_PUBLISHED", () => {
    it("does not mark entries with the same card ID but different entry IDs", () => {
      const { result } = renderAppHook();
      // Simulate the exact bug scenario: 3 copies of Ethan's Maggcargo, different finishes/copies
      const sharedCardId = "sv9-130";
      const card1 = makeCardEntry({
        id: "entry-pokeball-1",
        listing: makeListingItem({ card: makeCard({ id: sharedCardId }), finish: "Poke Ball Reverse" }),
      });
      const card2 = makeCardEntry({
        id: "entry-energy-1",
        listing: makeListingItem({ card: makeCard({ id: sharedCardId }), finish: "Energy Symbol Reverse" }),
      });
      const card3 = makeCardEntry({
        id: "entry-pokeball-2",
        listing: makeListingItem({ card: makeCard({ id: sharedCardId }), finish: "Poke Ball Reverse" }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card1, card2, card3] });
      });
      // Only publish the third copy
      act(() => {
        result.current.dispatch({
          type: "MARK_PUBLISHED",
          results: [{ entry_id: "entry-pokeball-2", listing_id: "ebay-999" }],
        });
      });

      const u1 = result.current.state.cards.find((c) => c.id === "entry-pokeball-1");
      const u2 = result.current.state.cards.find((c) => c.id === "entry-energy-1");
      const u3 = result.current.state.cards.find((c) => c.id === "entry-pokeball-2");
      // Only entry-pokeball-2 should be published
      expect(u1?.listing?.ebay_published).toBeUndefined();
      expect(u2?.listing?.ebay_published).toBeUndefined();
      expect(u3?.listing?.ebay_published).toBe(true);
      expect(u3?.listing?.ebay_listing_id).toBe("ebay-999");
    });

    it("marks multiple entries when given multiple entry IDs", () => {
      const { result } = renderAppHook();
      const card1 = makeCardEntry({
        id: "c1",
        listing: makeListingItem({ card: makeCard({ id: "sv9-130" }) }),
      });
      const card2 = makeCardEntry({
        id: "c2",
        listing: makeListingItem({ card: makeCard({ id: "sv9-130" }) }),
      });
      const card3 = makeCardEntry({
        id: "c3",
        listing: makeListingItem({ card: makeCard({ id: "sv9-130" }) }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card1, card2, card3] });
      });
      act(() => {
        result.current.dispatch({
          type: "MARK_PUBLISHED",
          results: [
            { entry_id: "c1", listing_id: "ebay-100" },
            { entry_id: "c3", listing_id: "ebay-100" },
          ],
        });
      });

      const u1 = result.current.state.cards.find((c) => c.id === "c1");
      const u2 = result.current.state.cards.find((c) => c.id === "c2");
      const u3 = result.current.state.cards.find((c) => c.id === "c3");
      expect(u1?.listing?.ebay_published).toBe(true);
      expect(u2?.listing?.ebay_published).toBeUndefined();
      expect(u3?.listing?.ebay_published).toBe(true);
    });
  });

  describe("BULK_DELETE", () => {
    it("removes selected cards and clears selection", () => {
      const { result } = renderAppHook();
      const cards = [makeCardEntry({ id: "c1" }), makeCardEntry({ id: "c2" }), makeCardEntry({ id: "c3" })];

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c2" });
      });
      act(() => {
        result.current.dispatch({ type: "BULK_DELETE" });
      });

      expect(result.current.state.cards).toHaveLength(1);
      expect(result.current.state.cards[0].id).toBe("c3");
      expect(result.current.state.selectedCardIds.size).toBe(0);
    });
  });

  describe("BULK_ADJUST_PRICE", () => {
    it("adjusts price by the given amount", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        listing: makeListingItem({ price: 5.0 }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
      });
      act(() => {
        result.current.dispatch({ type: "BULK_ADJUST_PRICE", amount: 2.5 });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.price).toBe(7.5);
      expect(updated?.listing?.price_manually_set).toBe(true);
    });

    it("enforces minimum price of 0.01", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        listing: makeListingItem({ price: 1.0 }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
      });
      act(() => {
        result.current.dispatch({ type: "BULK_ADJUST_PRICE", amount: -5.0 });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.price).toBe(0.01);
    });
  });

  describe("BULK_RESET_PRICE", () => {
    it("clears price_manually_set and recalculates price", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        listing: makeListingItem({
          card: makeCard({ tcgplayer_price_market: 8.0 }),
          price: 99.0,
          price_manually_set: true,
          condition: "NM",
          finish: "Normal",
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
      });
      act(() => {
        result.current.dispatch({ type: "BULK_RESET_PRICE" });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.price_manually_set).toBe(false);
      expect(updated?.listing?.price).toBe(8.99);
    });
  });

  describe("MERGE_SESSION_CARDS", () => {
    function loadIdentifyingSession(result: { current: ReturnType<typeof useAppState> }, cards: CardEntry[]) {
      act(() => {
        result.current.dispatch({
          type: "LOAD_SESSION",
          sessionId: "session-ingest",
          sessionName: "Box 9",
          cards,
          sessions: [makeUploadSession({ id: "session-ingest" })],
          status: "identifying",
        });
      });
    }

    it("fills in newly identified cards without touching the selection", () => {
      const { result } = renderAppHook();
      const pending = makeCardEntry({ id: "c1", status: "pending", result: undefined });
      const done = makeCardEntry({ id: "c2" });
      loadIdentifyingSession(result, [pending, done]);

      act(() => {
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c2" });
      });

      act(() => {
        result.current.dispatch({
          type: "MERGE_SESSION_CARDS",
          sessionId: "session-ingest",
          cards: [makeCardEntry({ id: "c1" }), done],
          status: "identifying",
        });
      });

      expect(result.current.state.cards.map((c) => c.status)).toEqual(["identified", "identified"]);
      expect([...result.current.state.selectedCardIds]).toEqual(["c2"]);
    });

    it("keeps the client's copy of a card the user has already edited", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({ id: "c1" });
      loadIdentifyingSession(result, [card]);

      act(() => {
        result.current.dispatch({ type: "UPDATE_LISTING", id: "c1", listing: { price: 42 } });
      });

      act(() => {
        result.current.dispatch({
          type: "MERGE_SESSION_CARDS",
          sessionId: "session-ingest",
          cards: [makeCardEntry({ id: "c1" })],
          status: "ready",
        });
      });

      expect(result.current.state.cards[0].listing?.price).toBe(42);
      expect(result.current.state.activeSessionStatus).toBe("ready");
    });

    it("ignores a poll that resolves after the user switched sessions", () => {
      const { result } = renderAppHook();
      loadIdentifyingSession(result, [makeCardEntry({ id: "c1", sessionId: "session-ingest" })]);

      // The in-flight fetch belongs to the drop the user just navigated away
      // from; merging it would swap another session's cards in under this one.
      act(() => {
        result.current.dispatch({
          type: "MERGE_SESSION_CARDS",
          sessionId: "session-other",
          cards: [makeCardEntry({ id: "other-1", sessionId: "session-other" })],
          status: "ready",
        });
      });

      expect(result.current.state.cards.map((c) => c.id)).toEqual(["c1"]);
      expect(result.current.state.activeSessionStatus).toBe("identifying");
    });
  });

  describe("LOAD_SESSION", () => {
    it("replaces cards/sessions but preserves global settings", () => {
      const { result } = renderAppHook();
      const cards = [makeCardEntry({ id: "loaded-1" })];
      const sessions = [makeUploadSession({ id: "s-loaded" })];

      const settingsBefore = result.current.state.settings;

      act(() => {
        result.current.dispatch({
          type: "LOAD_SESSION",
          sessionId: "session-abc",
          sessionName: "My Session",
          cards,
          sessions,
          language: "ja",
        });
      });

      expect(result.current.state.activeSessionId).toBe("session-abc");
      expect(result.current.state.activeSessionName).toBe("My Session");
      expect(result.current.state.activeSessionLanguage).toBe("ja");
      expect(result.current.state.cards).toHaveLength(1);
      expect(result.current.state.cards[0].id).toBe("loaded-1");
      expect(result.current.state.sessions).toHaveLength(1);
      expect(result.current.state.settings).toBe(settingsBefore);
      expect(result.current.state.selectedCardIds.size).toBe(0);
    });

    it("infers language from card data when session has no language", () => {
      const { result } = renderAppHook();
      const jaCard = makeCardEntry({
        id: "ja-card-1",
        result: makeIdentificationResponse({
          top_match: makeIdentificationResult({
            card: makeCard({ id: "ja-SV11B-031", language: "ja" }),
          }),
        }),
      });

      act(() => {
        result.current.dispatch({
          type: "LOAD_SESSION",
          sessionId: "session-ja",
          sessionName: "JA Session",
          cards: [jaCard],
          sessions: [],
          language: undefined,
        });
      });

      expect(result.current.state.activeSessionLanguage).toBe("ja");
    });
  });

  describe("ENRICH_PRICES", () => {
    it("updates card prices on top_match and listing", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        result: makeIdentificationResponse({
          top_match: makeIdentificationResult({
            card: makeCard({ id: "base1-25", tcgplayer_price_market: undefined }),
          }),
        }),
        listing: makeListingItem({
          card: makeCard({ id: "base1-25", tcgplayer_price_market: undefined }),
          price: undefined,
          price_manually_set: false,
          condition: "NM",
          finish: "Normal",
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "ENRICH_PRICES",
          prices: {
            "base1-25": {
              market: 12.5,
              low: 8.0,
              mid: 10.0,
              high: 15.0,
              url: "https://tcgplayer.com/card",
            },
          },
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.result?.top_match.card.tcgplayer_price_market).toBe(12.5);
      expect(updated?.listing?.card.tcgplayer_price_market).toBe(12.5);
      expect(updated?.listing?.price).toBe(12.99);
    });

    it("does not overwrite manually set prices", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        result: makeIdentificationResponse({
          top_match: makeIdentificationResult({
            card: makeCard({ id: "base1-25" }),
          }),
        }),
        listing: makeListingItem({
          card: makeCard({ id: "base1-25" }),
          price: 50.0,
          price_manually_set: true,
          condition: "NM",
          finish: "Normal",
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "ENRICH_PRICES",
          prices: {
            "base1-25": { market: 12.5 },
          },
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.price).toBe(50.0);
    });

    it("selects the only priced finish when enrichment replaces the initial guess", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        result: makeIdentificationResponse({
          top_match: makeIdentificationResult({
            card: makeCard({ id: "svp-187", rarity: "Promo", tcgplayer_prices: undefined }),
          }),
        }),
        listing: makeListingItem({
          card: makeCard({ id: "svp-187", rarity: "Promo", tcgplayer_prices: undefined }),
          price: undefined,
          price_manually_set: false,
          condition: "NM",
          finish: "Normal",
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "ENRICH_PRICES",
          prices: {
            "svp-187": {
              market: 0.28,
              prices: {
                "Cosmos Holofoil": {
                  market: 0.28,
                  low: 0.14,
                  mid: 0.36,
                  high: 25,
                  product_id: 627724,
                },
              },
            },
          },
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.finish).toBe("Cosmos Holo");
      expect(updated?.listing?.price).toBe(0.99);
    });
  });

  describe("computePrice indirectly via SET_IDENTIFICATION", () => {
    it("computes price from market price", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        status: "uploading",
        result: undefined,
        listing: undefined,
      });
      const identResult = makeIdentificationResponse({
        top_match: makeIdentificationResult({
          card: makeCard({
            rarity: "Common",
            tcgplayer_price_market: 4.0,
          }),
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "SET_IDENTIFICATION",
          id: "c1",
          result: identResult,
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.price).toBe(4.99);
    });
  });

  describe("UPDATE_CARD", () => {
    it("merges partial updates into the target card", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({ id: "c1", status: "uploading" });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "UPDATE_CARD",
          id: "c1",
          updates: { status: "error" },
        });
      });

      expect(result.current.state.cards.find((c) => c.id === "c1")?.status).toBe("error");
    });

    it("does not affect other cards", () => {
      const { result } = renderAppHook();
      act(() => {
        result.current.dispatch({
          type: "ADD_CARDS",
          cards: [makeCardEntry({ id: "c1", status: "uploading" }), makeCardEntry({ id: "c2", status: "uploading" })],
        });
      });
      act(() => {
        result.current.dispatch({
          type: "UPDATE_CARD",
          id: "c1",
          updates: { status: "identified" },
        });
      });

      expect(result.current.state.cards.find((c) => c.id === "c2")?.status).toBe("uploading");
    });
  });

  describe("UPDATE_SETTINGS", () => {
    it("merges partial settings", () => {
      const { result } = renderAppHook();

      act(() => {
        result.current.dispatch({
          type: "UPDATE_SETTINGS",
          settings: { floor_price: 5.0, shipping_cost: 2.5 },
        });
      });

      expect(result.current.state.settings.floor_price).toBe(5.0);
      expect(result.current.state.settings.shipping_cost).toBe(2.5);
      // Other settings unchanged
      expect(result.current.state.settings.returns_accepted).toBe(true);
    });
  });

  describe("SELECT_IDS / DESELECT_IDS", () => {
    it("preserves existing selection when adding", () => {
      const { result } = renderAppHook();

      act(() => {
        result.current.dispatch({ type: "SELECT_IDS", ids: ["c1"] });
      });
      act(() => {
        result.current.dispatch({ type: "SELECT_IDS", ids: ["c2"] });
      });
      expect(result.current.state.selectedCardIds.size).toBe(2);
    });

    it("removes specific ids from selection", () => {
      const { result } = renderAppHook();

      act(() => {
        result.current.dispatch({ type: "SELECT_IDS", ids: ["c1", "c2", "c3"] });
      });
      act(() => {
        result.current.dispatch({ type: "DESELECT_IDS", ids: ["c2"] });
      });

      expect(result.current.state.selectedCardIds.has("c1")).toBe(true);
      expect(result.current.state.selectedCardIds.has("c2")).toBe(false);
      expect(result.current.state.selectedCardIds.has("c3")).toBe(true);
    });
  });

  describe("ADD_SESSION / UPDATE_SESSION / RENAME_SESSION / REMOVE_SESSION", () => {
    it("renames a session and updates activeSessionName if active", () => {
      const { result } = renderAppHook();
      const session = makeUploadSession({ id: "s1", name: "Old" });

      act(() => {
        result.current.dispatch({ type: "ADD_SESSION", session });
        result.current.dispatch({ type: "SET_SESSION_ID", sessionId: "s1" });
      });
      act(() => {
        result.current.dispatch({ type: "RENAME_SESSION", sessionId: "s1", name: "Renamed" });
      });

      expect(result.current.state.sessions[0].name).toBe("Renamed");
      expect(result.current.state.activeSessionName).toBe("Renamed");
    });

    it("renames a session without affecting activeSessionName if not active", () => {
      const { result } = renderAppHook();
      const session = makeUploadSession({ id: "s1", name: "Old" });

      act(() => {
        result.current.dispatch({ type: "ADD_SESSION", session });
        result.current.dispatch({ type: "SET_SESSION_ID", sessionId: "other-session" });
      });
      act(() => {
        result.current.dispatch({ type: "RENAME_SESSION", sessionId: "s1", name: "Renamed" });
      });

      expect(result.current.state.sessions[0].name).toBe("Renamed");
      expect(result.current.state.activeSessionName).toBeNull();
    });
  });

  describe("ASSIGN_STORAGE", () => {
    it("sets storage on both card and listing", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({ id: "c1" });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "ASSIGN_STORAGE",
          id: "c1",
          storage: { locationLabel: "Box-A", position: 5 },
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.storage).toEqual({ locationLabel: "Box-A", position: 5 });
      expect(updated?.listing?.storage).toEqual({ locationLabel: "Box-A", position: 5 });
    });
  });

  describe("SET_SCHEDULE_INCREMENTAL", () => {
    it("assigns incremental times to specified cards", () => {
      const { result } = renderAppHook();
      const cards = [makeCardEntry({ id: "c1" }), makeCardEntry({ id: "c2" }), makeCardEntry({ id: "c3" })];

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards });
      });
      act(() => {
        result.current.dispatch({
          type: "SET_SCHEDULE_INCREMENTAL",
          startTime: "2026-04-15T10:00:00.000Z",
          intervalMinutes: 30,
          cardIds: ["c1", "c3"],
        });
      });

      const c1 = result.current.state.cards.find((c) => c.id === "c1");
      const c2 = result.current.state.cards.find((c) => c.id === "c2");
      const c3 = result.current.state.cards.find((c) => c.id === "c3");
      expect(c1?.listing?.scheduled_upload_time).toBe("2026-04-15T10:00:00.000Z");
      expect(c2?.listing?.scheduled_upload_time).toBeUndefined();
      expect(c3?.listing?.scheduled_upload_time).toBe("2026-04-15T10:30:00.000Z");
    });
  });

  describe("BULK_CLEAR_SCHEDULE", () => {
    it("clears scheduled_upload_time on selected cards", () => {
      const { result } = renderAppHook();
      const cards = [
        makeCardEntry({
          id: "c1",
          listing: makeListingItem({ scheduled_upload_time: "2026-04-15T10:00:00.000Z" }),
        }),
        makeCardEntry({
          id: "c2",
          listing: makeListingItem({ scheduled_upload_time: "2026-04-15T11:00:00.000Z" }),
        }),
      ];

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
      });
      act(() => {
        result.current.dispatch({ type: "BULK_CLEAR_SCHEDULE" });
      });

      const c1 = result.current.state.cards.find((c) => c.id === "c1");
      const c2 = result.current.state.cards.find((c) => c.id === "c2");
      expect(c1?.listing?.scheduled_upload_time).toBeUndefined();
      expect(c2?.listing?.scheduled_upload_time).toBe("2026-04-15T11:00:00.000Z");
    });
  });

  describe("BULK_MARK_PUBLISHED", () => {
    it("marks selected cards as published", () => {
      const { result } = renderAppHook();
      const cards = [makeCardEntry({ id: "c1" }), makeCardEntry({ id: "c2" })];

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
      });
      act(() => {
        result.current.dispatch({ type: "BULK_MARK_PUBLISHED", published: true });
      });

      expect(result.current.state.cards.find((c) => c.id === "c1")?.listing?.ebay_published).toBe(true);
      expect(result.current.state.cards.find((c) => c.id === "c2")?.listing?.ebay_published).toBeUndefined();
    });

    it("unmarks published and clears listing_id", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        listing: makeListingItem({
          ebay_published: true,
          ebay_listing_id: "ebay-123",
        }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
        result.current.dispatch({ type: "TOGGLE_SELECT", id: "c1" });
      });
      act(() => {
        result.current.dispatch({ type: "BULK_MARK_PUBLISHED", published: false });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.ebay_published).toBe(false);
      expect(updated?.listing?.ebay_listing_id).toBeUndefined();
    });
  });

  describe("SET_IDENTIFICATION preserves previous listing state", () => {
    it("preserves manually set price on re-identification", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        status: "identified",
        listing: makeListingItem({ price: 99.0, price_manually_set: true }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "SET_IDENTIFICATION",
          id: "c1",
          result: makeIdentificationResponse(),
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.price).toBe(99.0);
      expect(updated?.listing?.price_manually_set).toBe(true);
    });

    it("preserves scheduled_upload_time on re-identification", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        status: "identified",
        listing: makeListingItem({ scheduled_upload_time: "2026-04-15T10:00:00.000Z" }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "SET_IDENTIFICATION",
          id: "c1",
          result: makeIdentificationResponse(),
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.scheduled_upload_time).toBe("2026-04-15T10:00:00.000Z");
    });

    it("preserves custom_title on re-identification", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        status: "identified",
        listing: makeListingItem({ custom_title: "My Custom Title" }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "SET_IDENTIFICATION",
          id: "c1",
          result: makeIdentificationResponse(),
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.custom_title).toBe("My Custom Title");
    });

    it("preserves ebay_published status on re-identification", () => {
      const { result } = renderAppHook();
      const card = makeCardEntry({
        id: "c1",
        status: "identified",
        listing: makeListingItem({ ebay_published: true, ebay_listing_id: "ebay-555" }),
      });

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards: [card] });
      });
      act(() => {
        result.current.dispatch({
          type: "SET_IDENTIFICATION",
          id: "c1",
          result: makeIdentificationResponse(),
        });
      });

      const updated = result.current.state.cards.find((c) => c.id === "c1");
      expect(updated?.listing?.ebay_published).toBe(true);
      expect(updated?.listing?.ebay_listing_id).toBe("ebay-555");
    });
  });

  describe("derived values", () => {
    it("selectedCards is intersection of identified and selected", () => {
      const { result } = renderAppHook();
      const cards = [
        makeCardEntry({ id: "c1", status: "identified" }),
        makeCardEntry({ id: "c2", status: "identified" }),
        makeCardEntry({ id: "c3", status: "uploading" }),
      ];

      act(() => {
        result.current.dispatch({ type: "ADD_CARDS", cards });
        result.current.dispatch({ type: "SELECT_IDS", ids: ["c1", "c3"] });
      });

      // c3 is not identified, so only c1 in selectedCards
      expect(result.current.selectedCards).toHaveLength(1);
      expect(result.current.selectedCards[0].id).toBe("c1");
    });
  });
});

describe("applyPriceToCard — Japanese ball-pattern variants", () => {
  // Cinccino ja-SV11B-078: TCGCSV tags Japanese subtypes with a " - Japanese"
  // suffix. These must resolve to the same variant keys as their English
  // counterparts so Poke Ball / Master Ball Holo show up in the Finish dropdown.
  const jaPrices = {
    Normal: { market: 0.09, low: 0.01, mid: 0.15, high: 1.5 },
    "- Japanese": { market: 0.09, low: 0.01 },
    "Poke Ball Holofoil - Japanese": { market: 0.25, low: 0.09 },
    "Master Ball Holofoil - Japanese": { market: 3.44, low: 5.0 },
  } as unknown as Record<string, Record<string, number>>;

  it("keeps the priced Normal over the market-less '- Japanese' stub", () => {
    const card = applyPriceToCard(makeCard({ rarity: "Uncommon" }), { prices: jaPrices });
    expect(card.tcgplayer_prices?.normal?.market).toBe(0.09);
    expect(card.tcgplayer_prices?.normal?.mid).toBe(0.15);
  });

  it("surfaces Poke Ball and Master Ball Holo in the Finish dropdown", () => {
    const card = applyPriceToCard(makeCard({ rarity: "Uncommon" }), { prices: jaPrices });
    const finishes = getAvailableFinishes(card);
    expect(finishes).toContain("Poke Ball Holo");
    expect(finishes).toContain("Master Ball Holo");
  });

  it("prices each variant from its own market value", () => {
    const card = applyPriceToCard(makeCard({ rarity: "Uncommon" }), { prices: jaPrices });
    expect(getVariantMarketPrice(card, "Master Ball Holo")).toBe(3.44);
    expect(getVariantMarketPrice(card, "Poke Ball Holo")).toBe(0.25);
    expect(getVariantMarketPrice(card, "Normal")).toBe(0.09);
  });
});

describe("applyPriceToCard — MTG finish subtypes", () => {
  // mtg-roe-9-en: the Scryfall seed stores MTG prices under "Non-Foil"/"Foil"
  // subtypes. "Non-Foil" must resolve to the shared "normal" price field, or
  // the enriched listing card loses Non-Foil from its Finish dropdown.
  const mtgPrices = {
    "Non-Foil": { market: 1.51, low: 1.51, mid: 1.51, high: 1.51, product_id: 34703 },
    Foil: { market: 5.14, low: 5.14, mid: 5.14, high: 5.14, product_id: 34703 },
  } as unknown as Record<string, Record<string, number>>;

  const mtgCard = () => makeCard({ game: "mtg", rarity: "uncommon", finishes: ["nonfoil", "foil"] });

  it("keeps Non-Foil in the Finish dropdown after enrichment", () => {
    const card = applyPriceToCard(mtgCard(), { prices: mtgPrices });
    expect(getAvailableFinishes(card)).toEqual(["Non-Foil", "Foil"]);
  });

  it("prices each MTG finish from its own market value", () => {
    const card = applyPriceToCard(mtgCard(), { prices: mtgPrices });
    expect(getVariantMarketPrice(card, "Non-Foil")).toBe(1.51);
    expect(getVariantMarketPrice(card, "Foil")).toBe(5.14);
  });
});
