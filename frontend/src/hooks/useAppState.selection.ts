import type { Action, AppState } from "./useAppState.types";

export function selectionReducer(state: AppState, action: Action): AppState | null {
  switch (action.type) {
    case "TOGGLE_SELECT": {
      const next = new Set(state.selectedCardIds);
      if (next.has(action.id)) {
        next.delete(action.id);
      } else {
        next.add(action.id);
      }
      return { ...state, selectedCardIds: next };
    }

    case "SELECT_IDS": {
      const next = new Set(state.selectedCardIds);
      for (const id of action.ids) next.add(id);
      return { ...state, selectedCardIds: next };
    }

    case "DESELECT_IDS": {
      const next = new Set(state.selectedCardIds);
      for (const id of action.ids) next.delete(id);
      return { ...state, selectedCardIds: next };
    }

    case "SELECT_ALL":
      return {
        ...state,
        selectedCardIds: new Set(action.ids),
      };

    case "DESELECT_ALL":
      return { ...state, selectedCardIds: new Set() };

    default:
      return null;
  }
}
