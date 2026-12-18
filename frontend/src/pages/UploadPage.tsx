import { notifyIngestStarted } from "@/hooks/useActiveIngests";
import { useAppInfo } from "@/hooks/useAppInfo";
import { useAppState } from "@/hooks/useAppState";
import { useGuardedNavigate } from "@/hooks/useNavigationGuard";
import { fetchSets, type CardSet } from "@/lib/api";
import { ApiError } from "@/lib/api/client";
import { mapWithConcurrency } from "@/lib/async";
import { defaultLanguageForGame, languageOptionsForGame } from "@/lib/constants";
import { STORAGE_KEYS } from "@/lib/localStorage";
import { autoSessionName } from "@/lib/sessionNaming";
import { clearActiveSessionId, createIngestSession, startIngest, uploadScanChunk } from "@/lib/sessionStorage";
import { formatLocation, parseLocationInput } from "@/types";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { FirstScanHint } from "./upload/FirstScanHint";
import SettingsStep from "./upload/SettingsStep";
import StepIndicator, { type UploadStep } from "./upload/StepIndicator";
import UploadStepComponent from "./upload/UploadStep";

// Scans go up in chunks rather than one request: a 500-file flatbed drop is
// gigabytes, and a single multipart body means nothing starts until all of it
// lands — and a dropped connection loses the lot. Capped by count *and* bytes
// because phone HEICs and 1200dpi PNGs differ by an order of magnitude.
const UPLOAD_CHUNK_FILES = 8;
const UPLOAD_CHUNK_BYTES = 40 * 1024 * 1024;
const UPLOAD_CONCURRENCY = 3;

interface ScanChunk {
  startIndex: number;
  files: File[];
}

/** Split a filename-sorted drop into upload chunks, tagged with their offset. */
function chunkScans(sorted: File[]): ScanChunk[] {
  const chunks: ScanChunk[] = [];
  let current: File[] = [];
  let bytes = 0;
  let startIndex = 0;

  for (const file of sorted) {
    if (current.length > 0 && (current.length >= UPLOAD_CHUNK_FILES || bytes + file.size > UPLOAD_CHUNK_BYTES)) {
      chunks.push({ startIndex, files: current });
      startIndex += current.length;
      current = [];
      bytes = 0;
    }
    current.push(file);
    bytes += file.size;
  }
  if (current.length > 0) chunks.push({ startIndex, files: current });
  return chunks;
}

