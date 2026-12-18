import type { Action, AppState } from "./useAppState.types";

export function settingsReducer(state: AppState, action: Action): AppState | null {
  switch (action.type) {
    case "UPDATE_SETTINGS":
      return { ...state, settings: { ...state.settings, ...action.settings } };

    case "SET_UPLOAD_MODE":
      return { ...state, uploadMode: action.mode };

    case "SET_CHAOS_SORT_MODE":
      return {
        ...state,
        chaosSort: { ...state.chaosSort, enabled: action.enabled },
      };

    default:
      return null;
  }
}
