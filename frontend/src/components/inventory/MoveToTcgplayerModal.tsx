import { moveToTcgplayer } from "@/lib/api";
import type { MoveToTcgplayerResult } from "@/lib/api/channel-moves";
import { downloadCsv } from "@/lib/download";
import type { InventoryListing } from "@/types";
import { AlertTriangle, ArrowRight, Download, Loader2, X } from "lucide-react";
import { useMemo, useState } from "react";

interface MoveToTcgplayerModalProps {
  selectedLocationIds: Set<number>;
  listings: InventoryListing[];
  onClose: () => void;
  onComplete: () => void;
}

export function MoveToTcgplayerModal({
  selectedLocationIds,
  listings,
  onClose,
  onComplete,
}: MoveToTcgplayerModalProps) {
  const [moving, setMoving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<MoveToTcgplayerResult | null>(null);

  const selectedSlots = useMemo(() => {
    const slots: string[] = [];
    for (const listing of listings) {
      for (const loc of listing.locations) {
        if (selectedLocationIds.has(loc.id)) slots.push(loc.storage_location);
      }
    }
    return slots;
  }, [listings, selectedLocationIds]);

  const handleMove = async () => {
    setMoving(true);
    setError(null);
    try {
      const res = await moveToTcgplayer([...selectedLocationIds]);
      setResult(res);
      if (res.add_csv) downloadCsv(res.add_csv, "tcgplayer_add.csv");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Move failed");
    } finally {
      setMoving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm" onClick={onClose}>
      <div
        className="flex max-h-[85dvh] w-full max-w-lg flex-col rounded-xl border border-border bg-surface shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-border px-5 py-4">
          <h3 className="text-base font-semibold text-content-primary">
            Move {selectedLocationIds.size} card{selectedLocationIds.size !== 1 ? "s" : ""} to TCGplayer
          </h3>
          <button onClick={onClose} className="rounded p-1 text-content-muted hover:text-content-secondary">
            <X size={16} />
          </button>
        </div>

        {!result ? (
          <>
            <div className="border-b border-border bg-elevated/50 px-5 py-3">
              <p className="mb-1.5 text-xs font-medium text-content-muted">Moving from eBay:</p>
              <div className="flex max-h-28 flex-wrap gap-1.5 overflow-y-auto">
                {selectedSlots.map((slot, i) => (
                  <span
                    key={`${slot}-${i}`}
                    className="inline-flex items-center gap-1 rounded-md bg-accent/10 px-2 py-0.5 text-[11px] font-medium text-accent"
                  >
                    {slot}
                  </span>
                ))}
              </div>
            </div>
            <div className="px-5 py-3 text-sm text-content-secondary">
              This reduces (or ends) the eBay listing immediately and adds these cards to your local TCGplayer
              inventory. You&apos;ll get an &quot;Add to Quantity&quot; CSV to upload to the TCGplayer Seller Portal.
            </div>
            {error && (
              <div className="border-t border-red-500/20 bg-red-500/10 px-5 py-2">
                <p className="text-xs text-red-400">{error}</p>
              </div>
            )}
            <div className="flex items-center justify-end gap-2 border-t border-border px-5 py-3">
              <button
                onClick={onClose}
                className="rounded-lg px-4 py-2 text-sm font-medium text-content-secondary hover:bg-elevated"
              >
                Cancel
              </button>
              <button
                onClick={handleMove}
                disabled={moving}
                className="inline-flex items-center gap-1.5 rounded-lg bg-purple-600 px-4 py-2 text-sm font-medium text-white hover:bg-purple-700 disabled:opacity-50"
              >
                {moving ? <Loader2 size={14} className="animate-spin" /> : <ArrowRight size={14} />}
                {moving ? "Moving..." : "Move to TCGplayer"}
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-5 py-4">
              <p className="text-sm text-content-primary">
                Moved <span className="font-semibold text-green-500">{result.moved}</span> card
                {result.moved !== 1 ? "s" : ""} to TCGplayer.
              </p>
              {result.add_csv && (
                <button
                  onClick={() => downloadCsv(result.add_csv, "tcgplayer_add.csv")}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-green-500/10 px-3 py-1.5 text-xs font-medium text-green-400 hover:bg-green-500/20"
                >
                  <Download size={12} />
                  Download Add CSV
                </button>
              )}
              <p className="text-xs text-content-muted">
                Upload this CSV to the TCGplayer Seller Portal to make these cards live there.
              </p>
              {result.unmatched.length > 0 && (
                <div className="rounded-lg border border-yellow-500/20 bg-yellow-500/5 px-3 py-2">
                  <div className="mb-1 flex items-center gap-1.5 text-xs font-medium text-yellow-500">
                    <AlertTriangle size={12} />
                    {result.unmatched.length} card{result.unmatched.length !== 1 ? "s" : ""} had no TCGplayer SKU and
                    were not moved
                  </div>
                  <ul className="ml-5 list-disc text-[11px] text-content-muted">
                    {result.unmatched.map((u, i) => (
                      <li key={i}>
                        {u.card_name} #{u.card_number} ({u.condition} {u.finish})
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
            <div className="flex items-center justify-end border-t border-border px-5 py-3">
              <button
                onClick={onComplete}
                className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white hover:opacity-90"
              >
                Done
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
