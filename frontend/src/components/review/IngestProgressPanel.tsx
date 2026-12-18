import type { CardEntry, SessionProgress } from "@/types";
import { formatLocation } from "@/types";
import { AlertTriangle, Loader2, RotateCw } from "lucide-react";
import { useMemo } from "react";

interface IngestProgressPanelProps {
  progress: SessionProgress | null;
  pendingCards: CardEntry[];
  /** Whether the server job is actually running right now. */
  isIngesting: boolean;
  onResume?: () => void;
  isResuming?: boolean;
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
}: IngestProgressPanelProps) {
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

  return (
    <div className="card-panel mb-6">
      <div className="mb-1.5 flex items-center justify-between gap-3">
        <p className="flex items-center gap-2 text-sm font-medium text-content-secondary">
          {stopped ? (
            <AlertTriangle size={14} className="text-red-500" />
          ) : (
            <Loader2 size={14} className="animate-spin text-accent" />
          )}
          {stopped ? "Identification stopped" : "Identifying on the server..."}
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

      <div className="mt-2 flex items-center justify-between gap-3">
        <p className="text-xs text-content-faint">
          {stopped
            ? `${remaining} ${remaining === 1 ? "scan" : "scans"} never made it through — still on the server, ready to pick up where the job left off.`
            : "Safe to close this tab — identification continues on the server."}
        </p>
        {stopped && onResume && (
          <button
            type="button"
            onClick={onResume}
            disabled={isResuming}
            className="btn-secondary flex shrink-0 items-center gap-1.5 text-xs disabled:cursor-not-allowed disabled:opacity-50"
          >
            <RotateCw size={13} className={isResuming ? "animate-spin" : undefined} />
            {isResuming ? "Queued..." : "Resume identification"}
          </button>
        )}
      </div>

      {ordered.length > 0 && (
        <div className="mt-4 grid grid-cols-4 gap-2 sm:grid-cols-8 lg:grid-cols-12">
          {ordered.map((card) => (
            <div
              key={card.id}
              className="relative aspect-[5/7] animate-pulse overflow-hidden rounded-md bg-elevated"
              title={card.storage ? formatLocation(card.storage.locationLabel, card.storage.position) : undefined}
            >
              {card.preview && (
                <img src={card.preview} alt="" loading="lazy" className="h-full w-full object-cover opacity-40" />
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
