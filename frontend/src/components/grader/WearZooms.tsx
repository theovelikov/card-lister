import { Modal } from "@/components/ui/Modal";
import Toggle from "@/components/ui/Toggle";
import { LOCATION_LABELS, pct } from "@/lib/grader/format";
import { imageRenderingFor } from "@/lib/grader/viewport";
import type { CornerLocation, EdgeLocation, Rect, SideAnalysis, WearLocation, WearLocationKey } from "@/types/grader";
import { Maximize2, Minus, Plus, X } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type MouseEvent } from "react";

const MIN_ZOOM = 2;
const MAX_ZOOM = 8;
/** At 2x a corner tile shows 8mm of card; each doubling halves that. */
const CORNER_SPAN_MM_AT_1X = 16;
/** Edge strips: how deep into the card they reach, and screen px per mm at 1x. */
const EDGE_DEPTH_MM = 3;
const EDGE_PX_PER_MM_AT_1X = 6;
const LOW_CONFIDENCE = 0.5;
const DEFAULT_LOW_CONFIDENCE_NOTE = "Not visible at this resolution";

/** A tile the user opened: a corner (with its crop, image px) or an edge strip. */
type Region =
  | { kind: "corner"; side: SideAnalysis; wear: WearLocation<CornerLocation>; rect: Rect }
  | { kind: "edge"; side: SideAnalysis; wear: WearLocation<EdgeLocation> };

function cornerRect(corner: CornerLocation, side: SideAnalysis, zoom: number): Rect {
  const span = Math.min((CORNER_SPAN_MM_AT_1X / zoom) * side.px_per_mm, side.width, side.height);
  const right = corner === "tr" || corner === "br";
  const bottom = corner === "br" || corner === "bl";
  return { x: right ? side.width - span : 0, y: bottom ? side.height - span : 0, w: span, h: span };
}

function edgeRect(edge: EdgeLocation, side: SideAnalysis): Rect {
  const d = EDGE_DEPTH_MM * side.px_per_mm;
  const { width: W, height: H } = side;
  switch (edge) {
    case "top":
      return { x: 0, y: 0, w: W, h: d };
    case "bottom":
      return { x: 0, y: H - d, w: W, h: d };
    case "left":
      return { x: 0, y: 0, w: d, h: H };
    case "right":
      return { x: W - d, y: 0, w: d, h: H };
  }
}

const EDGE_ORDER: readonly EdgeLocation[] = ["top", "bottom", "left", "right"];

/** Left/right strips are drawn turned 90° CCW: card top at the strip's left end. */
const isSideways = (location: EdgeLocation) => location === "left" || location === "right";

/** Where the card's cut edge ends up once a left/right strip is turned sideways. */
const SIDEWAYS_HINT: Partial<Record<WearLocationKey, string>> = {
  left: "Turned sideways: card top at left, cut edge along the bottom",
  right: "Turned sideways: card top at left, cut edge along the top",
};

/**
 * Magnified corners and edges for each side — the places whitening and dings
 * cost a 10 — with the detector's boxes drawn over them. One zoom drives every
 * tile; a tile opens a larger view. `sideBySide` puts front and back in two
 * columns (to sit under their centering editors) instead of stacking them.
 */
export function WearZooms({ sides, sideBySide = false }: { sides: readonly SideAnalysis[]; sideBySide?: boolean }) {
  const [zoom, setZoom] = useState(4);
  const [showBoxes, setShowBoxes] = useState(true);
  const [open, setOpen] = useState<Region | null>(null);

  return (
    <section className="card-panel min-w-0 space-y-4 p-3 md:p-5">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <h2 className="mr-auto text-sm font-semibold text-content-primary">Corners &amp; edges</h2>
        <label className="flex items-center gap-2 text-xs text-content-secondary">
          <Toggle checked={showBoxes} onChange={setShowBoxes} />
          Show detections
        </label>
        <div className="flex items-center gap-1 text-xs text-content-muted">
          <button
            onClick={() => setZoom((z) => Math.max(MIN_ZOOM, z - 1))}
            disabled={zoom <= MIN_ZOOM}
            aria-label="Zoom out"
            className="rounded-md p-1.5 hover:bg-overlay/[0.06] disabled:opacity-30"
          >
            <Minus size={14} />
          </button>
          <span className="w-7 text-center tabular-nums">{zoom}×</span>
          <button
            onClick={() => setZoom((z) => Math.min(MAX_ZOOM, z + 1))}
            disabled={zoom >= MAX_ZOOM}
            aria-label="Zoom in"
            className="rounded-md p-1.5 hover:bg-overlay/[0.06] disabled:opacity-30"
          >
            <Plus size={14} />
          </button>
        </div>
      </div>

      <div className={sideBySide ? "grid grid-cols-2 items-start gap-4 lg:gap-6" : "space-y-5"}>
        {sides.map((side) => (
          <SideWear
            key={side.side}
            side={side}
            zoom={zoom}
            showBoxes={showBoxes}
            cornerColumns={sideBySide ? "grid-cols-2" : "grid-cols-2 sm:grid-cols-4"}
            onOpen={setOpen}
          />
        ))}
      </div>

      {open && <RegionModal region={open} showBoxes={showBoxes} onClose={() => setOpen(null)} />}
    </section>
  );
}

