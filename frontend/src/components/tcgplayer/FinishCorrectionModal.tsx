import { getTcgplayerAvailableFinishes, reassignTcgplayerFinish } from "@/lib/api";
import type { TcgplayerInventoryListing } from "@/types";
import { Loader2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

interface FinishCorrectionModalProps {
  selectedIds: number[];
  listings: TcgplayerInventoryListing[];
  onClose: () => void;
  onComplete: (correctionCsv: string, updated: number, skippedSame: number) => void;
}

export default function FinishCorrectionModal({
  selectedIds,
  listings,
  onClose,
  onComplete,
}: FinishCorrectionModalProps) {
  const [finishes, setFinishes] = useState<string[]>([]);
  const [selectedFinish, setSelectedFinish] = useState("");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const selectedIdSet = useMemo(() => new Set(selectedIds), [selectedIds]);

  const sampleListing = useMemo(() => {
    for (const listing of listings) {
      if (listing.locations.some((l) => selectedIdSet.has(l.id))) {
        return listing;
      }
    }
    return null;
  }, [listings, selectedIdSet]);

  useEffect(() => {
    if (!sampleListing) return;
    getTcgplayerAvailableFinishes(sampleListing.set_name, sampleListing.card_number, sampleListing.condition)
      .then((res) => {
        const current = sampleListing.finish;
        const others = res.finishes.filter((f) => f !== current);
        setFinishes(others);
        if (others.length > 0) setSelectedFinish(others[0]);
        setLoading(false);
      })
      .catch(() => {
        setError("Failed to load available finishes");
        setLoading(false);
      });
  }, [sampleListing]);

  const handleSubmit = async () => {
    if (!selectedFinish) return;
    setSubmitting(true);
    setError("");
    try {
      const result = await reassignTcgplayerFinish(selectedIds, selectedFinish);
      onComplete(result.correction_csv, result.updated, result.skipped_same_finish);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Reassignment failed");
      setSubmitting(false);
    }
  };

  const noOptions = !loading && finishes.length === 0;
  const submitDisabled = submitting || !selectedFinish || noOptions;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50" onClick={onClose}>
      <div
        className="w-full max-w-md rounded-xl border border-overlay/[0.08] bg-surface p-6 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <h3 className="mb-4 text-lg font-semibold text-content-primary">Change Finish</h3>
        <p className="mb-4 text-sm text-content-secondary">
          {selectedIds.length} location(s) selected
          {sampleListing && (
            <>
              {" "}
              &mdash; currently <span className="font-medium text-content-primary">{sampleListing.finish}</span>
            </>
          )}
        </p>

        {loading && (
          <div className="flex justify-center py-4">
            <Loader2 className="animate-spin text-content-muted" size={20} />
          </div>
        )}

        {noOptions && (
          <p className="mb-4 text-sm text-red-400">No other finish options found in the SKU catalog for this card.</p>
        )}

        {!loading && finishes.length > 0 && (
          <div className="mb-4">
            <label className="mb-1 block text-xs text-content-muted">New Finish</label>
            <select
              value={selectedFinish}
              onChange={(e) => setSelectedFinish(e.target.value)}
              className="w-full rounded-lg border border-overlay/[0.08] bg-elevated px-3 py-2 text-sm text-content-primary focus:border-purple-500/40 focus:outline-none"
            >
              {finishes.map((f) => (
                <option key={f} value={f}>
                  {f}
                </option>
              ))}
            </select>
          </div>
        )}

        {error && <p className="mb-4 text-sm text-red-400">{error}</p>}

        <div className="flex justify-end gap-3">
          <button
            onClick={onClose}
            className="rounded-lg px-4 py-2 text-sm text-content-muted transition-colors hover:text-content-primary"
          >
            Cancel
          </button>
          <button
            onClick={handleSubmit}
            disabled={submitDisabled}
            className="rounded-lg bg-purple-500/20 px-4 py-2 text-sm font-medium text-purple-400 transition-colors hover:bg-purple-500/30 disabled:opacity-50"
          >
            {submitting ? "Reassigning..." : "Reassign Finish"}
          </button>
        </div>
      </div>
    </div>
  );
}
