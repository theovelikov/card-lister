import { PlatformBadge } from "@/components/history/PlatformBadge";
import { cardImageSrc } from "@/lib/cardImage";
import type { ExportPlatform, SessionSummary } from "@/types";
import {
  AlertTriangle,
  Check,
  CheckSquare,
  ImageOff,
  Loader2,
  Pencil,
  ScanLine,
  Square,
  Trash2,
  X,
} from "lucide-react";

interface SessionCardProps {
  session: SessionSummary;
  isActive: boolean;
  selectMode: boolean;
  isSelected: boolean;
  editingId: string | null;
  editingName: string;
  deletingId: string | null;
  onLoad: (id: string) => void;
  onToggleSelected: (id: string) => void;
  onStartRename: (summary: SessionSummary, e: React.MouseEvent) => void;
  onEditingNameChange: (name: string) => void;
  onCommitRename: () => void;
  onCancelRename: () => void;
  onTogglePlatform: (summary: SessionSummary, platform: ExportPlatform) => void;
  onRequestDelete: (id: string) => void;
  onConfirmDelete: (id: string) => void;
  onCancelDelete: () => void;
  formatDate: (iso: string) => string;
}

export function SessionCard({
  session,
  isActive,
  selectMode,
  isSelected,
  editingId,
  editingName,
  deletingId,
  onLoad,
  onToggleSelected,
  onStartRename,
  onEditingNameChange,
  onCommitRename,
  onCancelRename,
  onTogglePlatform,
  onRequestDelete,
  onConfirmDelete,
  onCancelDelete,
  formatDate,
}: SessionCardProps) {
  const heroCard = session.previewCards[0];
  const thumbnails = session.previewCards.slice(1, 5);
  const remaining = session.cardCount - 1 - thumbnails.length;
  const listedPlatforms = new Set(session.listedPlatforms ?? []);
  // Cards that neither identified nor errored — scans the ingest job never got
  // to. Legacy sessions predate the counters, so a zero cardCount is not a
  // shortfall.
  const isIncomplete =
    session.cardCount > 0 && session.identifiedCount + (session.erroredCount ?? 0) < session.cardCount;

  return (
    <div
      onClick={() => {
        if (selectMode) onToggleSelected(session.id);
        else onLoad(session.id);
      }}
      className={`card-panel group relative flex cursor-pointer flex-col overflow-hidden p-0 transition-all hover:border-border-input hover:shadow-elevated ${
        isActive ? "shadow-md shadow-accent/10 ring-1 ring-accent/40" : ""
      } ${selectMode && isSelected ? "shadow-md shadow-purple-500/10 ring-2 ring-purple-500/60" : ""}`}
    >
      {selectMode && (
        <div className="absolute left-2 top-2 z-10">
          {isSelected ? (
            <CheckSquare size={20} className="text-purple-400" />
          ) : (
            <Square size={20} className="text-content-tertiary" />
          )}
        </div>
      )}

      <div className="bg-transparent p-3">
        {heroCard ? (
          <div className="flex flex-col gap-2">
            <div className="flex items-center justify-center">
              <img
                src={cardImageSrc(heroCard.imageUrl)}
                alt="Most valuable card"
                className="h-48 w-auto rounded-lg object-contain"
                loading="lazy"
                decoding="async"
              />
            </div>
            {thumbnails.length > 0 && (
              <div className="flex items-center justify-center gap-1.5">
                {thumbnails.map((card) => (
                  <img
                    key={card.id}
                    src={cardImageSrc(card.imageUrl)}
                    alt=""
                    className="h-16 w-auto rounded object-contain"
                    loading="lazy"
                    decoding="async"
                  />
                ))}
                {remaining > 0 && (
                  <div className="flex h-16 w-12 items-center justify-center rounded bg-accent-tint text-xs font-medium text-accent">
                    +{remaining}
                  </div>
                )}
              </div>
            )}
          </div>
        ) : (
          <div className="flex h-48 items-center justify-center rounded-lg bg-accent-tint/50">
            <ImageOff size={32} className="text-accent/30" />
          </div>
        )}
      </div>

      <div className="flex flex-1 flex-col gap-3 p-4">
        <div className="min-w-0">
          {editingId === session.id ? (
            <div className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
              <input
                type="text"
                value={editingName}
                onChange={(e) => onEditingNameChange(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") onCommitRename();
                  if (e.key === "Escape") onCancelRename();
                }}
                className="input-field h-7 w-full text-sm"
                autoFocus
              />
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  onCommitRename();
                }}
                className="flex h-10 w-10 items-center justify-center rounded text-green-500 hover:bg-elevated md:h-auto md:w-auto md:p-1"
              >
                <Check size={14} />
              </button>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  onCancelRename();
                }}
                className="flex h-10 w-10 items-center justify-center rounded text-content-muted hover:bg-elevated md:h-auto md:w-auto md:p-1"
              >
                <X size={14} />
              </button>
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <h3 className="truncate text-sm font-semibold text-content-secondary">{session.name}</h3>
              <button
                onClick={(e) => onStartRename(session, e)}
                className="rounded p-2 text-content-tertiary transition-opacity hover:text-content-secondary md:p-0.5 md:opacity-0 md:group-hover:opacity-100"
              >
                <Pencil size={11} />
              </button>
            </div>
          )}

          <div className="mt-1 flex items-center gap-2 text-xs text-content-muted">
            <span>{formatDate(session.updatedAt)}</span>
            <span className="text-content-faint">&middot;</span>
            <span>
              {/* A stalled drop keeps its unidentified scans in cardCount, so the
                  bare total reads as a healthy session that is simply smaller
                  than it is. Show the shortfall instead. */}
              {isIncomplete && `${session.identifiedCount} of `}
              {session.cardCount} card
              {session.cardCount !== 1 && "s"}
            </span>
            {session.status === "identifying" && (
              <>
                <span className="text-content-faint">&middot;</span>
                <span className="inline-flex items-center gap-1 text-accent">
                  <Loader2 size={11} className="animate-spin" />
                  Identifying {session.identifiedCount + (session.erroredCount ?? 0)}/{session.cardCount}
                </span>
              </>
            )}
            {isIncomplete && session.status !== "identifying" && (
              <>
                <span className="text-content-faint">&middot;</span>
                <span className="inline-flex items-center gap-1 text-red-400">
                  <AlertTriangle size={11} />
                  {session.cardCount - session.identifiedCount - (session.erroredCount ?? 0)} not identified
                </span>
              </>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <PlatformBadge
            platform="ebay"
            active={listedPlatforms.has("ebay") || !!session.sessionFullyPublishedAt}
            disabled={!!session.sessionFullyPublishedAt}
            onToggle={() => onTogglePlatform(session, "ebay")}
          />
          <PlatformBadge
            platform="tcgplayer"
            active={listedPlatforms.has("tcgplayer")}
            onToggle={() => onTogglePlatform(session, "tcgplayer")}
          />
          {session.id.startsWith("watcher-") && (
            <span className="inline-flex min-h-8 items-center gap-1 rounded-full border border-blue-500/40 bg-blue-500/20 px-2.5 text-xs font-medium text-blue-400 md:min-h-0 md:py-1">
              <ScanLine size={11} />
              Auto-Scanned
            </span>
          )}
          {session.sessionFullyPublishedAt && (
            <span className="inline-flex min-h-8 items-center gap-1 rounded-full border border-green-500/40 bg-green-500/20 px-2.5 text-xs font-medium text-green-400 md:min-h-0 md:py-1">
              <Check size={11} />
              Published
            </span>
          )}
        </div>

        {deletingId === session.id ? (
          <div className="mt-auto flex flex-col gap-2 pt-1" onClick={(e) => e.stopPropagation()}>
            <p className="text-xs font-medium text-red-400">Delete this session and all its cards?</p>
            <div className="flex items-center gap-2">
              <button
                onClick={() => onConfirmDelete(session.id)}
                className="min-h-11 flex-1 justify-center rounded-lg bg-red-600 px-3 text-xs font-medium text-white transition-colors hover:bg-red-700 md:min-h-0 md:py-1.5"
              >
                Delete
              </button>
              <button
                onClick={() => onCancelDelete()}
                className="hover:bg-surface-hover min-h-11 flex-1 justify-center rounded-lg border border-border px-3 text-xs font-medium text-content-secondary transition-colors md:min-h-0 md:py-1.5"
              >
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <div className="mt-auto flex items-center gap-2 pt-1">
            <button
              onClick={(e) => {
                e.stopPropagation();
                onLoad(session.id);
              }}
              className="btn-primary min-h-11 flex-1 justify-center text-sm md:min-h-0 md:py-1.5 md:text-xs"
            >
              {isActive ? "Resume" : "Load"}
            </button>
            <button
              onClick={(e) => {
                e.stopPropagation();
                onRequestDelete(session.id);
              }}
              className="flex h-11 w-11 items-center justify-center rounded text-content-tertiary hover:bg-red-500/10 hover:text-red-400 md:h-auto md:w-auto md:p-1.5"
            >
              <Trash2 size={14} />
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
