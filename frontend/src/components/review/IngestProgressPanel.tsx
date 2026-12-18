import { useAppInfo } from "@/hooks/useAppInfo";
import { scanFileName } from "@/lib/scanName";
import type { CardEntry, SessionProgress } from "@/types";
import { formatLocation } from "@/types";
import { AlertTriangle, Loader2, RotateCw, Square, X } from "lucide-react";
import { useMemo, useState } from "react";

interface IngestProgressPanelProps {
  progress: SessionProgress | null;
  pendingCards: CardEntry[];
  /** Whether the server job is actually running right now. */
  isIngesting: boolean;
  onResume?: () => void;
  isResuming?: boolean;
  onSkip?: (cardIds: string[]) => Promise<void>;
}

/** How many not-yet-identified scans to show as tiles. */
const MAX_PLACEHOLDERS = 24;

/**
 * Progress for a session the server is identifying — or stopped identifying.
 *
 * Cards land in the table above as they identify; this shows what's left. The
 * tiles use the uploaded scan itself, so the operator can see the drop arrived
 * in the right order (and spot an upside-down or misfed scan) before any card
 * has been identified at all.
 *
 * It renders for a stalled drop too. A half-finished session is otherwise
 * indistinguishable from a small one: the table only shows identified cards, so
 * the scans that never made it through are simply invisible.
 */
export default function IngestProgressPanel({
  progress,
  pendingCards,
  isIngesting,
  onResume,
  isResuming = false,
  onSkip,
}: IngestProgressPanelProps) {
  const { info } = useAppInfo();
  const [skipping, setSkipping] = useState<ReadonlySet<string>>(new Set());
  const [confirmStop, setConfirmStop] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [skipError, setSkipError] = useState<string | null>(null);

  const ordered = useMemo(
    () =>
      [...pendingCards]
        .sort((a, b) => (a.storage?.position ?? 0) - (b.storage?.position ?? 0))
        .slice(0, MAX_PLACEHOLDERS),
    [pendingCards]
  );

  // Fall back to the cards on hand: a stalled session may be rendering before
  // the first status poll comes back.
  const total = progress?.total ?? 0;
  const done = (progress?.identified ?? 0) + (progress?.errored ?? 0);
  const remaining = progress ? Math.max(0, total - done) : pendingCards.length;
  const stopped = !isIngesting;
  const percent = total > 0 ? (done / total) * 100 : 0;

  const skip = async (cardId: string) => {
    if (!onSkip) return;
    setSkipping((prev) => new Set(prev).add(cardId));
    setSkipError(null);
    try {
      await onSkip([cardId]);
    } catch (e) {
      setSkipError(e instanceof Error ? e.message : "Couldn't skip that scan");
    } finally {
      setSkipping((prev) => {
        const next = new Set(prev);
        next.delete(cardId);
        return next;
      });
    }
  };

  const stop = async () => {
    if (!onSkip) return;
    setStopping(true);
    setSkipError(null);
    try {
      await onSkip([]);
    } catch (e) {
      setSkipError(e instanceof Error ? e.message : "Couldn't stop identifying");
    } finally {
      setStopping(false);
      setConfirmStop(false);
    }
  };

  let hint = "Safe to close this tab — identification continues on the server.";
  if (info.desktop) hint = "Keeps running while Card Lister is open — finished cards appear below as they're ready.";
  if (stopped) {
    hint = `${remaining} ${remaining === 1 ? "scan" : "scans"} never made it through — ready to pick up where it left off.`;
  }

  return (
    <div className="card-panel mb-6">
      <div className="mb-1.5 flex items-center justify-between gap-3">
        <p className="flex items-center gap-2 text-sm font-medium text-content-secondary">
          {stopped ? (
            <AlertTriangle size={14} className="text-red-500" />
          ) : (
            <Loader2 size={14} className="animate-spin text-accent" />
          )}
          {stopped ? "Identification stopped" : "Identifying cards..."}
        </p>
        <div className="flex items-center gap-3 text-xs tabular-nums text-content-muted">
          {(progress?.errored ?? 0) > 0 && <span className="text-red-500">{progress?.errored} failed</span>}
          <span>
            {done} / {total}
          </span>
        </div>
      </div>

      <div className="h-2 overflow-hidden rounded-full bg-accent-tint">
        <div
          className={`h-full rounded-full transition-all duration-300 ${
            stopped ? "bg-red-500/60" : "bg-gradient-to-r from-accent to-accent-secondary"
          }`}
          style={{ width: `${percent}%` }}
        />
      </div>

      <div className="mt-2 flex flex-wrap items-center justify-between gap-3">
        <p className="min-w-0 flex-1 text-xs text-content-faint">{hint}</p>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {onSkip && pendingCards.length > 0 && !confirmStop && (
            <button
              type="button"
              onClick={() => setConfirmStop(true)}
              className="btn-ghost flex items-center gap-1.5 text-xs"
            >
              <Square size={12} />
              {stopped ? "Discard unfinished" : "Stop identifying"}
            </button>
          )}
          {confirmStop && (
            <>
              <span className="text-xs text-content-secondary">
                Drop {pendingCards.length} unfinished {pendingCards.length === 1 ? "scan" : "scans"}? Finished cards
                stay.
              </span>
              <button
                type="button"
                onClick={() => void stop()}
                disabled={stopping}
                className="btn-secondary text-xs text-red-500 disabled:opacity-50"
              >
                {stopping ? "Stopping..." : "Drop them"}
              </button>
              <button type="button" onClick={() => setConfirmStop(false)} className="btn-ghost text-xs">
                Keep going
              </button>
            </>
          )}
          {stopped && onResume && !confirmStop && (
            <button
              type="button"
              onClick={onResume}
              disabled={isResuming}
              className="btn-secondary flex items-center gap-1.5 text-xs disabled:cursor-not-allowed disabled:opacity-50"
            >
              <RotateCw size={13} className={isResuming ? "animate-spin" : undefined} />
              {isResuming ? "Queued..." : "Resume identification"}
            </button>
          )}
        </div>
      </div>

      {skipError && <p className="mt-2 text-xs text-red-500">{skipError}</p>}

      {ordered.length > 0 && (
        <div className="mt-4 grid grid-cols-4 gap-2 sm:grid-cols-8 lg:grid-cols-12">
          {ordered.map((card) => {
            const name = scanFileName(card.preview);
            const location = card.storage ? formatLocation(card.storage.locationLabel, card.storage.position) : null;
            const isSkipping = skipping.has(card.id);
            return (
              <div
                key={card.id}
                className="group relative aspect-[5/7] overflow-hidden rounded-md bg-elevated"
                title={[name, location].filter(Boolean).join(" · ") || undefined}
              >
                {card.preview && (
                  <img
                    src={card.preview}
                    alt=""
                    loading="lazy"
                    className={`h-full w-full animate-pulse object-cover ${isSkipping ? "opacity-10" : "opacity-40"}`}
                  />
                )}
                {onSkip && (
                  <button
                    type="button"
                    onClick={() => void skip(card.id)}
                    disabled={isSkipping}
                    aria-label={`Skip ${name ?? "this scan"}`}
                    title="Skip this scan"
                    className="absolute right-1 top-1 flex h-6 w-6 items-center justify-center rounded-full bg-surface/90 text-content-secondary shadow ring-1 ring-overlay/10 transition-colors hover:text-red-500 disabled:opacity-50"
                  >
                    <X size={13} />
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
