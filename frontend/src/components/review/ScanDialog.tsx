import type { Action } from "@/hooks/useAppState";
import { useRotateCard } from "@/hooks/useRotateCard";
import { enhanceScan } from "@/lib/imageUtils";
import type { CardEntry } from "@/types";
import { ArrowLeftRight, RotateCw, Upload, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

interface ScanDialogProps {
  card: CardEntry;
  fullFront: string | null;
  fullBack: string | null;
  dispatch: React.Dispatch<Action>;
  onClose: () => void;
}

export function ScanDialog({ card, fullFront, fullBack, dispatch, onClose }: ScanDialogProps) {
  const [zoomedScan, setZoomedScan] = useState<"front" | "back" | null>(null);
  const backdropRef = useRef<HTMLDivElement>(null);
  const frontInputRef = useRef<HTMLInputElement>(null);
  const backInputRef = useRef<HTMLInputElement>(null);
  // Local overrides so the dialog immediately reflects rotations/replacements
  // (fullFront/fullBack props are stale after edits since they come from IndexedDB)
  const [localFront, setLocalFront] = useState<string | null>(null);
  const [localBack, setLocalBack] = useState<string | null>(null);

  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (zoomedScan) setZoomedScan(null);
        else onClose();
      }
    };
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, [onClose, zoomedScan]);

  const handleBackdropClick = useCallback(
    (e: React.MouseEvent) => {
      if (e.target === backdropRef.current) {
        if (zoomedScan) setZoomedScan(null);
        else onClose();
      }
    },
    [onClose, zoomedScan]
  );

  const getSourceOverride = useCallback(
    (_: string, side: "front" | "back") =>
      side === "front" ? (localFront ?? fullFront ?? undefined) : (localBack ?? fullBack ?? undefined),
    [localFront, localBack, fullFront, fullBack]
  );

  const onRotated = useCallback((_: string, side: "front" | "back", url: string) => {
    if (side === "front") setLocalFront(url);
    else setLocalBack(url);
  }, []);

  const rotateCard = useRotateCard({
    cards: [card],
    dispatch,
    getSourceOverride,
    onRotated,
  });

  const handleRotate = useCallback((side: "front" | "back") => rotateCard(card.id, side), [rotateCard, card.id]);

  const handleReplace = useCallback(
    async (side: "front" | "back", file: File) => {
      const enhanced = await enhanceScan(file);
      const url = URL.createObjectURL(enhanced);
      if (side === "front") {
        setLocalFront(url);
        dispatch({ type: "UPDATE_CARD", id: card.id, updates: { file, preview: url } });
      } else {
        setLocalBack(url);
        dispatch({ type: "UPDATE_CARD", id: card.id, updates: { backFile: file, backPreview: url } });
      }
    },
    [card.id, dispatch]
  );

  const handleSwap = useCallback(() => {
    const newFrontUrl = localBack ?? fullBack ?? card.backPreview;
    const newBackUrl = localFront ?? fullFront ?? card.preview;
    setLocalFront(newFrontUrl ?? null);
    setLocalBack(newBackUrl ?? null);
    dispatch({
      type: "UPDATE_CARD",
      id: card.id,
      updates: {
        file: card.backFile,
        preview: newFrontUrl ?? card.backPreview ?? "",
        backFile: card.file,
        backPreview: newBackUrl ?? card.preview,
      },
    });
  }, [card, localFront, localBack, fullFront, fullBack, dispatch]);

  const frontSrc = localFront ?? fullFront ?? card.preview;
  const backSrc = localBack ?? fullBack ?? card.backPreview;

  return createPortal(
    <div
      ref={backdropRef}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60"
      onClick={handleBackdropClick}
    >
      <div className="relative max-h-[90dvh] w-[calc(100vw-1.5rem)] max-w-[90vw] overflow-y-auto overscroll-contain rounded-xl border border-border-input bg-surface p-3 shadow-dropdown md:w-auto md:p-4">
        <button
          onClick={onClose}
          className="absolute right-2 top-2 z-10 rounded-full bg-surface/80 p-2.5 text-content-muted backdrop-blur hover:bg-elevated hover:text-content-secondary md:p-1"
        >
          <X size={16} />
        </button>

        {zoomedScan ? (
          <div className="flex flex-col items-center gap-3">
            <img
              src={zoomedScan === "front" ? frontSrc : (backSrc ?? "")}
              alt={zoomedScan === "front" ? "Front scan" : "Back scan"}
              className="max-h-[75vh] cursor-zoom-out rounded-lg object-contain"
              onClick={() => setZoomedScan(null)}
            />
            <div className="flex gap-2">
              <button
                onClick={() => handleRotate(zoomedScan)}
                className="flex items-center gap-1.5 rounded-lg bg-elevated px-3 py-1.5 text-sm text-content-secondary hover:bg-elevated/80"
              >
                <RotateCw size={14} /> Rotate
              </button>
              <button
                onClick={() => (zoomedScan === "front" ? frontInputRef : backInputRef).current?.click()}
                className="flex items-center gap-1.5 rounded-lg bg-elevated px-3 py-1.5 text-sm text-content-secondary hover:bg-elevated/80"
              >
                <Upload size={14} /> Replace
              </button>
            </div>
          </div>
        ) : (
          <div className="flex flex-col gap-4 pt-2 sm:flex-row">
            <div className="flex flex-col items-center gap-2">
              <img
                src={frontSrc}
                alt="Front scan"
                className="h-[250px] cursor-zoom-in rounded-lg object-contain sm:h-[350px]"
                onClick={() => setZoomedScan("front")}
              />
              <div className="flex gap-2">
                <button
                  onClick={() => handleRotate("front")}
                  className="flex items-center gap-1.5 rounded-lg bg-elevated px-2.5 py-1 text-xs text-content-secondary hover:bg-elevated/80"
                  title="Rotate front 90°"
                >
                  <RotateCw size={12} /> Rotate
                </button>
                <button
                  onClick={() => frontInputRef.current?.click()}
                  className="flex items-center gap-1.5 rounded-lg bg-elevated px-2.5 py-1 text-xs text-content-secondary hover:bg-elevated/80"
                  title="Replace front image"
                >
                  <Upload size={12} /> Replace
                </button>
              </div>
            </div>
            {card.backPreview && (
              <>
                <button
                  onClick={handleSwap}
                  className="flex items-center self-center rounded-lg bg-elevated px-2.5 py-1.5 text-xs text-content-secondary hover:bg-elevated/80"
                  title="Swap front and back"
                >
                  <ArrowLeftRight size={14} />
                </button>
                <div className="flex flex-col items-center gap-2">
                  <img
                    src={backSrc}
                    alt="Back scan"
                    className="h-[250px] cursor-zoom-in rounded-lg object-contain sm:h-[350px]"
                    onClick={() => setZoomedScan("back")}
                  />
                  <div className="flex gap-2">
                    <button
                      onClick={() => handleRotate("back")}
                      className="flex items-center gap-1.5 rounded-lg bg-elevated px-2.5 py-1 text-xs text-content-secondary hover:bg-elevated/80"
                      title="Rotate back 90°"
                    >
                      <RotateCw size={12} /> Rotate
                    </button>
                    <button
                      onClick={() => backInputRef.current?.click()}
                      className="flex items-center gap-1.5 rounded-lg bg-elevated px-2.5 py-1 text-xs text-content-secondary hover:bg-elevated/80"
                      title="Replace back image"
                    >
                      <Upload size={12} /> Replace
                    </button>
                  </div>
                </div>
              </>
            )}
          </div>
        )}

        <input
          ref={frontInputRef}
          type="file"
          accept="image/*"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) handleReplace("front", f);
            e.target.value = "";
          }}
        />
        <input
          ref={backInputRef}
          type="file"
          accept="image/*"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) handleReplace("back", f);
            e.target.value = "";
          }}
        />
      </div>
    </div>,
    document.body
  );
}
