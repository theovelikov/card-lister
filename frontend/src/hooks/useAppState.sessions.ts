import type { Action, AppState } from "./useAppState.types";
import { createListingFromResult } from "./useAppState.types";

export function sessionReducer(state: AppState, action: Action): AppState | null {
  switch (action.type) {
    case "ADD_SESSION":
      return { ...state, sessions: [...state.sessions, action.session] };

    case "UPDATE_SESSION":
      return {
        ...state,
        sessions: state.sessions.map((s) => (s.id === action.sessionId ? { ...s, ...action.updates } : s)),
      };

    case "RENAME_SESSION":
      return {
        ...state,
        sessions: state.sessions.map((s) => (s.id === action.sessionId ? { ...s, name: action.name } : s)),
        ...(state.activeSessionId === action.sessionId && {
          activeSessionName: action.name,
        }),
      };

    case "REMOVE_SESSION": {
      const sessionCardIds = new Set(state.sessions.find((s) => s.id === action.sessionId)?.cardIds ?? []);
      const nextSel = new Set(state.selectedCardIds);
      sessionCardIds.forEach((cid) => nextSel.delete(cid));
      return {
        ...state,
        sessions: state.sessions.filter((s) => s.id !== action.sessionId),
        cards: state.cards.filter((c) => !sessionCardIds.has(c.id)),
        selectedCardIds: nextSel,
      };
    }

    case "SELECT_SESSION": {
      const session = state.sessions.find((s) => s.id === action.sessionId);
      if (!session) return state;
      const next = new Set(state.selectedCardIds);
      const sessionIdentified = state.cards.filter(
        (c) => c.sessionId === action.sessionId && c.status === "identified"
      );
      sessionIdentified.forEach((c) => next.add(c.id));
      return { ...state, selectedCardIds: next };
    }

    case "DESELECT_SESSION": {
      const session = state.sessions.find((s) => s.id === action.sessionId);
      if (!session) return state;
      const next = new Set(state.selectedCardIds);
      session.cardIds.forEach((cid) => next.delete(cid));
      return { ...state, selectedCardIds: next };
    }

    case "LOAD_SESSION": {
      // Ensure every identified card has a listing (watcher-created sessions
      // store results but not listings, so we hydrate them here).
      // Clear existing_listing/related_listings so they're re-fetched from
      // current inventory state (avoids stale matches after DB changes).
      const loadedCards = action.cards.map((c) => {
        if (c.status === "identified" && c.result?.top_match && !c.listing) {
          return { ...c, listing: createListingFromResult(c.result, state.settings) };
        }
        if (c.listing?.existing_listing || c.listing?.related_listings) {
          return { ...c, listing: { ...c.listing, existing_listing: undefined, related_listings: undefined } };
        }
        return c;
      });
      // Derive the session's language + game from the identified cards (majority
      // vote) so a loaded session re-identifies/searches in the right partition.
      // An explicit action.language (from an older saved session) still wins.
      const langCounts: Record<string, number> = {};
      const gameCounts: Record<string, number> = {};
      for (const c of action.cards) {
        // Cards with an explicit per-card override abstain: they are the odd ones
        // out by definition, so letting them vote would flip the whole session's
        // language over a single stray card.
        const lang = c.listing?.language_manually_set ? undefined : c.result?.top_match?.card?.language;
        if (lang) langCounts[lang] = (langCounts[lang] ?? 0) + 1;
        const g = c.result?.top_match?.card?.game;
        if (g) gameCounts[g] = (gameCounts[g] ?? 0) + 1;
      }
      const topLang = Object.entries(langCounts).sort((a, b) => b[1] - a[1])[0]?.[0];
      const topGame = Object.entries(gameCounts).sort((a, b) => b[1] - a[1])[0]?.[0];
      const sessionLanguage: string = action.language ?? topLang ?? "en";
      const sessionGame: string = topGame ?? "pokemon";
      return {
        ...state,
        activeSessionId: action.sessionId,
        activeSessionName: action.sessionName,
        activeSessionLanguage: sessionLanguage,
        activeSessionGame: sessionGame,
        activeSessionStatus: action.status ?? "ready",
        cards: loadedCards,
        sessions: action.sessions,
        selectedCardIds: new Set(),
      };
    }

    // Poll refresh of an in-flight ingest. Unlike LOAD_SESSION this must not
    // reset the selection or throw away edits the user has already made to
    // cards the job identified a poll or two ago — so a card the client
    // already has as "identified" always wins over the server's copy.
    case "MERGE_SESSION_CARDS": {
      // The poll's session fetch is a multi-megabyte blob, so the user can
      // switch sessions while one is in flight. Merging it then would swap
      // another drop's cards into this session -- and the autosave that this
      // action schedules would write them to the open session's row, which is
      // how MTG2-7 ended up holding MTG2-8's cards.
      if (action.sessionId !== state.activeSessionId) return state;
      const local = new Map(state.cards.map((c) => [c.id, c]));
      let changed = state.cards.length !== action.cards.length;
      const merged = action.cards.map((incoming) => {
        const existing = local.get(incoming.id);
        if (existing?.status === "identified") return existing;
        if (existing && incoming.status === "pending") return existing;
        changed = true;
        if (incoming.status === "identified" && incoming.result?.top_match && !incoming.listing) {
          return { ...incoming, listing: createListingFromResult(incoming.result, state.settings) };
        }
        return incoming;
      });
      // The status always applies, even when no card moved: it is the flip to
      // "ready" that lifts the save suppression, and a final poll where nothing
      // changed would otherwise leave the session stuck as identifying.
      if (!changed) return { ...state, activeSessionStatus: action.status };
      return { ...state, cards: merged, activeSessionStatus: action.status };
    }

    case "SET_SESSION_ID":
      return { ...state, activeSessionId: action.sessionId };

    default:
      return null;
  }
}
