import { isDecoded, markDecoded } from "@/lib/decodedImageCache";
import { useEffect, useState } from "react";

// How long navigation has to settle before a cold card pays for its full-res
// image. It exists so holding "next" doesn't queue a hires download per card
// blown past — not to pace the upgrade — so it's tuned to roughly one key
// repeat, short enough that the blur-up is brief when the prefetch missed.
const UPGRADE_DEBOUNCE_MS = 60;

/**
 * Pick the best match image available right now without paying for one the
 * user is about to skip past.
 *
 * `base` is what to paint immediately; `largeSrc` is the sharp upgrade once it
 * exists, and is null until then. Shared by the match panel and the identity
 * strip below it so the strip can't start a full-res download the panel is
 * deliberately holding back.
 */
export function useProgressiveMatchImage(full: string | null, small: string | null) {
  const base = small ?? full;
  const [largeImage, setLargeImage] = useState<{ source: string; src: string } | null>(null);

  // The neighbors' full-res images are prefetched and decoded as you navigate
  // (see useSidebarImages), so on a next/prev step the sharp one is usually
  // ready before the card is even on screen: stack it in the very same commit
  // as the base and the blur-up is over before it can be seen. Cold cards fall
  // through to the debounced upgrade below.
  const warmFull = full && isDecoded(full) ? full : null;
  const largeSrc = warmFull ?? (largeImage?.source === full ? largeImage.src : null);

  // Debounced full-res upgrade — only the current (settled) card, pre-decoded so
  // it paints onto the small base without a flash.
  useEffect(() => {
    setLargeImage(null);
    // back-scan / single variant: base already shows full. Warm: already stacked.
    if (!full || !small || full === small || isDecoded(full)) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      const img = new Image();
      img.src = full;
      const settle = () => {
        // Register it so coming back to this card skips the blur-up entirely.
        markDecoded(full, img);
        if (!cancelled) setLargeImage({ source: full, src: full });
      };
      img
        .decode()
        .then(settle)
        .catch(() => {
          if (img.complete && img.naturalWidth) settle();
        });
    }, UPGRADE_DEBOUNCE_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [full, small]);

  return { base, largeSrc };
}
