import { useProgressiveMatchImage } from "@/hooks/useProgressiveMatchImage";
import { cardImageSrc } from "@/lib/cardImage";
import { isDecoded } from "@/lib/decodedImageCache";
import { Eye, EyeOff, Loader2, RotateCw } from "lucide-react";
import { useEffect, useState } from "react";

// PAIR_INVARIANT — these two panels are read as a pair, and the whole point of
// the screen is judging one against the other: your scan against the matched
// card, or the front against the back. Showing card N beside card N-1 for even
// a moment doesn't look like lag, it looks like a match that is wrong (or a
// wrong match that looks right), so it must be impossible, not merely rare.
//
// The hazard is that <img> keeps painting its OLD image until the new src
// finishes loading. Two images with different sizes and latencies drift apart
// on their own, which is exactly how the panels get out of step.
//
// So both panels key their <img> on `cardKey`. A card change mounts brand-new
// elements with nothing stale to hold: whichever side isn't ready yet shows
// empty, never someone else's card. Within one card the elements persist, so
// the small→large and thumbnail→full-res upgrades still swap seamlessly, which
// is where holding the previous frame is wanted. Prefetching (useSidebarImages)
// is what keeps "empty" from being something you actually see.

export function ScanImagePanel({
  imageUrl,
  cardKey,
  onLoad,
  onRotate,
}: {
  imageUrl: string | null;
  // Identity of what's being shown. See PAIR_INVARIANT.
  cardKey: string;
  // `loaded` is accepted for backward compatibility but no longer drives display.
  loaded?: boolean;
  onLoad: () => void;
  onRotate: () => void;
}) {
  // This scan is on screen right now, so it must not be deferred or faded in:
  // `loading="lazy"` plus an opacity fade meant every card switch blanked the
  // panel and then faded a picture back in. Eager + no fade instead, and the
  // neighbors are prefetched and decoded (see useSidebarImages) so an ordinary
  // step has the next scan ready before it is asked for.
  //
  // Decoding is sync once the bytes are already decoded (free, and it rules out
  // an empty first frame) and async otherwise — these are 1-2MB /uploads
  // originals, and blocking frame presentation on a ~1000x1400 decode is what
  // makes a held arrow key stutter.
  const src = imageUrl ? (cardImageSrc(imageUrl) ?? imageUrl) : null;
  const [readyFor, setReadyFor] = useState<string | null>(null);
  const ready = readyFor === src || (!!src && isDecoded(src));

  return (
    <div className="flex-1">
      <p className="mb-1.5 text-[10px] font-medium text-content-faint">Your Scan</p>
      <div className="group/scan relative aspect-[5/7] overflow-hidden rounded-lg border border-border-input bg-elevated">
        <img
          key={cardKey}
          src={src ?? undefined}
          alt="Scan"
          className="h-full w-full object-contain"
          loading="eager"
          decoding={src && isDecoded(src) ? "sync" : "async"}
          onLoad={() => {
            setReadyFor(src);
            onLoad();
          }}
        />
        {!ready && (
          <div className="absolute inset-0 flex items-center justify-center">
            <Loader2 size={24} className="animate-spin text-content-muted" />
          </div>
        )}
        <button
          onClick={onRotate}
          className="absolute bottom-2 left-2 rounded-full bg-black/50 p-2.5 text-white/80 shadow-md backdrop-blur-sm transition-all hover:bg-black/70 hover:text-white md:p-1.5 md:opacity-0 md:group-hover/scan:opacity-100"
          title="Rotate 90° (front)"
        >
          <RotateCw size={14} />
        </button>
      </div>
    </div>
  );
}

