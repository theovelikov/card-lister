import { getPersistedSettings, savePersistedSettings } from "@/lib/api";
import { STORAGE_KEYS } from "@/lib/localStorage";
import {
  clearActiveSessionId,
  deserializeCards,
  getActiveSessionId,
  getSession,
  saveSession as saveSessionToIDB,
  serializeCards,
  setActiveSessionId,
} from "@/lib/sessionStorage";
import type {
  CardEntry,
  ChaosSortSettings,
  EbayExportSettings,
  EbayListingItem,
  Session,
  UploadMode,
  UploadSession,
} from "@/types";
import { DEFAULT_CHAOS_SORT_SETTINGS, DEFAULT_SETTINGS, formatLocation } from "@/types";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  type ReactNode,
} from "react";

// Re-export public types and helpers from the shared types module
export { createListingFromResult } from "./useAppState.types";
export type { Action } from "./useAppState.types";

import type { Action, AppState } from "./useAppState.types";

// Sub-reducers
import { bulkReducer } from "./useAppState.bulk";
import { cardReducer } from "./useAppState.cards";
import { selectionReducer } from "./useAppState.selection";
import { sessionReducer } from "./useAppState.sessions";
import { settingsReducer } from "./useAppState.settings";

function loadPersistedSettings(): EbayExportSettings {
  try {
    const raw = localStorage.getItem(STORAGE_KEYS.settings);
    if (raw) {
      const parsed = { ...DEFAULT_SETTINGS, ...JSON.parse(raw) };
      if (parsed.title_template?.includes("{number}")) {
        parsed.title_template = parsed.title_template.replace(/\{number\}/g, "{card_number}");
      }
      return parsed;
    }
  } catch {
    /* ignore corrupt data */
  }
  return DEFAULT_SETTINGS;
}

function loadChaosSortSettings(): ChaosSortSettings {
  try {
    const raw = localStorage.getItem(STORAGE_KEYS.chaosSort);
    if (raw) return { ...DEFAULT_CHAOS_SORT_SETTINGS, ...JSON.parse(raw) };
  } catch {
    /* ignore corrupt data */
  }
  return DEFAULT_CHAOS_SORT_SETTINGS;
}

function loadUploadMode(): UploadMode {
  try {
    const raw = localStorage.getItem(STORAGE_KEYS.uploadMode);
    if (raw === "front-only" || raw === "front-back") return raw;
  } catch {
    /* ignore */
  }
  return "front-back";
}

const initialState: AppState = {
  cards: [],
  sessions: [],
  uploadMode: loadUploadMode(),
  settings: loadPersistedSettings(),
  selectedCardIds: new Set(),
  activeSessionId: null,
  activeSessionName: null,
  activeSessionLanguage: "en",
  activeSessionGame: "pokemon",
  activeSessionStatus: "ready",
  chaosSort: loadChaosSortSettings(),
};

/**
 * Composed reducer — delegates to sub-reducers in order.
 * Each sub-reducer returns the new state if it handled the action, or null
 * if the action is not its responsibility. The first non-null result wins.
 */
function reducer(state: AppState, action: Action): AppState {
  return (
    cardReducer(state, action) ??
    selectionReducer(state, action) ??
    bulkReducer(state, action) ??
    sessionReducer(state, action) ??
    settingsReducer(state, action) ??
    state
  );
}