/**
 * The low-confidence note when every low-confidence tile on a side says the
 * same thing: shown once under the side's label instead of under each tile.
 */
function sharedLowConfidenceNote(side: SideAnalysis): string | null {
  const notes = [...side.corners, ...side.edges]
    .filter((wear) => wear.confidence < LOW_CONFIDENCE)
    .map((wear) => wear.note ?? DEFAULT_LOW_CONFIDENCE_NOTE);
  const unique = new Set(notes);
  return notes.length > 1 && unique.size === 1 ? notes[0] : null;
}

function SideWear({
  side,
  zoom,
  showBoxes,
  cornerColumns,
  onOpen,
}: {
  side: SideAnalysis;
  zoom: number;
  showBoxes: boolean;
  cornerColumns: string;
  onOpen: (region: Region) => void;
}) {
  const scale = (EDGE_PX_PER_MM_AT_1X * zoom) / side.px_per_mm;
  const edges = EDGE_ORDER.flatMap((location) => side.edges.filter((e) => e.location === location));
  const sharedNote = sharedLowConfidenceNote(side);
  const hideNote = sharedNote !== null;

  return (
    <div className="min-w-0 space-y-2">
      <div>
        <p className="text-xs font-semibold uppercase tracking-wider text-content-tertiary">{side.side}</p>
        {sharedNote && <p className="text-[11px] text-amber-600 dark:text-amber-400">{sharedNote}</p>}
      </div>

      <div className={`grid gap-1.5 md:gap-2 ${cornerColumns}`}>
        {side.corners.map((corner) => {
          const rect = cornerRect(corner.location, side, zoom);
          return (
            <button
              key={corner.location}
              onClick={() => onOpen({ kind: "corner", side, wear: corner, rect })}
              className="min-w-0 text-left"
              aria-label={`Enlarge ${side.side} ${LOCATION_LABELS[corner.location].toLowerCase()} corner`}
            >
              <Crop
                side={side}
                rect={rect}
                boxes={showBoxes ? corner.defect_boxes : []}
                className="w-full rounded-md"
              />
              <WearCaption wear={corner} hideNote={hideNote} />
            </button>
          );
        })}
      </div>

      {edges.map((wear) => (
        <div key={wear.location} className="min-w-0">
          <EdgeHeader wear={wear} hideNote={hideNote} onOpen={() => onOpen({ kind: "edge", side, wear })} />
          <EdgeStrip side={side} wear={wear} scale={scale} showBoxes={showBoxes} />
        </div>
      ))}
    </div>
  );
}

function EdgeHeader({ wear, hideNote, onOpen }: { wear: WearLocation; hideNote: boolean; onOpen: () => void }) {
  const hint = SIDEWAYS_HINT[wear.location];
  return (
    <div className="flex items-start gap-2">
      <div className="min-w-0 flex-1">
        <WearCaption wear={wear} hideNote={hideNote} />
        {hint && <p className="text-[10px] text-content-muted">{hint}</p>}
      </div>
      <button
        onClick={onOpen}
        aria-label={`Enlarge ${LOCATION_LABELS[wear.location].toLowerCase()} edge`}
        className="rounded p-1 text-content-muted hover:bg-overlay/[0.06]"
      >
        <Maximize2 size={12} />
      </button>
    </div>
  );
}