export function ComparisonImagePanel({
  imageUrl,
  lowResUrl,
  cardKey,
  onLoad,
  altText,
  isShowingBack,
  hasBack,
  onRotateBack,
  onToggleBack,
}: {
  imageUrl: string | null;
  // Small/fast variant shown instantly; `imageUrl` is the full-res upgrade. Omit
  // for back-scan (a local image with no separate small variant).
  lowResUrl?: string | null;
  // Identity of what's being shown. See PAIR_INVARIANT.
  cardKey: string;
  // `loaded` is accepted for backward compatibility but no longer drives display.
  loaded?: boolean;
  onLoad?: () => void;
  altText: string;
  isShowingBack: boolean;
  hasBack: boolean;
  onRotateBack: () => void;
  onToggleBack: () => void;
}) {
  // Progressive load, but only when it's actually needed. The neighbors' full-res
  // images are prefetched and decoded as you navigate (see useSidebarImages), so
  // a next/prev step normally lands on an already-decoded url and renders it
  // sharp in the first frame — no small variant, no upgrade.
  //
  // Otherwise (first open, or a card you jumped to) the base layer is the
  // small/fast image bound directly to the current card: decoding="sync" holds
  // the previous frame until the next decodes (no flash), and changing src aborts
  // skipped cards while holding "next" (no backlog/freeze). The full-res overlay
  // loads only after navigation settles, so hires never downloads for cards you
  // blow past.
  const full = imageUrl ? (cardImageSrc(imageUrl) ?? imageUrl) : null;
  const small = lowResUrl ? (cardImageSrc(lowResUrl) ?? lowResUrl) : null;
  const { base, largeSrc } = useProgressiveMatchImage(full, small);
  const [readyFor, setReadyFor] = useState<string | null>(null);
  const [imgError, setImgError] = useState(false);
  const ready = readyFor === base || !!largeSrc;

  useEffect(() => {
    setImgError(false);
  }, [base]);

  return (
    <div className="flex-1">
      <p className="mb-1.5 text-[10px] font-medium text-content-faint">
        {isShowingBack ? "Your Scan (Back)" : "Current Match"}
      </p>
      <div
        className={`group/match relative aspect-[5/7] overflow-hidden rounded-lg bg-elevated ${
          isShowingBack ? "border-2 border-amber-500/60" : "border-2 border-accent"
        }`}
      >
        {base && !imgError ? (
          <>
            <img
              key={cardKey}
              src={base}
              alt={altText}
              className="absolute inset-0 h-full w-full object-contain"
              decoding="sync"
              onLoad={() => {
                setReadyFor(base);
                onLoad?.();
              }}
              onError={() => setImgError(true)}
            />
            {largeSrc && (
              <img
                key={`${cardKey}-full`}
                src={largeSrc}
                alt={altText}
                className="absolute inset-0 h-full w-full object-contain"
                decoding="sync"
              />
            )}
          </>
        ) : (
          <div className="flex h-full items-center justify-center text-xs text-content-faint">No image</div>
        )}
        {base && !imgError && !ready && (
          <div className="absolute inset-0 flex items-center justify-center">
            <Loader2 size={24} className="animate-spin text-content-muted" />
          </div>
        )}
        {isShowingBack && (
          <button
            onClick={onRotateBack}
            className="absolute bottom-2 left-2 rounded-full bg-black/50 p-2.5 text-white/80 shadow-md backdrop-blur-sm transition-all hover:bg-black/70 hover:text-white md:p-1.5 md:opacity-0 md:group-hover/match:opacity-100"
            title="Rotate 90° (back)"
          >
            <RotateCw size={14} />
          </button>
        )}
        {hasBack && (
          <button
            onClick={onToggleBack}
            className={`absolute bottom-2 right-2 rounded-full p-1.5 shadow-md backdrop-blur-sm transition-all ${
              isShowingBack
                ? "bg-amber-500/80 text-white hover:bg-amber-500 md:opacity-0 md:group-hover/match:opacity-100"
                : "bg-black/50 text-white/80 hover:bg-black/70 hover:text-white md:opacity-0 md:group-hover/match:opacity-100"
            }`}
            title={isShowingBack ? "Show match (B)" : "Show back (B)"}
          >
            {isShowingBack ? <EyeOff size={14} /> : <Eye size={14} />}
          </button>
        )}
      </div>
    </div>
  );
}
