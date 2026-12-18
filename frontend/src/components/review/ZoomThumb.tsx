import { cardImageSrc } from "@/lib/cardImage";
import { getCardFullPreview } from "@/lib/sessionStorage";
import { ArrowRightLeft } from "lucide-react";
import { useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CardImage } from "./CardImage";

export function ZoomThumb({
  src,
  hoverSrc,
  alt,
  className,
  sizeClass = "h-12 w-9",
  onClick,
  cardId,
}: {
  src?: string;
  hoverSrc?: string;
  alt: string;
  className?: string;
  sizeClass?: string;
  onClick?: () => void;
  cardId?: string;
}) {
  const [hover, setHover] = useState(false);
  const [imgError, setImgError] = useState(false);
  const [fullResSrc, setFullResSrc] = useState<string | null>(null);
  const thumbRef = useRef<HTMLElement>(null);
  const [pos, setPos] = useState<{ top: number; left: number }>({
    top: 0,
    left: 0,
  });

  const handleEnter = () => {
    if (thumbRef.current) {
      const rect = thumbRef.current.getBoundingClientRect();
      const previewWidth = 260;
      const previewHeight = 350;
      const fitsLeft = rect.left - previewWidth - 8 >= 0;
      // Center preview vertically on the thumbnail, clamped to viewport
      const idealTop = rect.top + rect.height / 2 - previewHeight / 2;
      const clampedTop = Math.max(8, Math.min(idealTop, window.innerHeight - previewHeight - 8));
      setPos({
        top: clampedTop,
        left: fitsLeft ? rect.left - previewWidth : rect.right + 8,
      });
    }
    setHover(true);
    if (cardId && !fullResSrc) {
      getCardFullPreview(cardId)
        .then((url) => {
          if (url) setFullResSrc(url);
        })
        .catch(() => {
          /* best-effort: hover preview is non-critical */
        });
    }
  };

  const resolvedHoverSrc = hoverSrc ?? fullResSrc ?? src;
  const Tag = onClick ? "button" : "div";

  return (
    <>
      <Tag
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        ref={thumbRef as any}
        className={`relative ${sizeClass} flex-shrink-0 overflow-hidden rounded border border-border-input bg-elevated ${onClick ? "cursor-pointer transition-all hover:border-accent hover:ring-1 hover:ring-accent" : ""} ${className ?? ""}`}
        onMouseEnter={handleEnter}
        onMouseLeave={() => setHover(false)}
        onClick={onClick}
      >
        <CardImage src={src} alt={alt} loading="lazy" onError={() => setImgError(true)} />
        {onClick && (
          <div className="absolute inset-0 flex items-center justify-center bg-black/0 transition-all group-hover:bg-black/40">
            <ArrowRightLeft size={10} className="text-white opacity-0 transition-opacity group-hover:opacity-100" />
          </div>
        )}
      </Tag>
      {hover &&
        src &&
        !imgError &&
        createPortal(
          <div
            className="pointer-events-none fixed z-50 hidden h-[350px] w-[250px] overflow-hidden rounded-xl border border-border-input bg-surface shadow-dropdown md:block"
            style={{ top: pos.top, left: pos.left }}
          >
            <img
              src={cardImageSrc(resolvedHoverSrc)}
              alt={alt}
              className="h-full w-full object-contain p-2"
              decoding="async"
            />
          </div>,
          document.body
        )}
    </>
  );
}