/**
 * One edge as a horizontal strip that scrolls along its length, with a mini-map
 * bar underneath: red ticks where detections sit (click one to scroll there,
 * or click anywhere on the bar) and a window showing what's in view. Left and
 * right edges are turned 90° counter-clockwise so every strip reads the same
 * way. The strip opens centred on the largest detection.
 */
function EdgeStrip({
  side,
  wear,
  scale,
  showBoxes,
}: {
  side: SideAnalysis;
  wear: WearLocation<EdgeLocation>;
  scale: number;
  showBoxes: boolean;
}) {
  const rect = edgeRect(wear.location, side);
  const sideways = isSideways(wear.location);
  const length = (sideways ? rect.h : rect.w) * scale;
  const depth = (sideways ? rect.w : rect.h) * scale;
  const boxes = showBoxes ? wear.defect_boxes : [];
  // Where along the strip (0 = card top / left end, 1 = the other end) a box's centre sits.
  const alongFraction = (b: Rect) => (sideways ? (b.y + b.h / 2 - rect.y) / rect.h : (b.x + b.w / 2 - rect.x) / rect.w);
  const largest = wear.defect_boxes.reduce<Rect | null>(
    (best, b) => (!best || b.w * b.h > best.w * best.h ? b : best),
    null
  );
  const focus = largest ? alongFraction(largest) : null;

  const scrollRef = useRef<HTMLDivElement>(null);
  const [view, setView] = useState({ start: 0, size: 1 });

  const measure = () => {
    const el = scrollRef.current;
    if (!el || el.scrollWidth === 0) return;
    setView({ start: el.scrollLeft / el.scrollWidth, size: Math.min(1, el.clientWidth / el.scrollWidth) });
  };

  const scrollTo = (fraction: number, behavior: ScrollBehavior) => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({ left: fraction * el.scrollWidth - el.clientWidth / 2, behavior });
  };

  useLayoutEffect(() => {
    if (focus !== null) scrollTo(focus, "instant");
    measure();
  }, [focus, length]);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const onBarClick = (e: MouseEvent<HTMLDivElement>) => {
    const bar = e.currentTarget.getBoundingClientRect();
    scrollTo((e.clientX - bar.left) / bar.width, "smooth");
  };

  return (
    <div>
      <div ref={scrollRef} onScroll={measure} className="overflow-x-auto rounded-md">
        <div className="relative overflow-hidden" style={{ width: length, height: depth }}>
          {sideways ? (
            <div
              className="absolute"
              style={{
                width: depth,
                height: length,
                left: (length - depth) / 2,
                top: (depth - length) / 2,
                transform: "rotate(-90deg)",
              }}
            >
              <Crop side={side} rect={rect} boxes={boxes} className="h-full w-full" />
            </div>
          ) : (
            <Crop side={side} rect={rect} boxes={boxes} className="h-full w-full" />
          )}
          {/* Detections hug the cut edge and can be a few px deep, so band their span across the strip. */}
          {boxes.map((b) => {
            const [start, span] = sideways ? [b.y - rect.y, b.h] : [b.x - rect.x, b.w];
            return (
              <span
                key={`${b.x}-${b.y}-${b.w}-${b.h}`}
                className="pointer-events-none absolute inset-y-0 border-x border-red-500/70 bg-red-500/15"
                style={{ left: start * scale, width: Math.max(span * scale, 4) }}
              />
            );
          })}
        </div>
      </div>
      <div
        onClick={onBarClick}
        aria-hidden
        className="relative mt-1.5 h-2 cursor-pointer rounded-full bg-overlay/[0.08]"
      >
        <span
          className="absolute inset-y-0 rounded-full bg-overlay/[0.2]"
          style={{ left: `${view.start * 100}%`, width: `${view.size * 100}%` }}
        />
        {boxes.map((b) => {
          const at = alongFraction(b);
          return (
            <button
              key={`${b.x}-${b.y}-${b.w}-${b.h}`}
              onClick={(e) => {
                e.stopPropagation();
                scrollTo(at, "smooth");
              }}
              aria-label={`Scroll to detection ${Math.round(at * 100)}% along the ${LOCATION_LABELS[wear.location].toLowerCase()} edge`}
              className="absolute -top-1 h-4 w-1.5 -translate-x-1/2 rounded-sm bg-red-500 hover:bg-red-400"
              style={{ left: `${at * 100}%` }}
            />
          );
        })}
      </div>
    </div>
  );
}

