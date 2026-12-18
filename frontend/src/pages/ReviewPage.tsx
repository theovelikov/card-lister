import SchedulePanel from "@/components/SchedulePanel";
import { type SelectOption } from "@/components/ui/Select";
import { Filter, Layers, Loader2 } from "lucide-react";
import { useParams } from "react-router-dom";

import { CardkingdomPreflightModal } from "@/components/review/CardkingdomPreflightModal";
import { ErrorCardsSection } from "@/components/review/ErrorCardsSection";
import { ExportBar } from "@/components/review/ExportBar";
import IngestProgressPanel from "@/components/review/IngestProgressPanel";
import { MatchSidebar } from "@/components/review/MatchSidebar";
import { MobileReviewHeader } from "@/components/review/MobileReviewHeader";
import { PublishConfirmDialog } from "@/components/review/PublishConfirmDialog";
import { PublishProgressToast } from "@/components/review/PublishProgressToast";
import { ReviewPageHeader } from "@/components/review/ReviewPageHeader";
import { ReviewTableToolbar } from "@/components/review/ReviewTableToolbar";
import { VirtualizedTable } from "@/components/review/VirtualizedTable";
import { WatcherFailureBanner } from "@/components/review/WatcherFailureBanner";
import { useAppState } from "@/hooks/useAppState";
import { applyIdentificationResult } from "@/hooks/useAppState.cards";
import { useCardkingdomQueue } from "@/hooks/useCardkingdomQueue";
import { useEbayPrices } from "@/hooks/useEbayPrices";
import { useExportPublish } from "@/hooks/useExportPublish";
import { useIsMobile } from "@/hooks/useIsMobile";
import { useListSort } from "@/hooks/useListSort";
import { useMatchSidebar } from "@/hooks/useMatchSidebar";
import { useGuardedNavigate, useNavigationBlocker } from "@/hooks/useNavigationGuard";
import { useRetrainJobs } from "@/hooks/useRetrainJobs";
import { useSessionIngestStatus } from "@/hooks/useSessionIngestStatus";
import { useSessionNeighbors } from "@/hooks/useSessionNeighbors";
import { checkExistingListings, enrichPrices, identifyCard } from "@/lib/api";
import { withoutQueued } from "@/lib/cardkingdomExport";
import { rotateImage } from "@/lib/imageUtils";
import { effectiveLanguage, lookupLanguage } from "@/lib/listingUtils";
import {
  getCardFullPreview,
  getGlobalLastPublishedScheduledTime,
  isServerHostedScan,
  rotateStoredPreview,
  serializeCards,
  skipPendingCards,
  startIngest,
  storeCardFullPreview,
  swapCardSides,
  swapStoredCardImages,
  updateListedPlatforms,
  updateStoredSessionCard,
} from "@/lib/sessionStorage";
import type { Card, CardEntry, EbayExportSettings } from "@/types";
import { CONDITIONS, displayName, isCardBack } from "@/types";
import { useCallback, useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import {
  type SortKey,
  buildDisplayRows,
  flipCardSides,
  getConditionAdjustedPrice,
  getDisplayRowSortValue,
  matchesTableSearch,
} from "./reviewUtils";

export default function ReviewPage() {
  const {
    state,
    dispatch,
    identifiedCards,
    selectedCards,
    listingsForExport,
    sessions,
    loadSessionById,
    isLoadingSession,
    chaosSort,
  } = useAppState();
  const chaosSortEnabled = chaosSort.enabled;
  const navigate = useGuardedNavigate();
  const { sessionId } = useParams<{ sessionId: string }>();
  const [filterReview, setFilterReview] = useState(false);
  const [filterCardBack, setFilterCardBack] = useState(false);
  const [filterPublished, setFilterPublished] = useState<"all" | "published" | "unpublished">("all");
  const [filterSet, setFilterSet] = useState<string | null>(null);
  const [filterFinish, setFilterFinish] = useState<string | null>(null);
  const [tableSearch, setTableSearch] = useState("");
  const deferredTableSearch = useDeferredValue(tableSearch);

  useEffect(() => {
    if (sessionId && sessionId !== state.activeSessionId) {
      loadSessionById(sessionId);
    }
  }, [sessionId, state.activeSessionId, loadSessionById]);

  useEffect(() => {
    setFilterSet(null);
    setFilterFinish(null);
  }, [state.activeSessionId]);

  // Server-side ingest: poll while this session is still being identified and
  // merge cards in as they land, so the table fills up under the user.
  const isIngesting = state.activeSessionStatus === "identifying";
  const pendingCards = useMemo(() => state.cards.filter((c) => c.status === "pending"), [state.cards]);
  // A drop whose job stopped early keeps its pending cards forever. They render
  // nowhere else (the table is identified-only), so without this the session
  // just looks smaller than it is — which is how 126 scans went unnoticed.
  const isStalled = !isIngesting && pendingCards.length > 0;
  const { progress: ingestProgress } = useSessionIngestStatus(
    sessionId,
    (isIngesting || isStalled) && sessionId === state.activeSessionId
  );
  const [isResumingIngest, setIsResumingIngest] = useState(false);
  // The request returns as soon as the job is *queued* — drops identify one at
  // a time server-side, so it may sit behind another box for minutes. Releasing
  // the button when the POST resolves let a second resume queue on top of the
  // first, so the latch is held until the status poll reports the job running.
  useEffect(() => {
    if (isIngesting) setIsResumingIngest(false);
  }, [isIngesting]);
  useEffect(() => {
    setIsResumingIngest(false);
  }, [sessionId]);
  const resumeIngest = useCallback(async () => {
    if (!sessionId || isResumingIngest) return;
    setIsResumingIngest(true);
    try {
      // The status poll is already running (isStalled keeps it enabled), so it
      // carries the flip back to "identifying" and the panel goes live again.
      await startIngest(sessionId);
    } catch (e) {
      console.warn("Resume identification failed:", e);
      // Only a failed request releases the latch — a successful one hands off
      // to the effect above.
      setIsResumingIngest(false);
    }
  }, [sessionId, isResumingIngest]);
  const skipPending = useCallback(
    async (cardIds: string[]) => {
      if (!sessionId) return;
      await skipPendingCards(sessionId, cardIds);
      const removed = cardIds.length > 0 ? cardIds : pendingCards.map((c) => c.id);
      for (const id of removed) dispatch({ type: "REMOVE_CARD", id });
    },
    [sessionId, pendingCards, dispatch]
  );
  // "No cards to review" would be wrong (and its "Go to Upload" button
  // misleading) while the server is still working through the drop.

  // Top matches only. Alternatives never show a price (see AlternativeCard), and
  // pulling them in dragged ~9x more sets into the refresh — a 180-card session
  // spans 16 sets by top match but 151 with alternatives, which is what made the
  // first load after a day away take tens of seconds. An alternative that gets
  // promoted is enriched on the spot by swapMatch/selectSearchResult below.
  useEffect(() => {
    if (identifiedCards.length === 0) return;
    const cardIds = [...new Set(identifiedCards.flatMap((c) => (c.result ? [c.result.top_match.card.id] : [])))];
    if (cardIds.length === 0) return;
    (async () => {
      try {
        const prices = await enrichPrices(cardIds);
        dispatch({ type: "ENRICH_PRICES", prices });
      } catch (e) {
        console.warn("Initial price enrichment failed:", e);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.activeSessionId]);

  useEffect(() => {
    if (identifiedCards.length === 0) return;
    const cards = identifiedCards
      .filter(
        (c): c is typeof c & { listing: NonNullable<typeof c.listing> } => !!c.listing && !c.listing.existing_listing
      )
      .map((c) => ({
        card_name: displayName(c.listing.card),
        set_name: c.listing.card.set_name,
        card_number: c.listing.card.number,
        condition: c.listing.condition,
        finish: c.listing.finish,
        language: effectiveLanguage(state.activeSessionLanguage, c.listing.card.language, c.listing.language),
      }));
    if (cards.length === 0) return;
    (async () => {
      try {
        const matches = await checkExistingListings(cards);
        if (Object.keys(matches).length > 0) {
          dispatch({ type: "APPLY_EXISTING_LISTINGS", matches });
        }
      } catch {
        // Silently fail — existing listing check is non-critical
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.activeSessionId]);

  const { sortKey, sortDir, handleSort } = useListSort<SortKey>();
  const [isRefreshingTcgPrices, setIsRefreshingTcgPrices] = useState(false);
  const [rescanStatuses, setRescanStatuses] = useState<Map<string, "queued" | "active">>(new Map());
  const rescanQueueRef = useRef<
    Array<{
      card: CardEntry;
      sessionId: string;
      language: string;
      game: string;
      settings: EbayExportSettings;
    }>
  >([]);
  const rescanCardIdsRef = useRef(new Set<string>());
  const activeRescanWorkersRef = useRef(0);
  const activeSessionIdRef = useRef(state.activeSessionId);
  const cardsRef = useRef(state.cards);
  activeSessionIdRef.current = state.activeSessionId;
  cardsRef.current = state.cards;
  const [openPopoverCardId, setOpenPopoverCardId] = useState<string | null>(null);
  const [showSchedulePanel, setShowSchedulePanel] = useState(false);
  const [globalLastPublishedTime, setGlobalLastPublishedTime] = useState<string>();
  /**
   * Publish the matched card's catalog art plus a stock card back instead of
   * this session's own scans. Deliberately not persisted — it's a per-visit
   * override, so a fresh page starts back on the scans.
   */
  const [useCatalogImages, setUseCatalogImages] = useState(false);

  useEffect(() => {
    getGlobalLastPublishedScheduledTime().then(setGlobalLastPublishedTime);
  }, [state.cards]);

  const sortDisplayRows = useCallback(
    (rows: ReturnType<typeof buildDisplayRows>) => {
      if (!sortKey) return rows;
      return [...rows].sort((a, b) => {
        const va = getDisplayRowSortValue(a, sortKey);
        const vb = getDisplayRowSortValue(b, sortKey);
        const cmp = typeof va === "number" && typeof vb === "number" ? va - vb : String(va).localeCompare(String(vb));
        return sortDir === "desc" ? -cmp : cmp;
      });
    },
    [sortKey, sortDir]
  );

  const sessionsWithCards = useMemo(() => {
    return sessions
      .map((session) => {
        const cards = identifiedCards.filter((c) => c.sessionId === session.id);
        let filteredCards = filterReview
          ? cards.filter((c) => c.result?.top_match?.set_verification?.verified === false)
          : cards;
        if (filterCardBack) {
          filteredCards = filteredCards.filter((c) => isCardBack(c.result));
        }
        if (filterPublished === "published") {
          filteredCards = filteredCards.filter((c) => c.listing?.ebay_published);
        } else if (filterPublished === "unpublished") {
          filteredCards = filteredCards.filter((c) => !c.listing?.ebay_published);
        }
        if (filterSet) {
          filteredCards = filteredCards.filter((c) => c.result?.top_match?.card?.set_name === filterSet);
        }
        if (filterFinish) {
          filteredCards = filteredCards.filter((c) => c.listing?.finish === filterFinish);
        }
        if (deferredTableSearch.trim()) {
          filteredCards = filteredCards.filter((c) => matchesTableSearch(c, deferredTableSearch));
        }
        const rows = sortDisplayRows(buildDisplayRows(filteredCards));
        return { session, cards, filteredCards, rows };
      })
      .filter((g) => g.cards.length > 0);
  }, [
    sessions,
    identifiedCards,
    filterReview,
    filterCardBack,
    filterPublished,
    filterSet,
    filterFinish,
    deferredTableSearch,
    sortDisplayRows,
  ]);

  const showEmptyState = sessionsWithCards.length === 0 && !isIngesting && !isStalled;

  const visibleCardIds = useMemo(
    () => sessionsWithCards.flatMap(({ rows }) => rows.map((r) => r.representative.id)),
    [sessionsWithCards]
  );

  // Hooks
  const { sidebarCardId, setSidebarCardId, sidebarCard, sidebar } = useMatchSidebar({
    visibleCardIds,
    cards: state.cards,
    language: state.activeSessionLanguage,
    game: state.activeSessionGame,
    dispatch,
  });
  const { ebayPrices, fetchingEbay, fetchEbayPrice, fetchAllEbayPrices } = useEbayPrices({
    identifiedCards,
    selectedCards,
  });

  // Cards already promised to a Card Kingdom order are out of every other
  // channel: they must not be published to eBay or written into a TCG/CK CSV,
  // and the next preflight shouldn't offer them a second time.
  const { queuedEntryIds, refreshCardkingdomQueue } = useCardkingdomQueue(state.activeSessionGame === "mtg");
  const effectiveListings = useMemo(
    () => withoutQueued(listingsForExport, queuedEntryIds),
    [listingsForExport, queuedEntryIds]
  );
  const queuedVisibleCount = useMemo(
    () => identifiedCards.filter((card) => queuedEntryIds.has(card.id)).length,
    [identifiedCards, queuedEntryIds]
  );

  const {
    isExporting,
    exportingPlatform,
    exportError,
    setExportError,
    exportNotice,
    setExportNotice,
    ebayConnected,
    isPublishing,
    publishingCardIds,
    publishSummary,
    setPublishSummary,
    imageUploadErrors,
    setImageUploadErrors,
    publishProgress,
    setPublishProgress,
    publishConfirmPending,
    unscheduledInfo,
    handleCsvDownload,
    cardkingdomPreflight,
    cardkingdomQueued,
    dismissCardkingdomQueued,
    confirmCardkingdomExport,
    dismissCardkingdomPreflight,
    handleEbayPublish,
    handleConfirmPublish,
    handleCancelPublish,
  } = useExportPublish({
    effectiveListings,
    settings: state.settings,
    cards: state.cards,
    dispatch,
    language: state.activeSessionLanguage,
    sessionId: state.activeSessionId ?? undefined,
    useCatalogImages,
    onExported: useCallback(
      async (platform: "ebay" | "tcgplayer") => {
        const sid = state.activeSessionId;
        if (!sid) return;
        try {
          await updateListedPlatforms(sid, [platform]);
        } catch (e) {
          console.warn("Failed to update listedPlatforms:", e);
        }
      },
      [state.activeSessionId]
    ),
    onQueuedForCardkingdom: refreshCardkingdomQueue,
  });

  useNavigationBlocker(
    "ebay-publish",
    "An eBay upload is currently in progress. Leaving this page will interrupt the upload and some listings may not be published.",
    isPublishing
  );

  const totalListedValue = useMemo(
    () => effectiveListings.reduce((sum, item) => sum + (item.price ?? 0) * item.quantity, 0),
    [effectiveListings]
  );
  const totalMarketValue = useMemo(
    () =>
      effectiveListings.reduce((sum, item) => {
        const mkt = getConditionAdjustedPrice(item.card, item.finish, item.condition);
        return sum + (mkt ?? 0) * item.quantity;
      }, 0),
    [effectiveListings]
  );

  const conditionOptions = useMemo<SelectOption[]>(
    () => CONDITIONS.map((c) => ({ label: c.label, value: c.label })),
    []
  );

  const setOptions = useMemo<SelectOption[]>(() => {
    const sets = new Set<string>();
    for (const c of identifiedCards) {
      const setName = c.result?.top_match?.card?.set_name;
      if (setName) sets.add(setName);
    }
    return [...sets].sort((a, b) => a.localeCompare(b)).map((s) => ({ label: s, value: s }));
  }, [identifiedCards]);

  const finishFilterOptions = useMemo<SelectOption[]>(() => {
    const finishes = new Set<string>();
    for (const c of identifiedCards) {
      const finish = c.listing?.finish;
      if (finish) finishes.add(finish);
    }
    return [...finishes].sort((a, b) => a.localeCompare(b)).map((f) => ({ label: f, value: f }));
  }, [identifiedCards]);

  const allFilteredCardIds = useMemo(
    () => sessionsWithCards.flatMap((g) => g.filteredCards.map((c) => c.id)),
    [sessionsWithCards]
  );

  const allSelected = allFilteredCardIds.length > 0 && allFilteredCardIds.every((id) => state.selectedCardIds.has(id));

  const needsReviewCount = identifiedCards.filter(
    (c) => c.result?.top_match?.set_verification?.verified === false
  ).length;

  const cardBackCount = identifiedCards.filter((c) => isCardBack(c.result)).length;

  const wearCount = identifiedCards.filter(
    (c) => c.result?.condition_estimate && c.result.condition_estimate.condition !== "NM"
  ).length;

  // --- Mobile chrome ---
  // The phone header owns session navigation, renaming and retrain progress,
  // which on desktop live inside ReviewPageHeader.
  const isMobile = useIsMobile();
  const { prevId: prevSessionId, nextId: nextSessionId } = useSessionNeighbors(state.activeSessionId);
  const retrainJobs = useRetrainJobs();
  const runningRetrainJobs = retrainJobs
    ? [retrainJobs.condition, retrainJobs.finish].filter((j) => j.status === "running")
    : [];
  const trainingPct =
    runningRetrainJobs.length > 0
      ? Math.round((runningRetrainJobs.reduce((sum, j) => sum + j.progress, 0) / runningRetrainJobs.length) * 100)
      : null;

  // Renaming the session renames the upload sessions that fed it, so History
  // doesn't keep showing the old name — same rule the desktop header uses.
  const renameActiveSession = useCallback(
    (name: string) => {
      if (!state.activeSessionId) return;
      dispatch({ type: "RENAME_SESSION", sessionId: state.activeSessionId, name });
      for (const usId of new Set(state.cards.map((c) => c.sessionId))) {
        dispatch({ type: "RENAME_SESSION", sessionId: usId, name });
      }
    },
    [state.activeSessionId, state.cards, dispatch]
  );

  const refreshTcgPrices = async () => {
    const cards = selectedCards.length > 0 ? selectedCards : identifiedCards;
    const cardIds = [...new Set(cards.flatMap((c) => (c.result ? [c.result.top_match.card.id] : [])))];
    if (cardIds.length === 0) return;
    setIsRefreshingTcgPrices(true);
    try {
      const prices = await enrichPrices(cardIds);
      dispatch({ type: "ENRICH_PRICES", prices });
    } catch {
      /* best-effort */
    } finally {
      setIsRefreshingTcgPrices(false);
    }
  };

  const pumpRescanQueue = () => {
    while (activeRescanWorkersRef.current < 3 && rescanQueueRef.current.length > 0) {
      const job = rescanQueueRef.current.shift();
      if (!job) break;
      activeRescanWorkersRef.current += 1;
      setRescanStatuses((current) => {
        const next = new Map(current);
        next.set(job.card.id, "active");
        return next;
      });

      void (async () => {
        const { card, sessionId, language, game, settings } = job;
        try {
          // Re-identify from the full-resolution scan, not card.preview — that
          // is a ~147x200 thumbnail, on which a card's printed collector line is
          // barely two pixels tall. Rescanning from it loses the set code and
          // number entirely, so identification falls back to artwork alone and
          // returns the wrong printing; a rescan would then overwrite a good
          // ingest-time match with a worse one.
          //
          // A server-hosted scan already *is* that original, so it is read
          // directly: the IndexedDB copy belongs to browser-side sessions, and
          // a stale one there would re-identify the image a rotation had just
          // replaced.
          const serverScan = isServerHostedScan(card.preview);
          const fullPreview = serverScan ? null : await getCardFullPreview(card.id);
          let scanSource = fullPreview ?? card.preview;
          let response = await fetch(scanSource);
          if (!response.ok && fullPreview) {
            scanSource = card.preview;
            response = await fetch(scanSource);
          }
          if (!response.ok) throw new Error(`Could not load scan (${response.status})`);
          const blob = await response.blob();
          let file = new File([blob], `${card.id}-rescan.jpg`, { type: blob.type || "image/jpeg" });
          let preview = card.preview;

          const result = await identifyCard(file, true, undefined, language, true, game);

          // Bring the scan into the orientation the identifier matched it in.
          // A server-hosted scan turns on the backend, in place: rotating it
          // here would swap its /uploads path for a canvas blob, which the next
          // save keeps only as a 200px thumbnail — severing the card from its
          // full-resolution original, which is what left rotate-then-rescan
          // spinning on the same wrong match.
          const turns = ((result.orientation_correction ?? 0) / 90) % 4;
          if (turns > 0 && serverScan) {
            const bustedUrl = await rotateStoredPreview(card.preview, turns);
            sidebar.updateCachedImage(card.id, bustedUrl, card.preview);
          } else {
            for (let turn = 0; turn < turns; turn++) {
              const rotated = await rotateImage(preview);
              if (preview.startsWith("blob:") && preview !== card.preview) URL.revokeObjectURL(preview);
              file = rotated.file;
              preview = rotated.url;
            }
            // The next rescan reads this back in preference to the preview.
            if (turns > 0) await storeCardFullPreview(card.id, file);
          }

          const updatedCard = applyIdentificationResult({ ...card, file, preview }, result, settings);
          const [persistedCard] = await serializeCards([updatedCard]);
          if (!persistedCard) throw new Error("Could not serialize rescan result");
          await updateStoredSessionCard(sessionId, card.id, persistedCard);

          // Keep the open session in sync too. When another session is open,
          // the atomic persistence above is sufficient and avoids dispatching
          // an update into the wrong session.
          if (activeSessionIdRef.current === sessionId) {
            dispatch({ type: "UPDATE_CARD", id: card.id, updates: { file, preview } });
            dispatch({ type: "SET_IDENTIFICATION", id: card.id, result });
          }
        } catch (error) {
          console.error("Targeted rescan failed:", card.id, error);
        } finally {
          rescanCardIdsRef.current.delete(card.id);
          activeRescanWorkersRef.current -= 1;
          setRescanStatuses((current) => {
            const next = new Map(current);
            next.delete(card.id);
            return next;
          });
          pumpRescanQueue();
        }
      })();
    }
  };

  /**
   * Queue cards for re-identification.
   *
   * `overrides` supplies a card the caller has just changed but that the store
   * has not caught up with — `cardsRef` is assigned during render, so a card
   * mutated earlier in the same handler (a flip, say) is still the old one here,
   * and rescanning it would use the scan the caller was trying to move away from.
   */
  const queueRescans = (cardIds: string[], overrides?: CardEntry[]) => {
    if (cardIds.length === 0) return;
    const additions: string[] = [];
    for (const cardId of cardIds) {
      // Resolve at click time. The sidebar remains mounted while a rescan updates
      // the card, so a CardEntry captured by its render can already be stale.
      const card =
        overrides?.find((candidate) => candidate.id === cardId) ??
        cardsRef.current.find((candidate) => candidate.id === cardId);
      if (!card) continue;
      // Repeated clicks may include cards already running or queued. Keep one
      // outstanding rescan per card while still accepting newly selected cards.
      if (rescanCardIdsRef.current.has(card.id)) continue;
      rescanCardIdsRef.current.add(card.id);
      additions.push(card.id);
      rescanQueueRef.current.push({
        card,
        sessionId: state.activeSessionId ?? card.sessionId,
        // Re-identify in the language the card is now marked as, not the one the
        // session was scanned as — correcting the language is a common reason to
        // ask for a rescan in the first place.
        language: lookupLanguage(state.activeSessionLanguage, card.listing?.language),
        game: state.activeSessionGame,
        settings: state.settings,
      });
    }

    if (additions.length > 0) {
      setRescanStatuses((current) => {
        const next = new Map(current);
        for (const id of additions) next.set(id, "queued");
        return next;
      });
    }
    pumpRescanQueue();
  };

  const rescanSelected = () => queueRescans(selectedCards.map((card) => card.id));

  /**
   * Exchange one card's two scans and identify it again from the other side.
   *
   * The remedy for a card that went through the scanner the wrong way up, or
   * for one the scanner knocked out of step with its neighbours. Everything
   * that points at a scan has to move together — the previews, the full-res
   * copies re-identification reads, and the sidebar's own caches — or the card
   * comes back looking flipped while still being identified from the old image.
   */
  const flipSidebarCardSides = useCallback(
    async (cardId: string) => {
      const card = cardsRef.current.find((candidate) => candidate.id === cardId);
      if (!card?.backPreview) return;
      const flipped = flipCardSides(card);
      const targetSession = state.activeSessionId ?? card.sessionId;

      // Before the rescan, which reads the full-res copy in preference to the preview.
      await swapStoredCardImages(card.id);

      dispatch({
        type: "UPDATE_CARD",
        id: card.id,
        updates: {
          preview: flipped.preview,
          backPreview: flipped.backPreview,
          file: flipped.file,
          backFile: flipped.backFile,
          ingestFront: flipped.ingestFront,
          ingestBack: flipped.ingestBack,
        },
      });
      sidebar.swapCachedImages(card.id, flipped.preview, flipped.backPreview);

      try {
        const [persistedCard] = await serializeCards([flipped]);
        if (persistedCard) await updateStoredSessionCard(targetSession, card.id, persistedCard);
      } catch (error) {
        console.error("Persisting flipped sides failed:", error);
      }

      queueRescans([card.id], [flipped]);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps -- queueRescans/dispatch are stable for this handler's lifetime
    [state.activeSessionId, sidebar]
  );

  // Swapping front/back only works on cards whose scans both live on the
  // server (uploaded sessions); watcher and legacy sessions keep only what the
  // browser saved, so the backend has nothing to re-identify from.
  const swapEligibleCards = useMemo(
    () => selectedCards.filter((card) => card.backPreview?.includes("/uploads/sessions/")),
    [selectedCards]
  );
  const [isSwapping, setIsSwapping] = useState(false);

  const swapSelectedSides = useCallback(async () => {
    const targetSession = state.activeSessionId;
    if (!targetSession || swapEligibleCards.length === 0) return;
    setIsSwapping(true);
    try {
      await swapCardSides(
        targetSession,
        swapEligibleCards.map((card) => card.id)
      );
      // The swap puts those cards back to "pending" server-side and restarts
      // the ingest job; reloading picks up the identifying status, which turns
      // the progress panel and its polling back on.
      await loadSessionById(targetSession);
    } catch (error) {
      console.error("Swap sides failed:", error);
    } finally {
      setIsSwapping(false);
    }
  }, [state.activeSessionId, swapEligibleCards, loadSessionById]);

  const activeRescanCount = [...rescanStatuses.values()].filter((status) => status === "active").length;
  const queuedRescanCount = rescanStatuses.size - activeRescanCount;
  const rescanEligibleCount = selectedCards.filter((card) => !rescanStatuses.has(card.id)).length;

  // A card only gets its prices refreshed once it is the top match, so freshen the
  // newly-promoted one here rather than pre-fetching every alternative on load.
  const enrichPromotedMatch = (cardId: string) => {
    enrichPrices([cardId])
      .then((prices) => dispatch({ type: "ENRICH_PRICES", prices }))
      .catch(() => {
        /* best-effort — the stored price stays on screen */
      });
  };

  const swapMatch = (cardId: string, altIndex: number) => {
    const card = state.cards.find((c) => c.id === cardId);
    const result = card?.result;
    if (!result) return;
    const alt = result.alternatives[altIndex];
    dispatch({
      type: "SET_IDENTIFICATION",
      id: cardId,
      result: {
        ...result,
        top_match: alt,
        alternatives: [result.top_match, ...result.alternatives.filter((_, i) => i !== altIndex)],
      },
    });
    enrichPromotedMatch(alt.card.id);
  };

  const selectSearchResult = (cardId: string, selectedCard: Card) => {
    const card = state.cards.find((c) => c.id === cardId);
    const result = card?.result;
    if (!result) return;
    dispatch({
      type: "SET_IDENTIFICATION",
      id: cardId,
      result: {
        ...result,
        top_match: {
          card: selectedCard,
          confidence: 100,
          phash_distance: 0,
          method: "manual",
        },
        alternatives: [result.top_match, ...result.alternatives],
      },
    });
    sidebar.setSidebarSearch("");
    sidebar.setSidebarSearchResults([]);
    enrichPromotedMatch(selectedCard.id);
  };

  const thClass =
    "px-3 py-2 text-center text-xs font-medium text-content-muted cursor-pointer select-none hover:text-content-secondary transition-colors";
  const tdClass = "px-3 py-1.5 text-sm";

  return (
    <div className="relative h-full">
      {cardkingdomPreflight && (
        <CardkingdomPreflightModal
          validation={cardkingdomPreflight}
          listings={effectiveListings}
          mode="queue"
          busy={isExporting}
          onCancel={dismissCardkingdomPreflight}
          onConfirm={confirmCardkingdomExport}
        />
      )}
      <div className="isolate h-full overflow-auto">
        <div className="mx-auto max-w-[90rem] px-3 py-2 md:px-6 md:py-8">
          {/* Phone chrome: the session header, export bar and filter toolbar
              below all collapse into the app's top bar plus one 34px strip.
              Stacked at 390px they cost more than half the screen before the
              first card. */}
          {isMobile && identifiedCards.length > 0 && (
            <MobileReviewHeader
              sessionName={state.activeSessionName}
              game={state.activeSessionGame}
              onRename={renameActiveSession}
              prevId={prevSessionId}
              nextId={nextSessionId}
              onNavigateSession={(id) => navigate(`/review/${encodeURIComponent(id)}`)}
              identifiedCount={identifiedCards.length}
              needsReviewCount={needsReviewCount}
              cardBackCount={cardBackCount}
              wearCount={wearCount}
              listingsCount={effectiveListings.length}
              selectedCount={selectedCards.length}
              totalMarketValue={totalMarketValue}
              totalListedValue={totalListedValue}
              isExporting={isExporting}
              exportingPlatform={exportingPlatform}
              isPublishing={isPublishing}
              ebayConnected={ebayConnected}
              settings={state.settings}
              useCatalogImages={useCatalogImages}
              onDownloadCsv={handleCsvDownload}
              onPublish={handleEbayPublish}
              onUseCatalogImagesChange={setUseCatalogImages}
              onNavigateSettings={() => navigate(ebayConnected === false ? "/settings/ebay" : "/settings/policies")}
              tableSearch={tableSearch}
              setTableSearch={setTableSearch}
              filterReview={filterReview}
              setFilterReview={setFilterReview}
              filterCardBack={filterCardBack}
              setFilterCardBack={setFilterCardBack}
              filterPublished={filterPublished}
              setFilterPublished={setFilterPublished}
              filterSet={filterSet}
              setFilterSet={setFilterSet}
              filterFinish={filterFinish}
              setFilterFinish={setFilterFinish}
              setOptions={setOptions}
              finishFilterOptions={finishFilterOptions}
              fetchAllEbayPrices={fetchAllEbayPrices}
              refreshTcgPrices={refreshTcgPrices}
              isRefreshingTcgPrices={isRefreshingTcgPrices}
              showSchedulePanel={showSchedulePanel}
              setShowSchedulePanel={setShowSchedulePanel}
              trainingPct={trainingPct}
              dispatch={dispatch}
            />
          )}

          {/* Page header */}
          <div className="hidden md:block">
            <ReviewPageHeader
              activeSessionId={state.activeSessionId}
              activeSessionName={state.activeSessionName}
              identifiedCount={identifiedCards.length}
              needsReviewCount={needsReviewCount}
              cardBackCount={cardBackCount}
              wearCount={wearCount}
              cards={state.cards}
              dispatch={dispatch}
              onNavigateSession={(id) => navigate(`/review/${encodeURIComponent(id)}`)}
            />
          </div>

          {/* Watcher failure banner */}
          {state.activeSessionId && <WatcherFailureBanner sessionId={state.activeSessionId} />}

          {/* Export bar. On a phone its controls live in the top bar and the
              session sheet, but its error/summary banners still have to land
              somewhere — `bannersOnly` keeps those and drops the rest. */}
          {identifiedCards.length > 0 && (
            <div className="sticky top-0 z-20">
              <ExportBar
                bannersOnly={isMobile}
                listingsCount={effectiveListings.length}
                game={state.activeSessionGame}
                selectedCount={selectedCards.length}
                totalMarketValue={totalMarketValue}
                totalListedValue={totalListedValue}
                isExporting={isExporting}
                exportingPlatform={exportingPlatform}
                isPublishing={isPublishing}
                ebayConnected={ebayConnected}
                exportError={exportError}
                exportNotice={exportNotice}
                publishSummary={publishSummary}
                imageUploadErrors={imageUploadErrors}
                settings={state.settings}
                useCatalogImages={useCatalogImages}
                cardkingdomQueued={cardkingdomQueued}
                cardkingdomQueuedCount={queuedVisibleCount}
                onDownloadCsv={handleCsvDownload}
                onPublish={handleEbayPublish}
                onUseCatalogImagesChange={setUseCatalogImages}
                onDismissError={() => setExportError(null)}
                onDismissNotice={() => setExportNotice(null)}
                onDismissSummary={() => setPublishSummary(null)}
                onDismissImageErrors={() => setImageUploadErrors([])}
                onDismissCardkingdomQueued={dismissCardkingdomQueued}
                onOpenCardkingdomQueue={() => navigate("/cardkingdom")}
                onNavigateSettings={() => navigate(ebayConnected === false ? "/settings/ebay" : "/settings/policies")}
              />
            </div>
          )}

          {/* Table toolbar */}
          {identifiedCards.length > 0 && !isMobile && (
            <ReviewTableToolbar
              tableSearch={tableSearch}
              setTableSearch={setTableSearch}
              filterReview={filterReview}
              setFilterReview={setFilterReview}
              filterCardBack={filterCardBack}
              setFilterCardBack={setFilterCardBack}
              cardBackCount={cardBackCount}
              filterPublished={filterPublished}
              setFilterPublished={setFilterPublished}
              filterSet={filterSet}
              setFilterSet={setFilterSet}
              filterFinish={filterFinish}
              setFilterFinish={setFilterFinish}
              setOptions={setOptions}
              finishFilterOptions={finishFilterOptions}
              fetchAllEbayPrices={fetchAllEbayPrices}
              refreshTcgPrices={refreshTcgPrices}
              isRefreshingTcgPrices={isRefreshingTcgPrices}
              selectedCount={selectedCards.length}
              showSchedulePanel={showSchedulePanel}
              setShowSchedulePanel={setShowSchedulePanel}
              identifiedCount={identifiedCards.length}
              ebayConnected={ebayConnected}
            />
          )}

          {/* Schedule panel */}
          {showSchedulePanel && identifiedCards.length > 0 && (
            <div className="mb-4">
              <SchedulePanel
                targetCardIds={
                  selectedCards.length > 0 ? selectedCards.map((c) => c.id) : identifiedCards.map((c) => c.id)
                }
                selectedCount={selectedCards.length}
                totalCount={identifiedCards.length}
                lastPublishedTime={globalLastPublishedTime}
                onApply={(startTime, intervalMinutes, cardIds) => {
                  dispatch({ type: "SET_SCHEDULE_INCREMENTAL", startTime, intervalMinutes, cardIds });
                  setShowSchedulePanel(false);
                }}
                onClear={(cardIds) => {
                  for (const id of cardIds) {
                    dispatch({ type: "UPDATE_LISTING", id, listing: { scheduled_upload_time: undefined } });
                  }
                }}
                onClose={() => setShowSchedulePanel(false)}
              />
            </div>
          )}

          {(isIngesting || isStalled) && (
            <IngestProgressPanel
              progress={ingestProgress}
              pendingCards={pendingCards}
              isIngesting={isIngesting}
              onResume={resumeIngest}
              isResuming={isResumingIngest}
              onSkip={skipPending}
            />
          )}

          {isLoadingSession && sessionId !== state.activeSessionId ? (
            <div className="card-panel py-16 text-center">
              <div className="flex flex-col items-center gap-3">
                <Loader2 size={28} className="animate-spin text-accent" />
                <p className="text-sm text-content-muted">Loading session...</p>
              </div>
            </div>
          ) : showEmptyState ? (
            <div className="card-panel py-20 text-center">
              <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-full bg-elevated">
                {identifiedCards.length === 0 ? (
                  <Layers size={28} className="text-content-faint" />
                ) : (
                  <Filter size={28} className="text-content-faint" />
                )}
              </div>
              <p className="mt-4 text-lg font-medium text-content-primary">
                {identifiedCards.length === 0 ? "No cards to review" : "No cards match the current filter"}
              </p>
              <p className="mt-1.5 text-sm text-content-muted">
                {identifiedCards.length === 0
                  ? "Scan your Pokemon cards to identify, price, and list them."
                  : "Try adjusting the search or removing a filter."}
              </p>
              {identifiedCards.length === 0 && (
                <button onClick={() => navigate("/")} className="btn-primary mt-6">
                  Go to Upload
                </button>
              )}
            </div>
          ) : (
            <div className="space-y-8">
              {sessionsWithCards.map(({ session, filteredCards, rows }) => {
                const tableSidebarCardId = filteredCards.some((c) => c.id === sidebarCardId) ? sidebarCardId : null;
                return (
                  <div key={session.id}>
                    <div className="overflow-x-auto rounded-xl border border-border bg-surface">
                      {rows.length === 0 ? (
                        <p className="py-6 text-center text-sm text-content-faint">
                          No cards match the current filter in this session.
                        </p>
                      ) : (
                        <VirtualizedTable
                          rows={rows}
                          selectedCardIds={state.selectedCardIds}
                          sidebarCardId={tableSidebarCardId}
                          ebayPrices={ebayPrices}
                          fetchingEbay={fetchingEbay}
                          publishingCardIds={publishingCardIds}
                          cardkingdomQueuedIds={queuedEntryIds}
                          conditionOptions={conditionOptions}
                          dispatch={dispatch}
                          floorPrice={state.settings.floor_price}
                          titleTemplate={state.settings.title_template}
                          setSidebarCardId={setSidebarCardId}
                          fetchEbayPrice={fetchEbayPrice}
                          openPopoverCardId={openPopoverCardId}
                          setOpenPopoverCardId={setOpenPopoverCardId}
                          tdClass={tdClass}
                          thClass={thClass}
                          defaultCondition={state.settings.default_condition}
                          defaultFinish={state.settings.default_finish}
                          chaosSortEnabled={chaosSortEnabled}
                          allSelected={allSelected}
                          filteredCardIds={allFilteredCardIds}
                          selectedCount={selectedCards.length}
                          selectedCards={selectedCards}
                          handleSort={handleSort}
                          sortKey={sortKey}
                          sortDir={sortDir}
                          sessionLanguage={state.activeSessionLanguage}
                          onRescan={rescanSelected}
                          onSwapSides={swapSelectedSides}
                          swapEligibleCount={swapEligibleCards.length}
                          isSwapping={isSwapping}
                          rescanStatuses={rescanStatuses}
                          activeRescanCount={activeRescanCount}
                          queuedRescanCount={queuedRescanCount}
                          rescanEligibleCount={rescanEligibleCount}
                        />
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {/* Error cards section */}
          <ErrorCardsSection
            cards={state.cards}
            sessionId={state.activeSessionId ?? undefined}
            onRetried={() => {
              if (state.activeSessionId) loadSessionById(state.activeSessionId);
            }}
            onRemove={isIngesting ? undefined : (id) => dispatch({ type: "REMOVE_CARD", id })}
          />
        </div>
      </div>

      {/* Match sidebar */}
      {sidebarCard && sidebarCardId && sidebarCard.result?.top_match && (
        <MatchSidebar
          sidebar={sidebar}
          sidebarCard={sidebarCard}
          sidebarCardId={sidebarCardId}
          setSidebarCardId={setSidebarCardId}
          visibleCardIds={visibleCardIds}
          ebay={sidebarCardId ? ebayPrices[sidebarCardId] : undefined}
          conditionOptions={conditionOptions}
          sessionLanguage={state.activeSessionLanguage}
          onUpdateListing={(update) => {
            if (sidebarCardId) dispatch({ type: "UPDATE_LISTING", id: sidebarCardId, listing: update });
          }}
          onUseEbayPrice={(p) => {
            if (sidebarCardId) {
              const price = Math.max(state.settings.floor_price, p);
              dispatch({ type: "UPDATE_LISTING", id: sidebarCardId, listing: { price } });
            }
          }}
          fetchEbayPrice={fetchEbayPrice}
          fetchingEbay={sidebarCardId ? fetchingEbay.has(sidebarCardId) : false}
          swapMatch={swapMatch}
          selectSearchResult={selectSearchResult}
          onRescan={() => queueRescans([sidebarCardId])}
          onFlipSides={() => void flipSidebarCardSides(sidebarCardId)}
          rescanStatus={rescanStatuses.get(sidebarCard.id)}
        />
      )}

      {publishProgress && (
        <PublishProgressToast
          progress={publishProgress}
          isPublishing={isPublishing}
          onDismiss={() => setPublishProgress(null)}
        />
      )}

      {publishConfirmPending && (
        <PublishConfirmDialog
          unscheduled={unscheduledInfo.unscheduled}
          total={unscheduledInfo.total}
          onConfirm={handleConfirmPublish}
          onCancel={handleCancelPublish}
        />
      )}
    </div>
  );
}
