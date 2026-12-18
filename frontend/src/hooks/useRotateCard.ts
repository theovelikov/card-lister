import type { Action } from "@/hooks/useAppState";
import { rotateImage } from "@/lib/imageUtils";
import { isServerHostedScan, rotateStoredPreview, storeCardFullPreview } from "@/lib/sessionStorage";
import type { CardEntry } from "@/types";
import { useCallback, useRef } from "react";

interface UseRotateCardOptions {
  cards: CardEntry[];
  dispatch: React.Dispatch<Action>;
  /**
   * Called after a successful rotation with the URL to display and the value
   * the card's preview now holds. Those differ for server-hosted scans: the
   * stored path stays put while the display URL carries a cache-buster.
   */
  onRotated?: (cardId: string, side: "front" | "back", newUrl: string, previewValue: string) => void;
  /**
   * Override the image source for a given card/side.
   * Useful when the caller maintains local state that takes precedence
   * over `card.preview` / `card.backPreview` (e.g. ScanDialog).
   */
  getSourceOverride?: (cardId: string, side: "front" | "back") => string | undefined;
}

/**
 * Shared hook that encapsulates the common card-rotation pattern:
 * find card → resolve source → rotateImage → revoke old blob → dispatch UPDATE_CARD → notify.
 */
export function useRotateCard({
  cards,
  dispatch,
  onRotated,
  getSourceOverride,
}: UseRotateCardOptions): (cardId: string, side: "front" | "back") => Promise<void> {
  const cardsRef = useRef(cards);
  cardsRef.current = cards;

  return useCallback(
    async (cardId: string, side: "front" | "back") => {
      const card = cardsRef.current.find((c) => c.id === cardId);
      if (!card) return;

      const stored = side === "front" ? card.preview : card.backPreview;

      // Server-hosted scans rotate on the backend, in place. Rotating them in
      // the browser would swap the preview for a canvas blob, which the next
      // session save persists as a 200px thumbnail — the full-res original
      // would then survive only in this browser's IndexedDB.
      if (isServerHostedScan(stored)) {
        try {
          const bustedUrl = await rotateStoredPreview(stored);
          onRotated?.(cardId, side, bustedUrl, stored);
        } catch {
          /* rotation failed, leave card unchanged */
        }
        return;
      }

      const overrideSrc = getSourceOverride?.(cardId, side);
      const src = overrideSrc ?? stored;
      if (!src) return;

      try {
        const { file, url } = await rotateImage(src);
        if (src.startsWith("blob:")) URL.revokeObjectURL(src);

        // Write through to the full-res store before anything can read it back:
        // a rescan started right after a rotate reads that copy, not the preview.
        await storeCardFullPreview(side === "front" ? cardId : `${cardId}_back`, file);

        const updates = side === "front" ? { file, preview: url } : { backFile: file, backPreview: url };

        dispatch({ type: "UPDATE_CARD", id: cardId, updates });
        onRotated?.(cardId, side, url, url);
      } catch {
        /* rotation failed, leave card unchanged */
      }
    },
    [dispatch, onRotated, getSourceOverride]
  );
}