/** Location and pass chance; low-confidence tiles get their note unless the side shows it once. */
function WearCaption({ wear, hideNote = false }: { wear: WearLocation; hideNote?: boolean }) {
  const lowConfidence = wear.confidence < LOW_CONFIDENCE;
  return (
    <div className="mt-0.5 text-[11px] leading-tight">
      <span className="text-content-muted">{LOCATION_LABELS[wear.location]}</span>{" "}
      <span className="font-mono font-semibold tabular-nums text-content-primary">{pct(wear.pass_prob)}</span>
      {lowConfidence && hideNote && (
        <span className="ml-1 text-[10px] text-amber-600 dark:text-amber-400">low conf.</span>
      )}
      {lowConfidence && !hideNote && (
        <p className="text-[10px] text-amber-600 dark:text-amber-400">{wear.note ?? DEFAULT_LOW_CONFIDENCE_NOTE}</p>
      )}
    </div>
  );
}

/**
 * A CSS crop of `rect` from the side's image. The box takes the rect's aspect
 * (or an explicit size) and the full-resolution image is laid out inside it by
 * percentages (so the browser samples the original pixels); detection boxes
 * use the same frame. Its width is measured only to switch to true-pixel
 * rendering once the crop is magnified enough.
 */
function Crop({
  side,
  rect,
  boxes,
  className = "",
  style,
}: {
  side: SideAnalysis;
  rect: Rect;
  boxes: readonly Rect[];
  className?: string;
  style?: CSSProperties;
}) {
  const pctX = (v: number) => `${(v / rect.w) * 100}%`;
  const pctY = (v: number) => `${(v / rect.h) * 100}%`;
  const boxRef = useRef<HTMLDivElement>(null);
  const [boxWidth, setBoxWidth] = useState(0);
  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setBoxWidth(entry.contentRect.width));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const rendering = imageRenderingFor(boxWidth / rect.w, window.devicePixelRatio);
  return (
    <div
      ref={boxRef}
      className={`relative overflow-hidden bg-black ${className}`}
      style={{ aspectRatio: `${rect.w} / ${rect.h}`, ...style }}
    >
      <img
        src={side.image_url}
        alt=""
        draggable={false}
        loading="lazy"
        className="absolute max-w-none"
        style={{
          left: pctX(-rect.x),
          top: pctY(-rect.y),
          width: pctX(side.width),
          height: pctY(side.height),
          imageRendering: rendering,
        }}
      />
      {boxes.map((b) => (
        <span
          key={`${b.x}-${b.y}-${b.w}-${b.h}`}
          className="absolute border-2 border-red-500"
          style={{ left: pctX(b.x - rect.x), top: pctY(b.y - rect.y), width: pctX(b.w), height: pctY(b.h) }}
        />
      ))}
    </div>
  );
}

/** Large view of one region: corners fill the dialog, edges are a strip at the max zoom. */
function RegionModal({ region, showBoxes, onClose }: { region: Region; showBoxes: boolean; onClose: () => void }) {
  const { side, wear } = region;
  const edgeScale = (EDGE_PX_PER_MM_AT_1X * MAX_ZOOM) / side.px_per_mm;

  return (
    <Modal
      onClose={onClose}
      closeOnEscape
      panelClassName="flex max-h-[90vh] w-full max-w-2xl flex-col gap-3 rounded-xl border border-overlay/[0.08] bg-surface p-3 shadow-2xl"
    >
      <div className="flex items-center gap-2">
        <p className="min-w-0 flex-1 text-sm font-semibold capitalize text-content-primary">
          {side.side} · {LOCATION_LABELS[wear.location]} — {pct(wear.pass_prob)} pass
        </p>
        <button
          onClick={onClose}
          aria-label="Close"
          className="rounded-md p-1.5 text-content-muted hover:bg-overlay/[0.06]"
        >
          <X size={16} />
        </button>
      </div>
      {region.kind === "edge" ? (
        <EdgeStrip side={side} wear={region.wear} scale={edgeScale} showBoxes={showBoxes} />
      ) : (
        <Crop
          side={side}
          rect={region.rect}
          boxes={showBoxes ? wear.defect_boxes : []}
          className="mx-auto w-full max-w-[min(100%,70vh)] rounded-md"
        />
      )}
      {wear.note && <p className="text-xs text-content-muted">{wear.note}</p>}
    </Modal>
  );
}
