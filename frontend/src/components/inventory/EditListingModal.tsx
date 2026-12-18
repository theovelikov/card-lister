import { ZoomThumb } from "@/components/review/ZoomThumb";
import { uploadListingImages } from "@/lib/api/inventory";
import { convertHeicToJpeg, isHeicFile, resizeImageForUpload } from "@/lib/imageUtils";
import { Check, GripVertical, Loader2, Plus, Trash2, X } from "lucide-react";
import { useCallback, useRef, useState } from "react";

const MAX_IMAGES = 12;

export interface ListingUpdates {
  title?: string;
  price?: number;
  quantity?: number;
  condition?: string;
  picture_urls?: string[];
}

interface EditListingModalProps {
  editingItemId: string;
  editTitle: string;
  setEditTitle: (v: string) => void;
  editPrice: string;
  setEditPrice: (v: string) => void;
  editQuantity: string;
  setEditQuantity: (v: string) => void;
  editCondition: string;
  setEditCondition: (v: string) => void;
  saving: boolean;
  onSave: (imageUpdates?: { picture_urls: string[] }) => void;
  onCancel: () => void;
  onEndListing?: () => Promise<void>;
  ending?: boolean;
  initialImageUrls?: string[];
}

export function EditListingModal({
  editingItemId,
  editTitle,
  setEditTitle,
  editPrice,
  setEditPrice,
  editQuantity,
  setEditQuantity,
  editCondition,
  setEditCondition,
  saving,
  onSave,
  onCancel,
  onEndListing,
  ending = false,
  initialImageUrls,
}: EditListingModalProps) {
  const [confirmEnd, setConfirmEnd] = useState(false);
  const [imageUrls, setImageUrls] = useState<string[]>(initialImageUrls ?? []);
  const [pendingCount, setPendingCount] = useState(0);
  const [dragIdx, setDragIdx] = useState<number | null>(null);
  const [dropIdx, setDropIdx] = useState<number | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const imagesChanged = useCallback(() => {
    const orig = initialImageUrls ?? [];
    if (imageUrls.length !== orig.length) return true;
    return imageUrls.some((url, i) => url !== orig[i]);
  }, [imageUrls, initialImageUrls]);

  const handleSave = () => {
    if (imagesChanged()) {
      onSave({ picture_urls: imageUrls });
    } else {
      onSave();
    }
  };

  const handleAddImages = async (files: FileList | File[]) => {
    const fileArray = Array.from(files).filter((f) => f.type.startsWith("image/") || isHeicFile(f));
    const remaining = MAX_IMAGES - imageUrls.length - pendingCount;
    const toUpload = fileArray.slice(0, Math.max(0, remaining));
    if (toUpload.length === 0) return;

    setPendingCount((c) => c + toUpload.length);

    try {
      const processed = await Promise.all(
        toUpload.map(async (f) => {
          const converted = await convertHeicToJpeg(f);
          return resizeImageForUpload(converted);
        })
      );
      const result = await uploadListingImages(processed);
      setImageUrls((prev) => [...prev, ...result.urls]);
    } catch {
      // Upload failed — pendingCount will decrement, no URLs added
    } finally {
      setPendingCount((c) => c - toUpload.length);
    }
  };

  const removeImage = (idx: number) => {
    setImageUrls((prev) => prev.filter((_, i) => i !== idx));
  };

  const moveImage = (from: number, to: number) => {
    if (to < 0 || to >= imageUrls.length) return;
    setImageUrls((prev) => {
      const next = [...prev];
      const [item] = next.splice(from, 1);
      next.splice(to, 0, item);
      return next;
    });
  };

  const handleDragStart = (idx: number) => {
    setDragIdx(idx);
  };

  const handleDragOver = (e: React.DragEvent, idx: number) => {
    e.preventDefault();
    setDropIdx(idx);
  };

  const handleDrop = (e: React.DragEvent, idx: number) => {
    e.preventDefault();
    if (dragIdx !== null && dragIdx !== idx) {
      moveImage(dragIdx, idx);
    }
    setDragIdx(null);
    setDropIdx(null);
  };

  const handleDragEnd = () => {
    setDragIdx(null);
    setDropIdx(null);
  };

  const isUploading = pendingCount > 0;
  const totalSlots = imageUrls.length + pendingCount;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm"
      onClick={onCancel}
    >
      <div
        className="w-full max-w-lg rounded-xl border border-border bg-surface p-5 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-4 flex items-center justify-between">
          <h3 className="text-base font-semibold text-content-primary">Edit Listing</h3>
          <div className="flex items-center gap-2">
            <a
              href={`https://www.ebay.com/itm/${editingItemId}`}
              target="_blank"
              rel="noreferrer"
              className="font-mono text-[10px] text-content-faint transition-colors hover:text-accent"
            >
              {editingItemId}
            </a>
            <button
              onClick={onCancel}
              className="rounded p-1 text-content-muted transition-colors hover:text-content-secondary"
            >
              <X size={16} />
            </button>
          </div>
        </div>

        <div className="space-y-4">
          {/* Image management */}
          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <label className="block text-xs font-medium text-content-muted">Images</label>
              <span className="text-[10px] text-content-faint">
                {totalSlots}/{MAX_IMAGES}
              </span>
            </div>

            <div className="flex min-h-[48px] flex-wrap gap-1.5 rounded-lg border border-border-input bg-elevated/30 p-2">
              {imageUrls.map((url, idx) => (
                <div
                  key={`${url}-${idx}`}
                  draggable
                  onDragStart={() => handleDragStart(idx)}
                  onDragOver={(e) => handleDragOver(e, idx)}
                  onDrop={(e) => handleDrop(e, idx)}
                  onDragEnd={handleDragEnd}
                  className={`group relative cursor-grab transition-all active:cursor-grabbing ${
                    dragIdx === idx ? "scale-95 opacity-40" : ""
                  } ${dropIdx === idx && dragIdx !== idx ? "rounded ring-2 ring-accent" : ""}`}
                >
                  <ZoomThumb src={url} alt={`Image ${idx + 1}`} sizeClass="h-12 w-12" />
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      removeImage(idx);
                    }}
                    className="absolute -right-1 -top-1 hidden h-4 w-4 items-center justify-center rounded-full bg-red-500 text-white shadow-sm group-hover:flex"
                  >
                    <X size={8} />
                  </button>
                  <div className="absolute -bottom-0.5 left-1/2 hidden -translate-x-1/2 group-hover:flex">
                    <GripVertical size={8} className="text-content-faint" />
                  </div>
                  {idx === 0 && (
                    <span className="absolute -left-1 -top-1 rounded bg-accent px-1 text-[7px] font-bold leading-tight text-white">
                      1st
                    </span>
                  )}
                </div>
              ))}

              {Array.from({ length: pendingCount }).map((_, i) => (
                <div
                  key={`pending-${i}`}
                  className="flex h-12 w-12 items-center justify-center rounded border border-dashed border-border-input bg-elevated/50"
                >
                  <Loader2 size={14} className="animate-spin text-content-faint" />
                </div>
              ))}

              {totalSlots < MAX_IMAGES && (
                <button
                  onClick={() => fileInputRef.current?.click()}
                  disabled={isUploading}
                  className="flex h-12 w-12 items-center justify-center rounded border border-dashed border-border-input bg-elevated/50 text-content-muted transition-colors hover:border-accent hover:text-accent disabled:opacity-50"
                >
                  <Plus size={16} />
                </button>
              )}

              {imageUrls.length === 0 && pendingCount === 0 && (
                <button
                  onClick={() => fileInputRef.current?.click()}
                  className="flex items-center gap-1.5 px-3 py-1.5 text-xs text-content-muted transition-colors hover:text-accent"
                >
                  <Plus size={12} />
                  Add images
                </button>
              )}
            </div>

            {imageUrls.length > 1 && (
              <p className="mt-1 text-[10px] text-content-faint">
                Drag to reorder. First image is the listing thumbnail.
              </p>
            )}

            <input
              ref={fileInputRef}
              type="file"
              accept="image/*,.heic,.heif"
              multiple
              className="hidden"
              onChange={(e) => {
                if (e.target.files?.length) handleAddImages(e.target.files);
                e.target.value = "";
              }}
            />
          </div>

          {/* Title */}
          <div>
            <label className="mb-1 block text-xs font-medium text-content-muted">Title</label>
            <input
              type="text"
              value={editTitle}
              onChange={(e) => setEditTitle(e.target.value.slice(0, 80))}
              className="input-field w-full text-sm"
              maxLength={80}
              autoFocus
            />
            <p className="mt-0.5 text-[10px] text-content-faint">{editTitle.length}/80</p>
          </div>

          {/* Price / Quantity / Condition */}
          <div className="flex gap-3">
            <div className="flex-1">
              <label className="mb-1 block text-xs font-medium text-content-muted">Price ($)</label>
              <input
                type="number"
                value={editPrice}
                onChange={(e) => setEditPrice(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") handleSave();
                }}
                step="0.01"
                min="0"
                className="input-field w-full font-mono text-sm"
              />
            </div>
            <div className="flex-1">
              <label className="mb-1 block text-xs font-medium text-content-muted">Quantity</label>
              <input
                type="number"
                value={editQuantity}
                onChange={(e) => setEditQuantity(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") handleSave();
                }}
                min="1"
                className="input-field w-full font-mono text-sm"
              />
            </div>
            <div className="flex-1">
              <label className="mb-1 block text-xs font-medium text-content-muted">Condition</label>
              <select
                value={editCondition}
                onChange={(e) => setEditCondition(e.target.value)}
                className="input-field w-full text-sm"
              >
                <option value="">—</option>
                <option value="NM">NM (Near Mint)</option>
                <option value="LP">LP (Lightly Played)</option>
                <option value="MP">MP (Moderately Played)</option>
                <option value="HP">HP (Heavily Played)</option>
                <option value="DMG">DMG (Damaged)</option>
              </select>
            </div>
          </div>
        </div>

        <div className="mt-5 flex items-center justify-between">
          {onEndListing ? (
            <button
              onClick={() => {
                if (!confirmEnd) {
                  setConfirmEnd(true);
                  return;
                }
                onEndListing();
              }}
              disabled={ending || saving || isUploading}
              className="inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors disabled:opacity-60"
              style={{
                color: confirmEnd ? "#fff" : "#ef4444",
                backgroundColor: confirmEnd ? "#dc2626" : "transparent",
              }}
            >
              {ending ? <Loader2 size={14} className="animate-spin" /> : <Trash2 size={14} />}
              {ending ? "Ending..." : confirmEnd ? "Confirm End" : "End Listing"}
            </button>
          ) : (
            <div />
          )}
          <div className="flex items-center gap-2">
            <button
              onClick={onCancel}
              className="rounded-lg px-4 py-2 text-sm font-medium text-content-secondary transition-colors hover:bg-elevated"
            >
              Cancel
            </button>
            <button
              onClick={handleSave}
              disabled={saving || isUploading}
              className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors disabled:opacity-60"
              style={{ backgroundColor: "#0064D2" }}
            >
              {saving ? (
                <Loader2 size={14} className="animate-spin" />
              ) : isUploading ? (
                <Loader2 size={14} className="animate-spin" />
              ) : (
                <Check size={14} />
              )}
              {saving ? "Saving..." : isUploading ? "Uploading..." : "Save to eBay"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
