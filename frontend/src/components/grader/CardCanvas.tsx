import type { Viewport } from "@/hooks/useViewport";
import {
  borderWidths,
  centeringFromLines,
  isVertical,
  LINE_IDS,
  RING_STROKE,
  sameLine,
  type Edge,
  type LineId,
} from "@/lib/grader/centering";
import {
  imageRenderingFor,
  imageToScreen,
  isFit,
  panBy,
  pinchView,
  pxPerImagePx,
  screenToImage,
  zoomAt,
  type Point,
  type View,
} from "@/lib/grader/viewport";
import type { Lines, SideAnalysis } from "@/types/grader";
import { useEffect, useLayoutEffect, useRef, type CSSProperties, type PointerEvent } from "react";

const BAND_FILL = "rgba(232, 121, 249, 0.14)";

/** Grab distance either side of a line, in screen px — wider for fingers. */
const GRAB_PX = { touch: 22, other: 10 } as const;
/** Double-tap zooms here (or back to fit when already zoomed at least this far). */
const DOUBLE_TAP_ZOOM = 4;
const TAP_SLOP_PX = 8;
const TAP_MS = 300;
const DOUBLE_TAP_MS = 350;
const DOUBLE_TAP_SLOP_PX = 30;
const WHEEL_ZOOM_PER_PX = 0.01;
const WHEEL_LINE_PX = 16;
/**
 * Tallest the card may render, so the whole card fits on screen. It caps the
 * frame's width (height follows from the aspect ratio).
 */
const FRAME_MAX_HEIGHT = "max(20rem, 100dvh - 12rem)";

interface Tap {
  readonly at: Point;
  readonly time: number;
}

/** What the pointers on the card are doing right now. */
type Interaction =
  | { readonly kind: "idle" }
  | {
      readonly kind: "draggingLine";
      readonly pointerId: number;
      readonly id: LineId;
      /** Line minus pointer (image px) at grab time, so the line doesn't jump to the finger. */
      readonly offset: number;
      readonly tap: Tap;
    }
  | {
      readonly kind: "panning";
      readonly pointerId: number;
      readonly origin: Point;
      readonly startView: View;
      /** Null when the pan is the leftover finger of a pinch, which never counts as a tap. */
      readonly tap: Tap | null;
    }
  | {
      readonly kind: "pinching";
      readonly pointerIds: readonly [number, number];
      readonly from: readonly [Point, Point];
      readonly startView: View;
    };

const IDLE: Interaction = { kind: "idle" };

const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);

/**
 * The zoomable card with the eight centering lines drawn over it. Lines and
 * bands are drawn in screen space so they stay 1 px at any zoom; the image
 * element is laid out at zoom × fit size so the browser samples the original
 * pixels (switching to nearest-neighbour once they're big enough to see).
 *
 * Gestures: drag a line to move it; drag elsewhere, wheel or two fingers to
 * pan; pinch, ctrl/⌘+wheel (trackpad pinch) or double-tap to zoom. At fit a
 * one-finger swipe that misses the lines still scrolls the page.
 */