export default function UploadPage() {
  const { state, dispatch, uploadMode, chaosSort, pendingDropFiles, clearPendingDropFiles } = useAppState();
  const navigate = useGuardedNavigate();
  const [allSets, setAllSets] = useState<CardSet[]>([]);
  const [selectedSetIds, setSelectedSetIds] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem(STORAGE_KEYS.setFilter);
      if (raw) return JSON.parse(raw);
    } catch {
      /* ignore */
    }
    return [];
  });
  const [step, setStep] = useState<UploadStep>("settings");
  const [sessionTitle, setSessionTitle] = useState("");
  const [locationInput, setLocationInput] = useState(() => {
    try {
      return localStorage.getItem(STORAGE_KEYS.locationInput) ?? "";
    } catch {
      return "";
    }
  });
  const [game, setGame] = useState<string>(() => {
    try {
      const raw = localStorage.getItem(STORAGE_KEYS.game);
      if (raw === "pokemon" || raw === "mtg") return raw;
    } catch {
      /* ignore */
    }
    return "pokemon";
  });
  const [language, setLanguage] = useState<string>(() => {
    try {
      const raw = localStorage.getItem(STORAGE_KEYS.language);
      if (raw) return raw;
    } catch {
      /* ignore */
    }
    return "en";
  });
  const [verifySet, setVerifySet] = useState(() => {
    try {
      const raw = localStorage.getItem(STORAGE_KEYS.verifySet);
      if (raw !== null) return JSON.parse(raw) as boolean;
    } catch {
      /* ignore */
    }
    return true;
  });
  useEffect(() => {
    localStorage.setItem(STORAGE_KEYS.language, language);
  }, [language]);

  useEffect(() => {
    localStorage.setItem(STORAGE_KEYS.game, game);
  }, [game]);

  useEffect(() => {
    localStorage.setItem(STORAGE_KEYS.verifySet, JSON.stringify(verifySet));
  }, [verifySet]);

  useEffect(() => {
    localStorage.setItem(STORAGE_KEYS.locationInput, locationInput);
  }, [locationInput]);

  useEffect(() => {
    localStorage.setItem(STORAGE_KEYS.setFilter, JSON.stringify(selectedSetIds));
  }, [selectedSetIds]);

  const { info: appInfo, refresh: refreshAppInfo } = useAppInfo();
  const cardDbInstalled = appInfo.card_db.installed;
  const setFilterMountedRef = useRef(false);
  useEffect(() => {
    if (!cardDbInstalled) return;
    fetchSets(language, game)
      .then(setAllSets)
      .catch(() => {});
  }, [language, game, cardDbInstalled]);

  useEffect(() => {
    // Clear the set filter whenever the (game, language) partition changes —
    // set ids from one partition don't exist in another.
    if (setFilterMountedRef.current) {
      setSelectedSetIds([]);
    }
    setFilterMountedRef.current = true;
  }, [language, game]);

  // Switching game resets language to one valid for that game (Pokemon has no
  // German; MTG has no 'ch'). The set-filter clear is handled by the effect above.
  const handleGameChange = useCallback((newGame: string) => {
    setGame(newGame);
    setLanguage((prev) =>
      languageOptionsForGame(newGame).some((o) => o.value === prev) ? prev : defaultLanguageForGame(newGame)
    );
  }, []);

  const parsedLocation = parseLocationInput(locationInput);

  const [uploadProgress, setUploadProgress] = useState<{ sent: number; total: number } | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  useEffect(() => {
    if (cardDbInstalled) setUploadError(null);
  }, [cardDbInstalled]);

  const handleFiles = useCallback(
    async (files: File[]) => {
      if (files.length === 0) return;

      // Sort the whole drop once. Every downstream decision the server makes —
      // front/back pairing, chaos-sort slot numbers — keys off a scan's position
      // in this order, sent along with each chunk, so chunks can upload
      // concurrently and land out of order without disturbing any of it.
      const sorted = [...files].sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
      const locParsed = parseLocationInput(locationInput);
      const cardCount = uploadMode === "front-back" ? Math.ceil(sorted.length / 2) : sorted.length;

      setUploadError(null);
      setUploadProgress({ sent: 0, total: sorted.length });
      try {
        const sessionId = await createIngestSession({
          name: sessionTitle.trim() || autoSessionName(locParsed, chaosSort.enabled, cardCount),
          mode: uploadMode,
          game,
          language,
          verifySet,
          setIds: selectedSetIds,
          chaosSort:
            chaosSort.enabled && locParsed
              ? { locationLabel: locParsed.label, startNumber: locParsed.startNumber }
              : undefined,
          settings: state.settings,
        });

        const chunks = chunkScans(sorted);
        await mapWithConcurrency(chunks, UPLOAD_CONCURRENCY, async (chunk) => {
          await uploadScanChunk(sessionId, chunk.startIndex, chunk.files);
          setUploadProgress((prev) => (prev ? { ...prev, sent: prev.sent + chunk.files.length } : prev));
        });

        await startIngest(sessionId);
        notifyIngestStarted();

        // Advance the location at hand-off rather than when identification
        // finishes: the operator is loading the next box now, not waiting on
        // the server.
        if (chaosSort.enabled && locParsed) {
          setLocationInput(formatLocation(locParsed.label, locParsed.startNumber + cardCount));
        }
        setSessionTitle("");
        clearActiveSessionId();
        dispatch({ type: "CLEAR_CARDS" });
        setStep("settings");
        navigate(`/review/${encodeURIComponent(sessionId)}`);
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) void refreshAppInfo();
        setUploadError(e instanceof Error ? e.message : "Upload failed");
      } finally {
        setUploadProgress(null);
      }
    },
    [
      refreshAppInfo,
      dispatch,
      navigate,
      uploadMode,
      chaosSort,
      locationInput,
      sessionTitle,
      selectedSetIds,
      language,
      verifySet,
      game,
      state.settings,
    ]
  );

  // Consume files dropped on the global overlay. Clearing first keeps this
  // re-entrant-safe (the upload await won't re-trigger the effect).
  useEffect(() => {
    if (pendingDropFiles && pendingDropFiles.length > 0) {
      clearPendingDropFiles();
      handleFiles(pendingDropFiles);
    }
  }, [pendingDropFiles, clearPendingDropFiles, handleFiles]);

  // The drop hands off to the server and navigates to the session's review
  // page, so this page only ever shows configure-then-upload.
  const effectiveStep: UploadStep = step;
  const isUploading = uploadProgress !== null;

  return (
    <div className="px-3 py-4 md:px-6 md:py-8">
      <FirstScanHint />
      <StepIndicator
        effectiveStep={effectiveStep}
        isProcessing={isUploading}
        hasCards={false}
        onNavigateToStep={setStep}
      />

      {/* Step 1: Configure */}
      {effectiveStep === "settings" && (
        <SettingsStep
          sessionTitle={sessionTitle}
          onSessionTitleChange={setSessionTitle}
          sessionNamePlaceholder={autoSessionName(parsedLocation, chaosSort.enabled)}
          uploadMode={uploadMode}
          dispatch={dispatch}
          game={game}
          onGameChange={handleGameChange}
          language={language}
          onLanguageChange={setLanguage}
          verifySet={verifySet}
          onVerifySetChange={setVerifySet}
          allSets={allSets}
          selectedSetIds={selectedSetIds}
          onSelectedSetIdsChange={setSelectedSetIds}
          settings={state.settings}
          chaosSort={chaosSort}
          locationInput={locationInput}
          onLocationInputChange={setLocationInput}
          parsedLocation={parsedLocation}
        />
      )}

      {/* Step 2: Upload */}
      {effectiveStep === "upload" && (
        <UploadStepComponent
          sessionTitle={sessionTitle}
          sessionNamePlaceholder={autoSessionName(parsedLocation, chaosSort.enabled)}
          game={game}
          language={language}
          uploadMode={uploadMode}
          settings={state.settings}
          selectedSetIds={selectedSetIds}
          allSets={allSets}
          chaosSort={chaosSort}
          locationInput={locationInput}
          isProcessing={isUploading}
          uploadProgress={uploadProgress}
          uploadError={uploadError}
          cardDbMissing={!cardDbInstalled}
          onFiles={handleFiles}
        />
      )}

      {/* Bottom Toolbar (steps 1 & 2) */}
      {(effectiveStep === "settings" || effectiveStep === "upload") && (
        <div className="mt-6 flex items-center justify-between">
          <div>
            {effectiveStep === "upload" && (
              <button onClick={() => setStep("settings")} className="btn-ghost text-sm">
                <ChevronLeft size={16} />
                Back
              </button>
            )}
          </div>
          <div>
            {effectiveStep === "settings" && (
              <button onClick={() => setStep("upload")} className="btn-primary text-sm">
                Continue
                <ChevronRight size={14} />
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