const ACTIONS_THAT_TRIGGER_SAVE = new Set<Action["type"]>([
  "UPDATE_CARD",
  "UPDATE_LISTING",
  "REMOVE_CARD",
  "BULK_UPDATE_CONDITION",
  "BULK_UPDATE_FINISH",
  "BULK_UPDATE_LANGUAGE",
  "BULK_UPDATE_PRICE",
  "RENAME_SESSION",
  "REMOVE_SESSION",
  "SET_IDENTIFICATION",
  "UPDATE_SETTINGS",
  "ASSIGN_STORAGE",
  "ENRICH_PRICES",
  // Every poll of an in-flight ingest schedules a save that the identifying
  // guard in scheduleSave then swallows. The one that gets through is the
  // merge that flips the session to "ready" — which is what persists any edits
  // the user made to already-identified cards while the job was still running.
  "MERGE_SESSION_CARDS",
  "BULK_UPDATE_SCHEDULE",
  "SET_SCHEDULE_INCREMENTAL",
  "MARK_PUBLISHED",
  "BULK_DELETE",
  "BULK_CLEAR_SCHEDULE",
  "BULK_RESET_PRICE",
  "BULK_ADJUST_PRICE",
  "BULK_MARK_PUBLISHED",
  "BULK_SET_CATALOG_IMAGES",
  "BULK_ACCEPT_ESTIMATES",
  "APPLY_EXISTING_LISTINGS",
]);

// Split context: dispatch + stable callbacks (never changes identity)
interface AppDispatchValue {
  dispatch: React.Dispatch<Action>;
  saveCurrentAsSession: (name?: string, language?: string) => Promise<string>;
  loadSessionById: (id: string) => Promise<void>;
  setPendingDropFiles: (files: File[]) => void;
  clearPendingDropFiles: () => void;
}

// Split context: derived/computed values (changes less often than raw state)
interface AppDerivedValue {
  identifiedCards: CardEntry[];
  selectedCards: CardEntry[];
  listingsForExport: EbayListingItem[];
  sessions: UploadSession[];
  uploadMode: UploadMode;
  isRestoringSession: boolean;
  isLoadingSession: boolean;
  chaosSort: ChaosSortSettings;
  pendingDropFiles: File[] | null;
}

const AppStateContext = createContext<AppState | null>(null);
const AppDispatchContext = createContext<AppDispatchValue | null>(null);
const AppDerivedContext = createContext<AppDerivedValue | null>(null);

