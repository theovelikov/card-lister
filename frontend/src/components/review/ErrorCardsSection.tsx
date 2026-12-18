import { scanFileName } from "@/lib/scanName";
import { reidentifyErrors } from "@/lib/sessionStorage";
import type { CardEntry } from "@/types";
import { AlertTriangle, ChevronDown, ImageOff, RefreshCw, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";

function headline(errorCount: number, unreadableCount: number): string {
  const plural = errorCount !== 1 ? "s" : "";
  if (unreadableCount === errorCount) return `${errorCount} scan${plural} couldn't be read`;
  return `${errorCount} card${plural} failed identification`;
}

export function ErrorCardsSection({
  cards,
  sessionId,
  onRetried,
  onRemove,
}: {
  cards: CardEntry[];
  sessionId?: string;
  onRetried?: () => void;
  onRemove?: (cardId: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const errorCards = useMemo(() => cards.filter((c) => c.status === "error"), [cards]);
  const unreadableCount = errorCards.filter((c) => c.errorReason === "unreadable").length;
  const canRetry = sessionId !== undefined && unreadableCount < errorCards.length;

  if (errorCards.length === 0) return null;

  const handleRetry = async () => {
    if (!sessionId || retrying) return;
    setRetrying(true);
    try {
      await reidentifyErrors(sessionId);
      onRetried?.();
    } catch (e) {
      console.error("Retry failed cards:", e);
    } finally {
      setRetrying(false);
    }
  };

  return (
    <div className="mt-6">
      <div className="flex w-full items-center gap-2 rounded-lg border border-red-500/20 bg-red-500/5 px-4 py-3">
        <button
          onClick={() => setExpanded(!expanded)}
          className="flex flex-1 items-center gap-2 text-left transition-colors"
        >
          <AlertTriangle size={16} className="shrink-0 text-red-400" />
          <span className="text-sm font-medium text-red-400">{headline(errorCards.length, unreadableCount)}</span>
          <ChevronDown
            size={14}
            className={`shrink-0 text-red-400/60 transition-transform ${expanded ? "rotate-180" : ""}`}
          />
        </button>
        {canRetry && (
          <button
            onClick={handleRetry}
            disabled={retrying}
            className="inline-flex shrink-0 items-center gap-1 rounded bg-red-600 px-2.5 py-1 text-xs font-medium text-white transition-colors hover:bg-red-700 disabled:opacity-50"
            title="Re-run identification on the failed cards"
          >
            <RefreshCw size={12} className={retrying ? "animate-spin" : ""} />
            {retrying ? "Retrying…" : "Retry failed"}
          </button>
        )}
      </div>

      {expanded && (
        <div className="mt-2 grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 xl:grid-cols-8">
          {errorCards.map((card) => {
            const unreadable = card.errorReason === "unreadable";
            const name = scanFileName(card.preview);
            return (
              <div key={card.id} className="overflow-hidden rounded-lg border border-red-500/20 bg-surface">
                {card.preview && !unreadable ? (
                  <img
                    src={card.preview}
                    alt={name ?? "Failed card"}
                    className="aspect-[2.5/3.5] w-full object-cover opacity-60"
                  />
                ) : (
                  <div className="flex aspect-[2.5/3.5] flex-col items-center justify-center gap-2 bg-elevated px-2 text-center">
                    <ImageOff size={24} className="text-content-faint" />
                    {unreadable && <span className="text-xs text-content-muted">This image couldn&apos;t be read</span>}
                  </div>
                )}
                <div className="flex items-center gap-1 px-2 py-1.5">
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-xs font-medium text-red-400" title={name ?? undefined}>
                      {name ?? "Unknown scan"}
                    </p>
                    {card.storage && (
                      <p className="truncate text-xs text-content-muted">
                        {card.storage.locationLabel} #{card.storage.position}
                      </p>
                    )}
                  </div>
                  {onRemove && (
                    <button
                      type="button"
                      onClick={() => onRemove(card.id)}
                      aria-label={`Remove ${name ?? "this scan"}`}
                      title="Remove from this session"
                      className="flex h-7 w-7 shrink-0 items-center justify-center rounded text-content-muted transition-colors hover:bg-red-500/10 hover:text-red-500"
                    >
                      <Trash2 size={13} />
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
