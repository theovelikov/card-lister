import { AlertTriangle, Check, Upload, X } from "lucide-react";
import { useEffect, useState } from "react";

interface PublishProgress {
  total: number;
  completed: number;
  errors: number;
  skippedDuplicates?: number;
  currentCard: string | null;
}

export function PublishProgressToast({
  progress,
  isPublishing,
  onDismiss,
}: {
  progress: PublishProgress;
  isPublishing: boolean;
  onDismiss: () => void;
}) {
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    requestAnimationFrame(() => setVisible(true));
  }, []);

  const processed = progress.completed + progress.errors;
  const pct = progress.total > 0 ? (processed / progress.total) * 100 : 0;
  const done = !isPublishing && processed >= progress.total;

  // Build the segment blocks — each card gets a tiny block
  const maxBlocks = Math.min(progress.total, 60);
  const blockScale = progress.total / maxBlocks;

  return (
    <div
      className={`fixed bottom-[max(1.25rem,env(safe-area-inset-bottom))] right-5 z-50 w-80 transition-all duration-300 ease-out ${
        visible ? "translate-y-0 opacity-100" : "translate-y-4 opacity-0"
      }`}
    >
      <div className="overflow-hidden rounded-xl border border-overlay/[0.08] bg-[rgb(var(--color-bg-surface))] shadow-2xl shadow-black/40">
        {/* Top accent bar */}
        <div className="h-0.5 bg-gradient-to-r from-[#0064D2] via-[#0064D2] to-[rgb(var(--color-accent-secondary))]" />

        <div className="px-4 pb-2 pt-3">
          {/* Header row */}
          <div className="mb-2 flex items-center justify-between">
            <div className="flex items-center gap-2">
              {done ? (
                progress.errors > 0 || (progress.skippedDuplicates ?? 0) > 0 ? (
                  <div className="flex h-5 w-5 items-center justify-center rounded-full bg-yellow-500/15">
                    <AlertTriangle size={11} className="text-yellow-500" />
                  </div>
                ) : (
                  <div className="flex h-5 w-5 items-center justify-center rounded-full bg-green-500/15">
                    <Check size={11} className="text-green-500" />
                  </div>
                )
              ) : (
                <div className="flex h-5 w-5 items-center justify-center rounded-full bg-[#0064D2]/15">
                  <Upload size={11} className="animate-pulse text-[#0064D2]" />
                </div>
              )}
              <span className="text-xs font-semibold tracking-tight text-[rgb(var(--color-text-primary))]">
                {done ? "Upload Complete" : "Publishing to eBay"}
              </span>
            </div>
            {done && (
              <button
                onClick={onDismiss}
                className="rounded p-0.5 text-[rgb(var(--color-text-muted))] transition-colors hover:bg-overlay/[0.04] hover:text-[rgb(var(--color-text-secondary))]"
              >
                <X size={12} />
              </button>
            )}
          </div>

          {/* Segmented progress blocks */}
          <div className="mb-2 flex h-2 gap-[2px]">
            {Array.from({ length: maxBlocks }, (_, i) => {
              const cardIndex = Math.floor(i * blockScale);
              const isProcessed = cardIndex < processed;
              const successCount = progress.completed;
              const isErrorBlock = isProcessed && cardIndex >= successCount;

              return (
                <div
                  key={i}
                  className="flex-1 rounded-[2px] transition-all duration-300"
                  style={{
                    backgroundColor: isProcessed
                      ? isErrorBlock
                        ? "rgb(239 68 68 / 0.7)" // red for errors
                        : "rgb(0 100 210 / 0.85)" // eBay blue for success
                      : "rgb(var(--color-bg-elevated))",
                    transitionDelay: isProcessed ? `${(i % 20) * 20}ms` : "0ms",
                  }}
                />
              );
            })}
          </div>

          {/* Stats row */}
          <div className="flex items-baseline justify-between">
            <div className="flex items-baseline gap-1.5">
              <span className="font-mono text-sm font-bold tabular-nums text-[rgb(var(--color-text-primary))]">
                {progress.completed}
              </span>
              <span className="text-[10px] text-[rgb(var(--color-text-muted))]">/</span>
              <span className="font-mono text-[10px] tabular-nums text-[rgb(var(--color-text-muted))]">
                {progress.total}
              </span>
              <span className="text-[10px] text-[rgb(var(--color-text-muted))]">published</span>
              {progress.errors > 0 && (
                <>
                  <span className="text-[10px] text-[rgb(var(--color-text-faint))]">&middot;</span>
                  <span className="font-mono text-[10px] tabular-nums text-red-400">{progress.errors} failed</span>
                </>
              )}
              {(progress.skippedDuplicates ?? 0) > 0 && (
                <>
                  <span className="text-[10px] text-[rgb(var(--color-text-faint))]">&middot;</span>
                  <span className="font-mono text-[10px] tabular-nums text-yellow-400">
                    {progress.skippedDuplicates} already published
                  </span>
                </>
              )}
            </div>
            <span className="font-mono text-[10px] tabular-nums text-[rgb(var(--color-text-muted))]">
              {Math.round(pct)}%
            </span>
          </div>

          {/* Current card name */}
          {!done && progress.currentCard && (
            <p className="mt-1 truncate text-[10px] text-[rgb(var(--color-text-muted))]">{progress.currentCard}</p>
          )}
        </div>
      </div>
    </div>
  );
}