export function AppProvider({ children }: { children: ReactNode }) {
  const [state, rawDispatch] = useReducer(reducer, initialState);
  const [isRestoringSession, setIsRestoringSession] = useState(() => !!getActiveSessionId());
  const [isLoadingSession, setIsLoadingSession] = useState(false);
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const stateRef = useRef(state);
  stateRef.current = state;

  // Load settings from backend on mount (backend is source of truth)
  const settingsLoadedFromBackend = useRef(false);
  useEffect(() => {
    getPersistedSettings()
      .then(({ settings: saved }) => {
        if (saved) {
          settingsLoadedFromBackend.current = true;
          rawDispatch({
            type: "UPDATE_SETTINGS",
            settings: { ...DEFAULT_SETTINGS, ...saved },
          });
        }
      })
      .catch(() => {
        // Backend unavailable — localStorage fallback already loaded
      });
  }, []);

  // Persist settings to localStorage + backend when they change
  const settingsSaveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    localStorage.setItem(STORAGE_KEYS.settings, JSON.stringify(state.settings));
    // Debounce backend save to avoid hammering on rapid changes
    if (settingsSaveTimer.current) clearTimeout(settingsSaveTimer.current);
    settingsSaveTimer.current = setTimeout(() => {
      savePersistedSettings(state.settings).catch(() => {
        // Silently ignore — localStorage is the fallback
      });
    }, 500);
  }, [state.settings]);

  // Persist chaos sort settings when they change
  useEffect(() => {
    localStorage.setItem(STORAGE_KEYS.chaosSort, JSON.stringify(state.chaosSort));
  }, [state.chaosSort]);

  // Persist upload mode when it changes
  useEffect(() => {
    localStorage.setItem(STORAGE_KEYS.uploadMode, state.uploadMode);
  }, [state.uploadMode]);

  const scheduleSave = useCallback(() => {
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(async () => {
      const s = stateRef.current;
      if (!s.activeSessionId) return;
      // The server owns a session while its ingest job runs: a full upsert from
      // here would race the job and, worse, write back whatever subset of cards
      // this client happens to hold. Edits made during identification are saved
      // by the next save after the job finishes.
      if (s.activeSessionStatus === "identifying") return;
      // Last line of defence against writing one drop's cards into another's
      // row: every card belongs to one of the session's own upload sessions
      // (several, for a combined session). A violation means state is torn
      // mid-session-switch, and this literal would persist the tear.
      const ownSessionIds = new Set(s.sessions.map((us) => us.id));
      if (s.cards.some((c) => !ownSessionIds.has(c.sessionId))) {
        console.warn("Session auto-save skipped: cards do not belong to the open session");
        return;
      }
      try {
        const persisted = await serializeCards(s.cards);
        const identifiedCount = persisted.filter((c) => c.status === "identified").length;
        let lastPublishedScheduledTime: string | undefined;
        for (const c of persisted) {
          if (c.listing?.ebay_published && c.listing.scheduled_upload_time) {
            const t = c.listing.scheduled_upload_time;
            if (!lastPublishedScheduledTime || t > lastPublishedScheduledTime) lastPublishedScheduledTime = t;
          }
        }

        const existing = await getSession(s.activeSessionId);

        const session: Session = {
          id: s.activeSessionId,
          name: s.activeSessionName ?? existing?.name ?? "",
          createdAt: existing?.createdAt ?? "",
          updatedAt: new Date().toISOString(),
          cardCount: persisted.length,
          identifiedCount,
          cards: persisted,
          sessions: s.sessions,
          settings: s.settings,
          lastPublishedScheduledTime,
          // Server-owned and never edited here, but this literal is the whole
          // session as far as the upsert is concerned — omitting them is what
          // erased the ingest job's link to the uploaded scans.
          ingest: existing?.ingest,
          // The stored value verbatim: state.activeSessionLanguage is a derived
          // majority vote over the cards, not what the drop was created with.
          language: existing?.language,
          // listedPlatforms intentionally omitted — owned by the atomic
          // /platforms endpoint and preserved server-side on upsert.
        };
        await saveSessionToIDB(session);
      } catch (e) {
        console.warn("Session auto-save failed:", e);
      }
    }, 500);
  }, []);

  const dispatch = useCallback(
    (action: Action) => {
      rawDispatch(action);
      if (ACTIONS_THAT_TRIGGER_SAVE.has(action.type)) {
        scheduleSave();
      }
    },
    [scheduleSave]
  );

  // Restore active session on first load
  useEffect(() => {
    const id = getActiveSessionId();
    if (!id) {
      setIsRestoringSession(false);
      return;
    }
    getSession(id)
      .then(async (session) => {
        if (!session) {
          clearActiveSessionId();
          return;
        }
        const cards = await deserializeCards(session.cards);
        rawDispatch({
          type: "LOAD_SESSION",
          sessionId: session.id,
          sessionName: session.name,
          cards,
          sessions: session.sessions,
          language: session.language,
          status: session.status,
        });
        setActiveSessionId(session.id);
      })
      .finally(() => {
        setIsRestoringSession(false);
      });
  }, []);

  const saveCurrentAsSession = useCallback(async (name?: string, language?: string): Promise<string> => {
    const s = stateRef.current;
    const persisted = await serializeCards(s.cards);
    const identifiedCount = persisted.filter((c) => c.status === "identified").length;
    const now = new Date();
    const sessionId = `session-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    const session: Session = {
      id: sessionId,
      name:
        name ??
        `${now.toLocaleString([], { month: "short" })} ${now.getDate()} ${now.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`,
      createdAt: now.toISOString(),
      updatedAt: now.toISOString(),
      cardCount: persisted.length,
      identifiedCount,
      cards: persisted,
      sessions: s.sessions,
      settings: s.settings,
      language,
    };
    await saveSessionToIDB(session);
    setActiveSessionId(sessionId);
    rawDispatch({ type: "SET_SESSION_ID", sessionId });
    return sessionId;
  }, []);

  const loadSessionById = useCallback(async (id: string) => {
    setIsLoadingSession(true);
    try {
      const session = await getSession(id);
      if (!session) return;
      setActiveSessionId(session.id);
      const cards = await deserializeCards(session.cards);
      rawDispatch({
        type: "LOAD_SESSION",
        sessionId: session.id,
        sessionName: session.name,
        cards,
        sessions: session.sessions,
        language: session.language,
        status: session.status,
      });
    } finally {
      setIsLoadingSession(false);
    }
  }, []);

  const identifiedCards = useMemo(() => state.cards.filter((c) => c.status === "identified"), [state.cards]);
  const selectedCards = useMemo(
    () => identifiedCards.filter((c) => state.selectedCardIds.has(c.id)),
    [identifiedCards, state.selectedCardIds]
  );
  const listingsForExport = useMemo<EbayListingItem[]>(() => {
    const cards = selectedCards.length > 0 ? selectedCards : identifiedCards;
    const result: EbayListingItem[] = [];
    for (const c of cards) {
      if (!c.listing) continue;
      let customLabel: string;
      if (c.storage) {
        customLabel = formatLocation(c.storage.locationLabel, c.storage.position);
      } else {
        const session = state.sessions.find((s) => s.id === c.sessionId);
        const pos = session ? session.cardIds.indexOf(c.id) + 1 : 0;
        customLabel = `${session?.name ?? state.activeSessionName ?? c.sessionId}-${pos}`;
      }
      result.push({ ...c.listing, custom_label: customLabel, storage: c.storage, entryIds: [c.id] });
    }
    return result;
  }, [selectedCards, identifiedCards, state.sessions, state.activeSessionName]);

  const { sessions, uploadMode, chaosSort } = state;
  const [pendingDropFiles, setPendingDropFilesRaw] = useState<File[] | null>(null);
  const clearPendingDropFiles = useCallback(() => setPendingDropFilesRaw(null), []);
  const setPendingDropFiles = useCallback((files: File[]) => setPendingDropFilesRaw(files), []);

  // Stable dispatch context — callbacks never change identity
  const dispatchValue = useMemo<AppDispatchValue>(
    () => ({
      dispatch,
      saveCurrentAsSession,
      loadSessionById,
      setPendingDropFiles,
      clearPendingDropFiles,
    }),
    [dispatch, saveCurrentAsSession, loadSessionById, setPendingDropFiles, clearPendingDropFiles]
  );

  // Derived context — only changes when computed values change
  const derivedValue = useMemo<AppDerivedValue>(
    () => ({
      identifiedCards,
      selectedCards,
      listingsForExport,
      sessions,
      uploadMode,
      isRestoringSession,
      isLoadingSession,
      chaosSort,
      pendingDropFiles,
    }),
    [
      identifiedCards,
      selectedCards,
      listingsForExport,
      sessions,
      uploadMode,
      isRestoringSession,
      isLoadingSession,
      chaosSort,
      pendingDropFiles,
    ]
  );

  return (
    <AppStateContext.Provider value={state}>
      <AppDispatchContext.Provider value={dispatchValue}>
        <AppDerivedContext.Provider value={derivedValue}>{children}</AppDerivedContext.Provider>
      </AppDispatchContext.Provider>
    </AppStateContext.Provider>
  );
}

/**
 * Full context — backward compatible. Re-renders on ANY state change.
 * Prefer useAppDispatch() or useAppDerived() for targeted consumption.
 */
export function useAppState() {
  const state = useContext(AppStateContext);
  const dispatchCtx = useContext(AppDispatchContext);
  const derivedCtx = useContext(AppDerivedContext);
  if (!state || !dispatchCtx || !derivedCtx) {
    throw new Error("useAppState must be used within AppProvider");
  }
  return { state, ...dispatchCtx, ...derivedCtx };
}

/** Stable callbacks only — never re-renders due to state changes. */
export function useAppDispatch() {
  const ctx = useContext(AppDispatchContext);
  if (!ctx) throw new Error("useAppDispatch must be used within AppProvider");
  return ctx;
}

/** Derived/computed values — re-renders only when derivations change. */
export function useAppDerived() {
  const ctx = useContext(AppDerivedContext);
  if (!ctx) throw new Error("useAppDerived must be used within AppProvider");
  return ctx;
}