export function CardCanvas({
  side,
  lines,
  selected,
  viewport,
  onSelect,
  onMoveLine,
  onDraggingChange,
}: {
  side: SideAnalysis;
  lines: Lines;
  selected: LineId | null;
  viewport: Viewport;
  onSelect: (id: LineId) => void;
  onMoveLine: (id: LineId, value: number) => void;
  onDraggingChange: (dragging: boolean) => void;
}) {
  const { frameRef, stage, view, setView } = viewport;
  const { width, height } = side;
  const frameW = stage.frameWidth;
  const frameH = (frameW * height) / width;
  const sideName = side.side === "front" ? "Front" : "Back";

  const pointers = useRef(new Map<number, Point>());
  const interaction = useRef<Interaction>(IDLE);
  const lastTap = useRef<Tap | null>(null);

  const toScreen = (p: Point) => imageToScreen(view, stage, p);

  /** The line nearest `p` (frame px) within grab distance, if any. */
  const lineAt = (p: Point, pointerType: string): LineId | null => {
    const grab = pointerType === "touch" ? GRAB_PX.touch : GRAB_PX.other;
    let best: { id: LineId; dist: number } | null = null;
    for (const id of LINE_IDS) {
      const value = lines[id.ring][id.edge];
      const s = toScreen({ x: value, y: value });
      const dist = Math.abs(isVertical(id.edge) ? p.x - s.x : p.y - s.y);
      if (dist <= grab && (!best || dist < best.dist)) best = { id, dist };
    }
    return best?.id ?? null;
  };

  // Native listeners (wheel, touchstart) must be non-passive to stop the page
  // scrolling, so they're attached once and read the latest render from here.
  const latest = useRef({ view, lineAt });
  useLayoutEffect(() => {
    latest.current = { view, lineAt };
  });

  useEffect(() => {
    const el = frameRef.current;
    if (!el) return;
    const local = (clientX: number, clientY: number): Point => {
      const rect = el.getBoundingClientRect();
      return { x: clientX - rect.left, y: clientY - rect.top };
    };
    const onWheel = (e: WheelEvent) => {
      const unit = e.deltaMode === WheelEvent.DOM_DELTA_LINE ? WHEEL_LINE_PX : 1;
      if (e.ctrlKey || e.metaKey) {
        // Trackpad pinch arrives as ctrl+wheel; cap mouse-wheel notches so one isn't a huge jump.
        e.preventDefault();
        const delta = Math.max(-50, Math.min(50, e.deltaY * unit));
        const anchor = local(e.clientX, e.clientY);
        setView((v) => zoomAt(v, stage, v.zoom * Math.exp(-delta * WHEEL_ZOOM_PER_PX), anchor));
      } else if (!isFit(latest.current.view)) {
        e.preventDefault();
        setView((v) => panBy(v, stage, -e.deltaX * unit, -e.deltaY * unit));
      }
    };
    // Claim the touch (no page scroll or browser zoom) when it will do something here.
    const onTouchStart = (e: TouchEvent) => {
      const touch = e.changedTouches[0];
      const { view: current, lineAt: hit } = latest.current;
      if (e.touches.length > 1 || !isFit(current) || (touch && hit(local(touch.clientX, touch.clientY), "touch"))) {
        e.preventDefault();
      }
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    el.addEventListener("touchstart", onTouchStart, { passive: false });
    return () => {
      el.removeEventListener("wheel", onWheel);
      el.removeEventListener("touchstart", onTouchStart);
    };
  }, [frameRef, setView, stage]);

  const locate = (e: PointerEvent<HTMLDivElement>): Point => {
    const rect = e.currentTarget.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  };

  const setCursor = (cursor: CSSProperties["cursor"]) => {
    if (frameRef.current) frameRef.current.style.cursor = cursor ?? "";
  };

  const hoverCursor = (p: Point, pointerType: string): CSSProperties["cursor"] => {
    const id = lineAt(p, pointerType);
    if (id) return isVertical(id.edge) ? "ew-resize" : "ns-resize";
    return isFit(view) ? "default" : "grab";
  };

  const startPinch = (): void => {
    const [a, b] = [...pointers.current.entries()];
    if (interaction.current.kind === "draggingLine") onDraggingChange(false);
    interaction.current = { kind: "pinching", pointerIds: [a[0], b[0]], from: [a[1], b[1]], startView: view };
  };

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    const p = locate(e);
    pointers.current.set(e.pointerId, p);
    e.currentTarget.setPointerCapture(e.pointerId);
    e.currentTarget.focus({ preventScroll: true });
    if (pointers.current.size === 2) return startPinch();
    if (pointers.current.size > 2) return;

    const tap = { at: p, time: e.timeStamp };
    const id = lineAt(p, e.pointerType);
    if (id) {
      e.preventDefault();
      const grabbed = screenToImage(view, stage, p);
      onSelect(id);
      onDraggingChange(true);
      interaction.current = {
        kind: "draggingLine",
        pointerId: e.pointerId,
        id,
        offset: lines[id.ring][id.edge] - (isVertical(id.edge) ? grabbed.x : grabbed.y),
        tap,
      };
    } else {
      interaction.current = { kind: "panning", pointerId: e.pointerId, origin: p, startView: view, tap };
      if (!isFit(view)) setCursor("grabbing");
    }
  };

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const p = locate(e);
    if (!pointers.current.has(e.pointerId)) {
      if (e.pointerType === "mouse") setCursor(hoverCursor(p, e.pointerType));
      return;
    }
    pointers.current.set(e.pointerId, p);
    const current = interaction.current;
    switch (current.kind) {
      case "draggingLine": {
        if (e.pointerId !== current.pointerId) return;
        const at = screenToImage(view, stage, p);
        onMoveLine(current.id, (isVertical(current.id.edge) ? at.x : at.y) + current.offset);
        return;
      }
      case "panning":
        if (e.pointerId !== current.pointerId) return;
        setView(panBy(current.startView, stage, p.x - current.origin.x, p.y - current.origin.y));
        return;
      case "pinching": {
        const [a, b] = current.pointerIds.map((id) => pointers.current.get(id));
        if (a && b) setView(pinchView(current.startView, stage, current.from, [a, b]));
        return;
      }
      case "idle":
        return;
    }
  };

  /** A quick, still press: two in a row near each other toggle 4x there / fit. */
  const registerTap = (tap: Tap, e: PointerEvent<HTMLDivElement>) => {
    const p = locate(e);
    if (e.timeStamp - tap.time > TAP_MS || distance(p, tap.at) > TAP_SLOP_PX) return;
    const previous = lastTap.current;
    if (previous && tap.time - previous.time < DOUBLE_TAP_MS && distance(previous.at, p) < DOUBLE_TAP_SLOP_PX) {
      lastTap.current = null;
      setView((v) => (v.zoom >= DOUBLE_TAP_ZOOM - 0.01 ? { ...v, zoom: 1 } : zoomAt(v, stage, DOUBLE_TAP_ZOOM, p)));
    } else {
      lastTap.current = { at: p, time: e.timeStamp };
    }
  };

  const onPointerEnd = (e: PointerEvent<HTMLDivElement>) => {
    if (!pointers.current.delete(e.pointerId)) return;
    const current = interaction.current;
    const lifted = e.type === "pointerup";
    switch (current.kind) {
      case "draggingLine":
      case "panning":
        if (e.pointerId !== current.pointerId) return;
        interaction.current = IDLE;
        if (current.kind === "draggingLine") onDraggingChange(false);
        if (lifted && current.tap) registerTap(current.tap, e);
        break;
      case "pinching": {
        const rest = current.pointerIds.find((id) => id !== e.pointerId);
        const at = rest === undefined ? undefined : pointers.current.get(rest);
        // The finger left on the glass carries on as a pan from here.
        interaction.current =
          rest !== undefined && at
            ? { kind: "panning", pointerId: rest, origin: at, startView: view, tap: null }
            : IDLE;
        break;
      }
      case "idle":
        break;
    }
    if (e.pointerType === "mouse") setCursor(hoverCursor(locate(e), e.pointerType));
  };

  const ratios = centeringFromLines(lines);
  const borders = borderWidths(lines);
  const topLeft = toScreen({ x: lines.outer.left, y: lines.outer.top });
  const bottomRight = toScreen({ x: lines.outer.right, y: lines.outer.bottom });
  const innerTopLeft = toScreen({ x: lines.inner.left, y: lines.inner.top });
  const innerBottomRight = toScreen({ x: lines.inner.right, y: lines.inner.bottom });
  const imageOrigin = toScreen({ x: 0, y: 0 });
  const scale = pxPerImagePx(view, stage);
  const rendering = imageRenderingFor(scale, window.devicePixelRatio);

  const label = (edge: Edge, share: number) => ({ edge, px: borders[edge], share });

  return (
    <div
      ref={frameRef}
      tabIndex={0}
      aria-label={`${sideName} of the card — drag a line to move it, pinch or double-tap to zoom`}
      className="relative mx-auto w-full select-none overflow-hidden rounded-sm bg-black outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
      style={{
        aspectRatio: `${width} / ${height}`,
        maxWidth: `calc(${FRAME_MAX_HEIGHT} * ${width / height})`,
        touchAction: isFit(view) ? "manipulation" : "none",
        WebkitTouchCallout: "none",
      }}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerEnd}
      onPointerCancel={onPointerEnd}
      onContextMenu={(e) => e.preventDefault()}
    >
      {frameW > 0 && (
        <>
          <img
            src={side.image_url}
            alt=""
            draggable={false}
            className="pointer-events-none absolute max-w-none"
            style={{
              left: imageOrigin.x,
              top: imageOrigin.y,
              width: frameW * view.zoom,
              height: frameH * view.zoom,
              imageRendering: rendering,
            }}
          />
          <svg width={frameW} height={frameH} className="pointer-events-none absolute inset-0" aria-hidden>
            <path
              d={`M${topLeft.x} ${topLeft.y}H${bottomRight.x}V${bottomRight.y}H${topLeft.x}Z M${innerTopLeft.x} ${innerTopLeft.y}H${innerBottomRight.x}V${innerBottomRight.y}H${innerTopLeft.x}Z`}
              fill={BAND_FILL}
              fillRule="evenodd"
            />
            {LINE_IDS.map((id) => {
              const value = lines[id.ring][id.edge];
              const s = toScreen({ x: value, y: value });
              const coords = isVertical(id.edge)
                ? { x1: s.x, x2: s.x, y1: 0, y2: frameH }
                : { x1: 0, x2: frameW, y1: s.y, y2: s.y };
              const active = sameLine(selected, id);
              return (
                <g key={`${id.ring}-${id.edge}`}>
                  {active && <line {...coords} stroke={RING_STROKE[id.ring]} strokeWidth={7} strokeOpacity={0.25} />}
                  <line
                    {...coords}
                    stroke={RING_STROKE[id.ring]}
                    strokeWidth={1}
                    strokeOpacity={active ? 1 : 0.85}
                    shapeRendering="crispEdges"
                  />
                </g>
              );
            })}
          </svg>
          <BorderLabel {...label("left", ratios.lr[0])} at={innerTopLeft} end={innerBottomRight} frameH={frameH} />
          <BorderLabel {...label("right", ratios.lr[1])} at={innerTopLeft} end={innerBottomRight} frameH={frameH} />
          <BorderLabel {...label("top", ratios.tb[0])} at={innerTopLeft} end={innerBottomRight} frameH={frameH} />
          <BorderLabel {...label("bottom", ratios.tb[1])} at={innerTopLeft} end={innerBottomRight} frameH={frameH} />
        </>
      )}
    </div>
  );
}

/**
 * A border's width, pinned just inside the magenta line on its side (over the
 * artwork rather than the often thin band), midway along the visible frame.
 * `at`/`end` are the inner box's top-left and bottom-right in frame px.
 */
function BorderLabel({
  edge,
  px,
  share,
  at,
  end,
  frameH,
}: {
  edge: Edge;
  px: number;
  share: number;
  at: Point;
  end: Point;
  frameH: number;
}) {
  const pos: Record<Edge, CSSProperties> = {
    left: { left: at.x + 4, top: frameH / 2, transform: "translateY(-50%)" },
    right: { left: end.x - 4, top: frameH / 2, transform: "translate(-100%, -50%)" },
    top: { top: at.y + 4, left: "50%", transform: "translateX(-50%)" },
    bottom: { top: end.y - 4, left: "50%", transform: "translate(-50%, -100%)" },
  };
  return (
    <span
      className="pointer-events-none absolute whitespace-nowrap rounded bg-black/60 px-1 py-px font-mono text-[10px] tabular-nums text-white"
      style={pos[edge]}
    >
      {Math.round(px)}px · {Math.round(share)}%
    </span>
  );
}
