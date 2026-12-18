import { createListingFromResult } from "@/hooks/useAppState";
import { exportTcgplayerCsv } from "@/lib/api";
import { deleteSession, getSession, saveSession, updateListedPlatforms } from "@/lib/sessionStorage";
import { describeSkippedCards } from "@/lib/tcgplayerSkipped";
import { buildCombinedSession } from "@/pages/historyUtils";
import type { EbayListingItem, Session, SessionSummary } from "@/types";
import { formatLocation } from "@/types";
import { useCallback, useState } from "react";

interface UseHistorySelectionOptions {
  sessions: SessionSummary[];
  currentPage: number;
  fetchPage: (page: number) => Promise<void>;
}

export function useHistorySelection({ sessions, currentPage, fetchPage }: UseHistorySelectionOptions) {
  const [selectMode, setSelectMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [isBulkExporting, setIsBulkExporting] = useState(false);
  const [bulkExportError, setBulkExportError] = useState<string | null>(null);
  const [isCombining, setIsCombining] = useState(false);
  const [combineError, setCombineError] = useState<string | null>(null);

  const toggleSelectMode = useCallback(() => {
    setSelectMode((prev) => {
      if (prev) setSelectedIds(new Set());
      return !prev;
    });
    setBulkExportError(null);
    setCombineError(null);
  }, []);

  const toggleSelected = useCallback((id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const selectAll = useCallback(() => {
    setSelectedIds(new Set(sessions.map((s) => s.id)));
  }, [sessions]);

  const deselectAll = useCallback(() => {
    setSelectedIds(new Set());
  }, []);

  const clearSelection = useCallback(() => {
    setSelectedIds(new Set());
    setSelectMode(false);
  }, []);

  function buildListingsFromSession(session: Session): EbayListingItem[] {
    const result: EbayListingItem[] = [];
    for (const c of session.cards) {
      if (c.status !== "identified") continue;
      const listing = c.listing ?? (c.result?.top_match ? createListingFromResult(c.result, session.settings) : null);
      if (!listing) continue;
      let customLabel: string;
      if (c.storage) {
        customLabel = formatLocation(c.storage.locationLabel, c.storage.position);
      } else {
        const idx = session.cards.indexOf(c) + 1;
        customLabel = `${session.name}-${idx}`;
      }
      result.push({
        ...listing,
        custom_label: customLabel,
        storage: c.storage,
        entryIds: [c.id],
        source_session_id: session.id,
      });
    }
    return result;
  }

  /**
   * Sessions still being identified hold placeholder cards the ingest job has
   * yet to fill in. Exporting one silently ships a partial list (and marks the
   * whole session as listed); combining one both drops those cards and deletes
   * a session the job is still writing to. Block both until it finishes.
   */
  const identifyingNames = (): string[] =>
    sessions.filter((s) => selectedIds.has(s.id) && s.status === "identifying").map((s) => s.name || s.id);

  const handleBulkTcgExport = async () => {
    if (selectedIds.size === 0) return;
    const busy = identifyingNames();
    if (busy.length > 0) {
      setBulkExportError(`Still identifying: ${busy.join(", ")}. Wait for it to finish.`);
      return;
    }
    setIsBulkExporting(true);
    setBulkExportError(null);

    try {
      const sessionPromises = [...selectedIds].map((id) => getSession(id));
      const fullSessions = (await Promise.all(sessionPromises)).filter((s): s is Session => s !== undefined);

      if (fullSessions.length === 0) {
        setBulkExportError("Could not load selected sessions.");
        return;
      }

      const allListings: EbayListingItem[] = [];
      for (const session of fullSessions) {
        allListings.push(...buildListingsFromSession(session));
      }

      if (allListings.length === 0) {
        setBulkExportError("No identified cards with listings in selected sessions.");
        return;
      }

      const settings = fullSessions[0].settings;
      const language = fullSessions[0].language ?? "en";
      const sessionIds = fullSessions.map((s) => s.id);

      const downloadName = `tcgplayer_bulk_export_${new Date().toISOString().slice(0, 10)}.csv`;
      const { blob, skipped, skippedIndexes, skippedTotal } = await exportTcgplayerCsv(
        allListings,
        settings,
        language,
        true,
        undefined,
        sessionIds,
        downloadName
      );

      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = downloadName;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);

      const skippedSet = new Set(skippedIndexes);
      const exportedSessionIds = new Set(
        allListings.filter((_, i) => !skippedSet.has(i)).map((l) => l.source_session_id)
      );
      for (const session of fullSessions) {
        if (exportedSessionIds.has(session.id)) await updateListedPlatforms(session.id, ["tcgplayer"]);
      }
      if (skippedTotal > 0) setBulkExportError(describeSkippedCards(skipped, skippedTotal));

      fetchPage(currentPage);
      clearSelection();
    } catch (err) {
      setBulkExportError(err instanceof Error ? err.message : "Bulk export failed");
    } finally {
      setIsBulkExporting(false);
    }
  };

  const handleCombineSessions = async () => {
    if (selectedIds.size < 2) return;
    const busy = identifyingNames();
    if (busy.length > 0) {
      setCombineError(`Still identifying: ${busy.join(", ")}. Wait for it to finish.`);
      return;
    }
    setIsCombining(true);
    setCombineError(null);

    try {
      const sessionPromises = [...selectedIds].map((id) => getSession(id));
      const fullSessions = (await Promise.all(sessionPromises)).filter((s): s is Session => s !== undefined);

      if (fullSessions.length < 2) {
        setCombineError("Could not load enough sessions to combine.");
        return;
      }

      const combinedSession = buildCombinedSession(fullSessions, new Date().toISOString());

      await saveSession(combinedSession);

      for (const session of fullSessions) {
        await deleteSession(session.id);
      }

      fetchPage(0);
      clearSelection();
    } catch (err) {
      setCombineError(err instanceof Error ? err.message : "Combine failed");
    } finally {
      setIsCombining(false);
    }
  };

  return {
    selectMode,
    selectedIds,
    isBulkExporting,
    bulkExportError,
    isCombining,
    combineError,
    toggleSelectMode,
    toggleSelected,
    selectAll,
    deselectAll,
    clearSelection,
    handleBulkTcgExport,
    handleCombineSessions,
  };
}
