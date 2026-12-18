import { reidentifyErrors } from "@/lib/sessionStorage";
import type { CardEntry } from "@/types";
import { AlertTriangle, ChevronDown, ImageOff, RefreshCw } from "lucide-react";
import { useMemo, useState } from "react";

export function ErrorCardsSection({
  cards,
  sessionId,
  onRetried,
}: {
  cards: CardEntry[];
  sessionId?: string;
  onRetried?: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const errorCards = useMemo(() => cards.filter((c) => c.status === "error"), [cards]);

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
          <span className="text-sm font-medium text-red-400">
            {errorCards.length} card{errorCards.length !== 1 ? "s" : ""} failed identification
          </span>
          <ChevronDown
            size={14}
            className={`shrink-0 text-red-400/60 transition-transform ${expanded ? "rotate-180" : ""}`}
          />
        </button>
        {sessionId && (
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
          {errorCards.map((card) => (
            <div key={card.id} className="overflow-hidden rounded-lg border border-red-500/20 bg-surface">
              {card.preview ? (
                <img src={card.preview} alt="Failed card" className="aspect-[2.5/3.5] w-full object-cover opacity-60" />
              ) : (
                <div className="flex aspect-[2.5/3.5] items-center justify-center bg-elevated">
                  <ImageOff size={24} className="text-content-faint" />
                </div>
              )}
              <div className="px-2 py-1.5">
                <p className="truncate text-xs font-medium text-red-400">
                  {card.preview ? decodeURIComponent(card.preview.split("/").pop() ?? "Error") : "Error"}
                </p>
                {card.storage && (
                  <p className="truncate text-xs text-content-muted">
                    {card.storage.locationLabel} #{card.storage.position}
                  </p>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
