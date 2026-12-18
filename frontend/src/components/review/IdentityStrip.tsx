import { computeStripLayout, panFocal, type CardAffine, type CardQuad, type Focal } from "@/lib/identityStrip";
import { Loader2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";

/**
 * One magnified band of a card, showing whatever `focal` points at.
 *
 * It draws the image the panel above it is already showing, so it costs no
 * fetch and no decode — the bytes are in `decodedImageCache` by the time the
 * strip mounts. Like those panels it keys its <img> on `cardKey`: a strip still
 * showing the previous card's set code is precisely the misreading this whole
 * screen exists to prevent (see PAIR_INVARIANT in ScanImagePanel).
 */
export function IdentityStrip({
  label,
  src,
  cardKey,
  quad,
  alignment,
  focal,
  zoom,
  onFocalChange,
}: {
  label: string;
  src: string | null;
  /** Identity of what's being shown. See PAIR_INVARIANT in ScanImagePanel. */
  cardKey: string;
  /** Where the card sits inside `src`; null while it is still being measured. */
  quad: CardQuad | null;
  /**
   * The residual correction from `src`'s card face to the focal's own space.
   * Only the scan pane has one; null means aim uncorrected, which is fine.
   */
  alignment?: CardAffine | null;
  focal: Focal;
  zoom: number;
  onFocalChange: (focal: Focal) => void;
}) {
  const frameRef = useRef<HTMLDivElement>(null);
  const [frame, setFrame] = useState({ w: 0, h: 0 });
  const [natural, setNatural] = useState<{ key: string; w: number; h: number } | null>(null);
  const dragRef = useRef<{ x: number; y: number } | null>(null);

  useEffect(() => {
    const el = frameRef.current;
    if (!el) return;
    // The fullscreen layout's splitter is draggable, so the strip's width is not
    // something that can be read once at mount.
    const observer = new ResizeObserver(([entry]) => {
      setFrame({ w: entry.contentRect.width, h: entry.contentRect.height });
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const dims = natural?.key === cardKey ? natural : null;
  const layout =
    quad && dims && frame.w > 0
      ? computeStripLayout({
          frameW: frame.w,
          frameH: frame.h,
          naturalW: dims.w,
          naturalH: dims.h,
          quad,
          alignment,
          focal,
          zoom,
        })
      : null;

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const start = dragRef.current;
    if (!start || !layout) return;
    onFocalChange(panFocal(focal, e.clientX - start.x, e.clientY - start.y, layout));
    dragRef.current = { x: e.clientX, y: e.clientY };
  };

  return (
    <div className="min-w-0 flex-1">
      <p className="mb-1 text-[10px] font-medium text-content-faint">{label}</p>
      <div
        ref={frameRef}
        className="relative h-24 cursor-grab touch-none select-none overflow-hidden rounded-lg border border-border-input bg-elevated active:cursor-grabbing"
        onPointerDown={(e) => {
          dragRef.current = { x: e.clientX, y: e.clientY };
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={handlePointerMove}
        onPointerUp={(e) => {
          dragRef.current = null;
          e.currentTarget.releasePointerCapture(e.pointerId);
        }}
        onPointerCancel={() => {
          dragRef.current = null;
        }}
      >
        {src && (
          <img
            key={cardKey}
            src={src}
            alt=""
            aria-hidden
            draggable={false}
            decoding="sync"
            className="absolute max-w-none"
            style={
              layout
                ? {
                    width: layout.width,
                    height: layout.height,
                    left: layout.left,
                    top: layout.top,
                    transformOrigin: `${layout.origin.x}px ${layout.origin.y}px`,
                    transform: `rotate(${layout.rotation}deg)`,
                    clipPath: `polygon(${layout.clipPolygon.map((p) => `${p.x}px ${p.y}px`).join(", ")})`,
                  }
                : { visibility: "hidden" }
            }
            onLoad={(e) =>
              setNatural({ key: cardKey, w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })
            }
          />
        )}
        {!layout && (
          <div className="absolute inset-0 flex items-center justify-center">
            <Loader2 size={16} className="animate-spin text-content-muted" />
          </div>
        )}
      </div>
    </div>
  );
}
