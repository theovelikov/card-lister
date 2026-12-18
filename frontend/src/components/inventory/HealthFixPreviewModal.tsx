import type { HealthFixPreview } from "@/types";
import { AlertTriangle, ShieldCheck } from "lucide-react";

interface HealthFixPreviewModalProps {
  previews: HealthFixPreview[];
  applying: boolean;
  onApply: () => void;
  onCancel: () => void;
}

function ScoreDelta({ before, after }: { before: number; after: number }) {
  const delta = after - before;
  if (delta <= 0) {
    return (
      <span className="text-[10px] text-content-faint">
        Score {before} → {after}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 text-[10px] text-content-faint">
      Score {before} →
      <span className="rounded-full bg-emerald-500/15 px-1.5 py-0.5 font-medium text-emerald-500">
        {after} (+{delta})
      </span>
    </span>
  );
}

export function HealthFixPreviewModal({ previews, applying, onApply, onCancel }: HealthFixPreviewModalProps) {
  const applicable = previews.filter((p) => !p.error && (p.title_after || Object.keys(p.specifics_to_add).length > 0));
  const titleChanges = applicable.filter((p) => p.title_after).length;
  const specificsChanges = applicable.filter((p) => Object.keys(p.specifics_to_add).length > 0).length;
  const skipped = previews.length - applicable.length;

  // Applicable changes first, untouched/error rows last.
  const ordered = [...previews].sort((a, b) => {
    const aOk = !a.error && (a.title_after || Object.keys(a.specifics_to_add).length > 0) ? 0 : 1;
    const bOk = !b.error && (b.title_after || Object.keys(b.specifics_to_add).length > 0) ? 0 : 1;
    return aOk - bOk;
  });

  const applyLabel = applying
    ? "Applying..."
    : `Apply ${applicable.length} Change${applicable.length === 1 ? "" : "s"}`;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm">
      <div className="flex max-h-[80vh] w-full max-w-2xl flex-col rounded-xl border border-border bg-surface shadow-dropdown">
        <div className="border-b border-border p-6">
          <h3 className="text-content text-lg font-semibold">Preview Optimizations</h3>
          <p className="mt-1 text-sm text-content-muted">
            {titleChanges} title{titleChanges === 1 ? "" : "s"} · {specificsChanges} specifics
            {skipped > 0 && ` · ${skipped} unchanged`} — review before applying to eBay.
          </p>
        </div>

        <div className="flex-1 space-y-4 overflow-auto p-6">
          {ordered.map((p) => {
            const specifics = Object.entries(p.specifics_to_add);
            const hasChange = !p.error && (p.title_after || specifics.length > 0);
            return (
              <div
                key={p.item_id}
                className={`rounded-lg border p-4 ${hasChange ? "border-border" : "border-border/50 bg-inset/40"}`}
              >
                {p.error ? (
                  <div className="flex items-center gap-2 text-sm text-orange-500">
                    <AlertTriangle size={14} />
                    {p.error}
                  </div>
                ) : (
                  <>
                    {p.title_after ? (
                      <div className="mb-2">
                        <p className="text-[10px] font-medium uppercase tracking-wider text-content-muted">Title</p>
                        <p className="mt-1 text-xs text-red-400 line-through">{p.title_before}</p>
                        <p className="mt-0.5 text-xs text-emerald-500">{p.title_after}</p>
                      </div>
                    ) : (
                      <p className="mb-2 text-xs text-content-faint">Title unchanged — only item specifics added.</p>
                    )}

                    {specifics.length > 0 && (
                      <div>
                        <p className="text-[10px] font-medium uppercase tracking-wider text-content-muted">
                          Add Specifics
                        </p>
                        <div className="mt-1 flex flex-wrap gap-1.5">
                          {specifics.map(([k, v]) => (
                            <span
                              key={k}
                              className="inline-block rounded bg-emerald-500/10 px-2 py-0.5 text-[10px] text-emerald-500"
                            >
                              +{k}: {v}
                            </span>
                          ))}
                        </div>
                      </div>
                    )}

                    {p.notes && p.notes.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {p.notes.map((note) => (
                          <span
                            key={note}
                            className="inline-flex items-center gap-1 rounded bg-elevated px-2 py-0.5 text-[10px] text-content-tertiary"
                          >
                            <ShieldCheck size={9} className="shrink-0 text-emerald-500/70" />
                            {note}
                          </span>
                        ))}
                      </div>
                    )}

                    <div className="mt-2">
                      <ScoreDelta before={p.score_before} after={p.score_after} />
                    </div>
                  </>
                )}
              </div>
            );
          })}
        </div>

        <div className="flex justify-end gap-3 border-t border-border p-6">
          <button
            onClick={onCancel}
            className="text-content hover:bg-surface-hover rounded-lg border border-border px-4 py-2 text-sm font-medium transition-colors"
          >
            Cancel
          </button>
          <button
            onClick={onApply}
            disabled={applying || applicable.length === 0}
            className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white shadow-md shadow-accent/25 transition-colors hover:bg-accent-hover disabled:opacity-60"
          >
            {applyLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
