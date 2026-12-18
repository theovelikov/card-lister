import { ZoomThumb } from "@/components/review/ZoomThumb";
import { initiateMoveToEbay, uploadListingImages } from "@/lib/api";
import type { InitiateMoveToEbayResult } from "@/lib/api/channel-moves";
import { downloadCsv } from "@/lib/download";
import type { TcgplayerInventoryListing } from "@/types";
import { ArrowRight, Check, Download, ImagePlus, Loader2, ScanLine, X } from "lucide-react";
import { useMemo, useState } from "react";

interface MoveToEbayModalProps {
  selectedLocationIds: Set<number>;
  listings: TcgplayerInventoryListing[];
  onClose: () => void;
  onComplete: () => void;
}

interface SelectedCard {
  id: number;
  storage_location: string;
  card_name: string;
  card_number: string;
  condition: string;
  finish: string;
  has_scan: boolean;
}

export function MoveToEbayModal({ selectedLocationIds, listings, onClose, onComplete }: MoveToEbayModalProps) {
  // images keyed by storage_location (the stable slot id used across channels)
  const [images, setImages] = useState<Record<string, string[]>>({});
  const [uploading, setUploading] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<InitiateMoveToEbayResult | null>(null);

  const selectedCards = useMemo(() => {
    const cards: SelectedCard[] = [];
    for (const listing of listings) {
      for (const loc of listing.locations) {
        if (selectedLocationIds.has(loc.id)) {
          cards.push({
            id: loc.id,
            storage_location: loc.storage_location,
            card_name: listing.card_name,
            card_number: listing.card_number,
            condition: listing.condition,
            finish: listing.finish,
            has_scan: Boolean(loc.has_scan),
          });
        }
      }
    }
    return cards;
  }, [listings, selectedLocationIds]);

  // A card is ready if the user uploaded a photo OR it already has a session
  // scan (the backend falls back to the scan at publish time).
  const allHaveImages = selectedCards.every((c) => (images[c.storage_location]?.length ?? 0) > 0 || c.has_scan);

  const handleUpload = async (storageLocation: string, files: FileList | null) => {
    if (!files || files.length === 0) return;
    setUploading(storageLocation);
    setError(null);
    try {
      const { urls } = await uploadListingImages([...files]);
      setImages((prev) => ({ ...prev, [storageLocation]: urls }));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Image upload failed");
    } finally {
      setUploading(null);
    }
  };

  const handleInitiate = async () => {
    setSubmitting(true);
    setError(null);
    try {
      const res = await initiateMoveToEbay([...selectedLocationIds], images);
      setResult(res);
      if (res.removal_csv) downloadCsv(res.removal_csv, "tcgplayer_removal.csv");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Move failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm" onClick={onClose}>
      <div
        className="flex max-h-[85dvh] w-full max-w-xl flex-col rounded-xl border border-border bg-surface shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-border px-5 py-4">
          <h3 className="text-base font-semibold text-content-primary">
            Move {selectedLocationIds.size} card{selectedLocationIds.size !== 1 ? "s" : ""} to eBay
          </h3>
          <button onClick={onClose} className="rounded p-1 text-content-muted hover:text-content-secondary">
            <X size={16} />
          </button>
        </div>

        {!result ? (
          <>
            <div className="px-5 py-3 text-sm text-content-secondary">
              Each card uses its original scan photo automatically — upload to override or to add one for a card with no
              scan. Prices are computed automatically. Nothing is listed on eBay yet — you&apos;ll get a removal CSV to
              upload to TCGplayer, then confirm to publish.
            </div>
            <div className="min-h-0 flex-1 space-y-1 overflow-y-auto px-3 py-2">
              {selectedCards.map((c) => {
                const imgs = images[c.storage_location] ?? [];
                const hasUploaded = imgs.length > 0;
                const thumbSrc = hasUploaded
                  ? imgs[0]
                  : c.has_scan
                    ? `/api/inventory/scan-preview?location=${encodeURIComponent(c.storage_location)}`
                    : undefined;
                return (
                  <div key={c.id} className="flex items-center gap-3 rounded-lg px-2 py-2 hover:bg-elevated/50">
                    {thumbSrc ? (
                      <ZoomThumb src={thumbSrc} alt={`${c.card_name} at ${c.storage_location}`} sizeClass="h-12 w-9" />
                    ) : (
                      <div className="h-12 w-9 flex-shrink-0 rounded border border-dashed border-border-input" />
                    )}
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm text-content-primary">
                        {c.card_name} <span className="text-content-faint">#{c.card_number}</span>
                      </p>
                      <p className="font-mono text-[11px] text-content-faint">
                        {c.storage_location} &middot; {c.condition} {c.finish}
                      </p>
                    </div>
                    {hasUploaded ? (
                      <span className="inline-flex items-center gap-1 text-[11px] font-medium text-green-500">
                        <Check size={12} />
                        {imgs.length} photo{imgs.length !== 1 ? "s" : ""}
                      </span>
                    ) : c.has_scan ? (
                      <span className="inline-flex items-center gap-1 text-[11px] font-medium text-green-500">
                        <ScanLine size={12} />
                        Scan photo
                      </span>
                    ) : (
                      <span className="text-[11px] text-yellow-500">No photo</span>
                    )}
                    <label className="inline-flex cursor-pointer items-center gap-1 rounded-md bg-elevated px-2.5 py-1 text-[11px] font-medium text-content-secondary hover:bg-elevated/70">
                      {uploading === c.storage_location ? (
                        <Loader2 size={12} className="animate-spin" />
                      ) : (
                        <ImagePlus size={12} />
                      )}
                      {hasUploaded || c.has_scan ? "Replace" : "Upload"}
                      <input
                        type="file"
                        accept="image/*"
                        multiple
                        className="hidden"
                        onChange={(e) => handleUpload(c.storage_location, e.target.files)}
                      />
                    </label>
                  </div>
                );
              })}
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
                onClick={handleInitiate}
                disabled={submitting || !allHaveImages}
                title={allHaveImages ? "" : "Upload a photo for every card without a scan first"}
                className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
                style={{ backgroundColor: "#0064D2" }}
              >
                {submitting ? <Loader2 size={14} className="animate-spin" /> : <ArrowRight size={14} />}
                {submitting ? "Staging..." : "Stage move"}
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-5 py-4">
              <p className="text-sm text-content-primary">
                Staged <span className="font-semibold text-blue-400">{result.staged}</span> card
                {result.staged !== 1 ? "s" : ""}. These are not on eBay yet.
              </p>
              <ol className="ml-4 list-decimal space-y-1 text-xs text-content-secondary">
                <li>Download the removal CSV and upload it to the TCGplayer Seller Portal.</li>
                <li>
                  Once removed from TCGplayer, open <span className="font-medium">Pending Moves</span> and click Confirm
                  — that publishes the cards to eBay.
                </li>
              </ol>
              {result.removal_csv && (
                <button
                  onClick={() => downloadCsv(result.removal_csv, "tcgplayer_removal.csv")}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-green-500/10 px-3 py-1.5 text-xs font-medium text-green-400 hover:bg-green-500/20"
                >
                  <Download size={12} />
                  Download Removal CSV
                </button>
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
