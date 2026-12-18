import { Modal } from "@/components/ui/Modal";
import ModelTrainingPanel from "@/components/watcher/ModelTrainingPanel";
import type { Action } from "@/hooks/useAppState";
import { useRetrainJobs } from "@/hooks/useRetrainJobs";
import { useSessionNeighbors } from "@/hooks/useSessionNeighbors";
import { Brain, ChevronLeft, ChevronRight, Loader2, Pencil, X } from "lucide-react";
import { useRef, useState } from "react";

interface ReviewPageHeaderProps {
  activeSessionId: string | null;
  activeSessionName: string | null;
  identifiedCount: number;
  needsReviewCount: number;
  cardBackCount: number;
  wearCount: number;
  cards: { id: string; sessionId: string }[];
  dispatch: React.Dispatch<Action>;
  onNavigateSession: (sessionId: string) => void;
}

export function ReviewPageHeader({
  activeSessionId,
  activeSessionName,
  identifiedCount,
  needsReviewCount,
  cardBackCount,
  wearCount,
  cards,
  dispatch,
  onNavigateSession,
}: ReviewPageHeaderProps) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [showTraining, setShowTraining] = useState(false);
  const cancelledRef = useRef(false);
  const retrainJobs = useRetrainJobs();

  // Live retrain progress for the header button, so training stays visible
  // after the modal is closed. Averages when both models train at once.
  const runningJobs = retrainJobs
    ? [retrainJobs.condition, retrainJobs.finish].filter((j) => j.status === "running")
    : [];
  const trainingPct =
    runningJobs.length > 0
      ? Math.round((runningJobs.reduce((sum, j) => sum + j.progress, 0) / runningJobs.length) * 100)
      : null;

  const { prevId, nextId } = useSessionNeighbors(activeSessionId);

  const startEditing = () => {
    setDraft(activeSessionName || "");
    setEditing(true);
  };

  const commit = () => {
    setEditing(false);
    if (cancelledRef.current) {
      cancelledRef.current = false;
      return;
    }
    const trimmed = draft.trim();
    if (!trimmed || !activeSessionId) return;
    dispatch({ type: "RENAME_SESSION", sessionId: activeSessionId, name: trimmed });
    const uploadSessionIds = new Set(cards.map((c) => c.sessionId));
    for (const usId of uploadSessionIds) {
      dispatch({ type: "RENAME_SESSION", sessionId: usId, name: trimmed });
    }
  };

  return (
    <div className="mb-4">
      <div className="flex items-center gap-2">
        <button
          onClick={() => prevId && onNavigateSession(prevId)}
          disabled={!prevId}
          className="rounded p-2 text-content-muted transition-colors hover:bg-elevated/60 hover:text-content-primary disabled:pointer-events-none disabled:opacity-20"
          title="Previous session"
        >
          <ChevronLeft size={20} />
        </button>

        {editing ? (
          <input
            type="text"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => {
              if (e.key === "Enter") e.currentTarget.blur();
              if (e.key === "Escape") {
                cancelledRef.current = true;
                setEditing(false);
              }
            }}
            className="input-field h-10 w-full max-w-96 text-2xl font-semibold"
            autoFocus
          />
        ) : (
          <div className="group/title flex cursor-text items-center gap-2" onClick={startEditing}>
            <h1 className="text-2xl font-bold text-content-primary">{activeSessionName || "Review Cards"}</h1>
            <Pencil
              size={14}
              className="text-content-faint transition-opacity md:opacity-0 md:group-hover/title:opacity-100"
            />
          </div>
        )}

        <button
          onClick={() => nextId && onNavigateSession(nextId)}
          disabled={!nextId}
          className="rounded p-2 text-content-muted transition-colors hover:bg-elevated/60 hover:text-content-primary disabled:pointer-events-none disabled:opacity-20"
          title="Next session"
        >
          <ChevronRight size={20} />
        </button>

        <button
          onClick={() => setShowTraining(true)}
          className="ml-auto inline-flex items-center gap-1.5 rounded-md border border-border bg-surface px-2.5 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated/60 hover:text-content-primary"
          title="Retrain the scan suggesters from your condition/finish grades"
        >
          {trainingPct != null ? (
            <>
              <Loader2 size={14} className="animate-spin text-emerald-400" />
              <span className="text-emerald-400">Training {trainingPct}%</span>
            </>
          ) : (
            <>
              <Brain size={14} />
              Train models
            </>
          )}
        </button>
      </div>

      {showTraining && (
        <Modal
          onClose={() => setShowTraining(false)}
          closeOnEscape
          panelClassName="max-h-[85dvh] w-full max-w-lg overflow-auto rounded-xl border border-border bg-surface p-5 shadow-xl"
        >
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-base font-semibold text-content-primary">Train scan models</h2>
            <button
              onClick={() => setShowTraining(false)}
              className="rounded p-1 text-content-muted transition-colors hover:bg-elevated/60 hover:text-content-primary"
              aria-label="Close"
            >
              <X size={16} />
            </button>
          </div>
          <ModelTrainingPanel />
        </Modal>
      )}
      <p className="mt-1 text-sm text-content-muted">
        {identifiedCount} cards identified
        {needsReviewCount > 0 && (
          <span className="ml-2 text-yellow-600 dark:text-yellow-400">({needsReviewCount} set mismatch)</span>
        )}
        {cardBackCount > 0 && (
          <span className="ml-2 text-orange-600 dark:text-orange-400">({cardBackCount} scanned back-side up)</span>
        )}
        {wearCount > 0 && <span className="ml-2 text-amber-600 dark:text-amber-400">({wearCount} with wear)</span>}
      </p>
    </div>
  );
}
