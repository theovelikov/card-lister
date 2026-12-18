import ScannerWatcherPanel from "@/components/ScannerWatcherPanel";
import { SessionCard } from "@/components/history/SessionCard";
import { useAppState } from "@/hooks/useAppState";
import { useHistoryEditing } from "@/hooks/useHistoryEditing";
import { useHistorySelection } from "@/hooks/useHistorySelection";
import { usePagination } from "@/hooks/usePagination";
import { formatDate } from "@/lib/format";
import { deleteSession, getSessionSummariesPage } from "@/lib/sessionStorage";
import type { SessionSummary } from "@/types";
import { CheckSquare, ChevronLeft, ChevronRight, Clock, Download, Layers, Loader2, ScanLine, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

const PLATFORM_FILTER_KEY = "pokemon-lister-history-platform-filter";
const HISTORY_REFRESH_MS = 5000;

function computePageSize(): number {
  const w = window.innerWidth;
  const h = window.innerHeight;

  let cols: number;
  if (w >= 2100) cols = 7;
  else if (w >= 1800) cols = 6;
  else if (w >= 1536) cols = 5;
  else if (w >= 1280) cols = 4;
  else if (w >= 1024) cols = 3;
  else if (w >= 640) cols = 2;
  else cols = 1;

  const cardHeight = 400;
  const overhead = 200;
  const rows = Math.max(2, Math.ceil((h - overhead) / cardHeight));

  return Math.max(12, cols * rows * 2);
}

type PlatformFilter = "all" | "ebay" | "tcgplayer" | "unpublished";

function getStoredPlatformFilter(): PlatformFilter {
  const stored = localStorage.getItem(PLATFORM_FILTER_KEY);
  if (stored === "ebay" || stored === "tcgplayer" || stored === "unpublished") return stored;
  return "all";
}

export default function HistoryPage() {
  const { state } = useAppState();
  const navigate = useNavigate();
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [platformFilter, setPlatformFilter] = useState<PlatformFilter>(getStoredPlatformFilter);
  const [showScanner, setShowScanner] = useState(false);
  const filterRef = useRef(platformFilter);

  const { currentPage, setCurrentPage, hasMore, setHasMore, pageSizeRef, goToPage } = usePagination(computePageSize);
  // Read by the identifying-session refresh timer, which must not restart (and
  // reset its interval) every time the page changes.
  const currentPageRef = useRef(currentPage);
  currentPageRef.current = currentPage;

  const fetchPage = useCallback(
    async (page: number) => {
      setLoading(true);
      const pageSize = pageSizeRef.current;
      const result = await getSessionSummariesPage(page * pageSize, pageSize, filterRef.current);
      setSessions(result.summaries);
      setHasMore(result.hasMore);
      setCurrentPage(page);
      setLoading(false);
    },
    [pageSizeRef, setHasMore, setCurrentPage]
  );

  const refreshQuietly = useCallback(async () => {
    const page = currentPageRef.current;
    const pageSize = pageSizeRef.current;
    const filter = filterRef.current;
    try {
      const result = await getSessionSummariesPage(page * pageSize, pageSize, filter);
      if (page !== currentPageRef.current || filter !== filterRef.current) return;
      setSessions((prev) => (JSON.stringify(prev) === JSON.stringify(result.summaries) ? prev : result.summaries));
      setHasMore(result.hasMore);
    } catch {}
  }, [pageSizeRef, setHasMore]);

  const selection = useHistorySelection({ sessions, currentPage, fetchPage });
  const editing = useHistoryEditing({ sessions, setSessions });

  const handleFilterChange = useCallback(
    (filter: PlatformFilter) => {
      filterRef.current = filter;
      setPlatformFilter(filter);
      localStorage.setItem(PLATFORM_FILTER_KEY, filter);
      selection.deselectAll();
      fetchPage(0);
    },
    [fetchPage, selection]
  );

  useEffect(() => {
    fetchPage(0);
  }, [fetchPage]);

  useEffect(() => {
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void refreshQuietly();
    }, HISTORY_REFRESH_MS);
    return () => clearInterval(timer);
  }, [refreshQuietly]);

  const handleLoad = (id: string) => {
    navigate(`/review/${encodeURIComponent(id)}`);
  };

  const handleDelete = async (id: string) => {
    await deleteSession(id);
    editing.cancelDelete();
    if (sessions.length === 1 && currentPage > 0) {
      fetchPage(currentPage - 1);
    } else {
      fetchPage(currentPage);
    }
  };

  return (
    <div className="mx-auto w-full px-3 py-4 md:px-[5%] md:py-8">
      <div className="mb-6 flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-content-primary">Session History</h1>
          <p className="mt-1 text-sm text-content-muted">Browse and restore your past upload sessions.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={selection.toggleSelectMode}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-medium transition-colors ${
              selection.selectMode
                ? "border-purple-500 bg-purple-500/10 text-purple-400"
                : "border-border bg-elevated/50 text-content-muted hover:text-content-primary"
            }`}
          >
            <CheckSquare size={14} />
            Select
          </button>
          <button
            onClick={() => setShowScanner(!showScanner)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-medium transition-colors ${
              showScanner
                ? "border-accent bg-accent/10 text-accent"
                : "border-border bg-elevated/50 text-content-muted hover:text-content-primary"
            }`}
          >
            <ScanLine size={14} />
            Scanner
          </button>
          <div className="flex items-center gap-0.5 overflow-x-auto rounded-lg border border-border bg-elevated/50 p-1">
            {(
              [
                { value: "all", label: "All" },
                { value: "ebay", label: "eBay" },
                { value: "tcgplayer", label: "TCG" },
                { value: "unpublished", label: "New" },
              ] as const
            ).map(({ value, label }) => (
              <button
                key={value}
                onClick={() => handleFilterChange(value)}
                className={`whitespace-nowrap rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors ${
                  platformFilter === value
                    ? value === "ebay"
                      ? "bg-blue-500/20 text-blue-400 shadow-sm"
                      : value === "tcgplayer"
                        ? "bg-purple-500/20 text-purple-400 shadow-sm"
                        : value === "unpublished"
                          ? "bg-amber-500/20 text-amber-400 shadow-sm"
                          : "bg-surface text-content-primary shadow-sm"
                    : "text-content-muted hover:text-content-secondary"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {showScanner && (
        <div className="mb-6 rounded-xl border border-border bg-surface p-5">
          <div className="mb-4 flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-content-primary">Auto-Scan Settings</h2>
              <p className="mt-0.5 text-xs text-content-muted">
                Monitor a folder for scanned card images. Subfolders become chaos sort labels.
              </p>
            </div>
            <button
              onClick={() => setShowScanner(false)}
              className="rounded-md p-1 text-content-muted transition-colors hover:text-content-primary"
            >
              <X size={16} />
            </button>
          </div>
          <ScannerWatcherPanel />
        </div>
      )}

      {loading ? (
        <div className="flex h-[calc(100dvh-10rem)] items-center justify-center">
          <Loader2 size={24} className="animate-spin text-content-muted" />
        </div>
      ) : sessions.length === 0 ? (
        <div className="card-panel py-20 text-center">
          <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-full bg-accent-tint">
            <Clock size={28} className="text-accent" />
          </div>
          {platformFilter !== "all" ? (
            <>
              <p className="mt-4 text-lg font-medium text-content-primary">
                No {platformFilter === "ebay" ? "eBay" : platformFilter === "tcgplayer" ? "TCGPlayer" : "unpublished"}{" "}
                sessions
              </p>
              <p className="mt-1.5 text-sm text-content-muted">No sessions match this filter.</p>
              <button onClick={() => handleFilterChange("all")} className="btn-primary mt-6">
                Show All Sessions
              </button>
            </>
          ) : (
            <>
              <p className="mt-4 text-lg font-medium text-content-primary">No sessions yet</p>
              <p className="mt-1.5 text-sm text-content-muted">
                Each batch of cards you scan becomes a session. Upload your first scans and they'll show up here, ready
                to review, price and list.
              </p>
              <button onClick={() => navigate("/")} className="btn-primary mt-6">
                Scan your first cards
              </button>
            </>
          )}
        </div>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-5 min-[1800px]:grid-cols-6 min-[2100px]:grid-cols-7">
            {sessions.map((session) => (
              <SessionCard
                key={session.id}
                session={session}
                isActive={state.activeSessionId === session.id}
                selectMode={selection.selectMode}
                isSelected={selection.selectedIds.has(session.id)}
                editingId={editing.editingId}
                editingName={editing.editingName}
                deletingId={editing.deletingId}
                onLoad={handleLoad}
                onToggleSelected={selection.toggleSelected}
                onStartRename={editing.startRename}
                onEditingNameChange={editing.setEditingName}
                onCommitRename={editing.commitRename}
                onCancelRename={editing.cancelRename}
                onTogglePlatform={editing.togglePlatform}
                onRequestDelete={editing.requestDelete}
                onConfirmDelete={handleDelete}
                onCancelDelete={editing.cancelDelete}
                formatDate={formatDate}
              />
            ))}
          </div>
          {selection.selectMode && (
            <div className="sticky bottom-4 z-20 mx-auto mt-4 flex w-full flex-wrap items-center justify-center gap-2 rounded-xl border border-purple-500/30 bg-surface/95 px-3 py-3 shadow-lg backdrop-blur-sm md:w-fit md:gap-3 md:px-5">
              <span className="text-sm font-medium text-content-secondary">
                {selection.selectedIds.size} session{selection.selectedIds.size !== 1 && "s"} selected
              </span>
              {selection.selectedIds.size < sessions.length && (
                <button
                  onClick={(e) => {
                    e.stopPropagation();
                    selection.selectAll();
                  }}
                  className="text-xs font-medium text-purple-400 hover:text-purple-300"
                >
                  Select All
                </button>
              )}
              {selection.selectedIds.size > 0 && (
                <button
                  onClick={(e) => {
                    e.stopPropagation();
                    selection.deselectAll();
                  }}
                  className="text-xs font-medium text-content-muted hover:text-content-secondary"
                >
                  Deselect All
                </button>
              )}
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  selection.handleBulkTcgExport();
                }}
                disabled={selection.selectedIds.size === 0 || selection.isBulkExporting}
                className="inline-flex items-center gap-1.5 rounded-lg bg-purple-600 px-3 py-2 text-xs font-medium text-white transition-colors hover:bg-purple-700 disabled:opacity-50"
              >
                {selection.isBulkExporting ? <Loader2 size={14} className="animate-spin" /> : <Download size={14} />}
                <span className="hidden sm:inline">Export TCGPlayer CSV</span>
                <span className="sm:hidden">TCG CSV</span>
              </button>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  selection.handleCombineSessions();
                }}
                disabled={selection.selectedIds.size < 2 || selection.isCombining || selection.isBulkExporting}
                className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-2 text-xs font-medium text-white transition-colors hover:bg-blue-700 disabled:opacity-50"
              >
                {selection.isCombining ? <Loader2 size={14} className="animate-spin" /> : <Layers size={14} />}
                Combine
              </button>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  selection.toggleSelectMode();
                }}
                className="rounded-lg border border-border px-3 py-2 text-xs font-medium text-content-muted transition-colors hover:text-content-secondary"
              >
                Cancel
              </button>
              {(selection.bulkExportError || selection.combineError) && (
                <span className="text-xs text-red-400">{selection.bulkExportError || selection.combineError}</span>
              )}
            </div>
          )}
          {(currentPage > 0 || hasMore) && (
            <div className="mt-6 flex items-center justify-center gap-2">
              <button
                onClick={() => goToPage(currentPage - 1, fetchPage)}
                disabled={currentPage === 0}
                className="hover:bg-surface-hover inline-flex items-center gap-1 rounded-lg border border-border px-3 py-2 text-sm font-medium text-content-secondary transition-colors disabled:pointer-events-none disabled:opacity-40"
              >
                <ChevronLeft size={16} />
                Previous
              </button>

              <span className="px-3 py-2 text-sm tabular-nums text-content-muted">Page {currentPage + 1}</span>

              <button
                onClick={() => goToPage(currentPage + 1, fetchPage)}
                disabled={!hasMore}
                className="hover:bg-surface-hover inline-flex items-center gap-1 rounded-lg border border-border px-3 py-2 text-sm font-medium text-content-secondary transition-colors disabled:pointer-events-none disabled:opacity-40"
              >
                Next
                <ChevronRight size={16} />
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
