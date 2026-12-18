/**
 * Zoom/pan math for the centering editor's card view. Pure functions only, so
 * the pointer handling can stay thin and the mapping can be tested exactly.
 *
 * The frame always has the image's aspect ratio, so a view is stored as a
 * zoom plus the image point at the frame's centre. That makes it independent
 * of the frame's on-screen size: a resize or rotation keeps the same region.
 */

export interface Point {
  readonly x: number;
  readonly y: number;
}

/** The image (in image px) and the width it renders at when fitted (in screen px). */
export interface Stage {
  readonly imageWidth: number;
  readonly imageHeight: number;
  readonly frameWidth: number;
}

/** `zoom` 1 = whole image fits the frame; (cx, cy) = image point at the frame centre. */
export interface View {
  readonly zoom: number;
  readonly cx: number;
  readonly cy: number;
}

export const MIN_ZOOM = 1;
export const MAX_ZOOM = 12;

const clamp = (v: number, min: number, max: number) => Math.min(max, Math.max(min, v));

/** Screen px per image px at this view. */
export const pxPerImagePx = (view: View, stage: Stage) => (stage.frameWidth / stage.imageWidth) * view.zoom;

const frameHalf = (stage: Stage): Point => ({
  x: stage.frameWidth / 2,
  y: (stage.frameWidth * stage.imageHeight) / stage.imageWidth / 2,
});

/** The whole image, centred. */
export const fitView = (stage: Stage): View => ({
  zoom: MIN_ZOOM,
  cx: stage.imageWidth / 2,
  cy: stage.imageHeight / 2,
});

export const isFit = (view: View) => view.zoom <= MIN_ZOOM + 1e-6;

/**
 * How far (screen px) a zoomed view may pan past the image edge, so a line
 * sitting on the edge (a cut line at x = 0) isn't half-clipped by the frame
 * and its grab area stays on screen.
 */
export const OVERSCROLL_PX = 24;

/**
 * Clamp zoom to [MIN_ZOOM, MAX_ZOOM] and the centre so the view stays on the
 * image (plus OVERSCROLL_PX of margin once zoomed; a fitted view is centred).
 */
export function clampView(view: View, stage: Stage): View {
  const zoom = clamp(view.zoom, MIN_ZOOM, MAX_ZOOM);
  const k = (stage.frameWidth / stage.imageWidth) * zoom;
  const margin = isFit({ ...view, zoom }) || k <= 0 ? 0 : OVERSCROLL_PX / k;
  const halfW = stage.imageWidth / (2 * zoom) - margin;
  const halfH = stage.imageHeight / (2 * zoom) - margin;
  return {
    zoom,
    cx: clamp(view.cx, halfW, stage.imageWidth - halfW),
    cy: clamp(view.cy, halfH, stage.imageHeight - halfH),
  };
}

/** Image px -> frame-relative screen px. */
export function imageToScreen(view: View, stage: Stage, p: Point): Point {
  const k = pxPerImagePx(view, stage);
  const half = frameHalf(stage);
  return { x: (p.x - view.cx) * k + half.x, y: (p.y - view.cy) * k + half.y };
}

/** Frame-relative screen px -> image px. */
export function screenToImage(view: View, stage: Stage, s: Point): Point {
  const k = pxPerImagePx(view, stage);
  const half = frameHalf(stage);
  return { x: (s.x - half.x) / k + view.cx, y: (s.y - half.y) / k + view.cy };
}

/** A view at `zoom` that puts image point `target` under screen point `anchor` (clamped). */
function placeAt(stage: Stage, zoom: number, target: Point, anchor: Point): View {
  const z = clamp(zoom, MIN_ZOOM, MAX_ZOOM);
  const k = (stage.frameWidth / stage.imageWidth) * z;
  const half = frameHalf(stage);
  return clampView({ zoom: z, cx: target.x - (anchor.x - half.x) / k, cy: target.y - (anchor.y - half.y) / k }, stage);
}

/** Zoom to `zoom`, keeping the image point under screen point `anchor` fixed. */
export function zoomAt(view: View, stage: Stage, zoom: number, anchor: Point): View {
  return placeAt(stage, zoom, screenToImage(view, stage, anchor), anchor);
}

/** Zoom to `zoom` with image point `target` at the frame centre (as near as the image edge allows). */
export function centerOn(stage: Stage, zoom: number, target: Point): View {
  return placeAt(stage, zoom, target, frameHalf(stage));
}

/** Move the image by (dx, dy) screen px, as if dragged. */
export function panBy(view: View, stage: Stage, dx: number, dy: number): View {
  const k = pxPerImagePx(view, stage);
  return clampView({ ...view, cx: view.cx - dx / k, cy: view.cy - dy / k }, stage);
}

const midpoint = (a: Point, b: Point): Point => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);

/**
 * Two-finger pinch: from the view at gesture start and the fingers' start and
 * current screen positions, scale by the change in finger spread and keep the
 * image point under the start midpoint under the current midpoint (so moving
 * both fingers together pans).
 */
export function pinchView(start: View, stage: Stage, from: readonly [Point, Point], to: readonly [Point, Point]): View {
  const spread = distance(...from);
  const zoom = spread > 0 ? start.zoom * (distance(...to) / spread) : start.zoom;
  return placeAt(stage, zoom, screenToImage(start, stage, midpoint(...from)), midpoint(...to));
}

/**
 * Nearest-neighbour sampling once each image px covers at least this many
 * device px, so a zoomed edge shows the photo's true pixels (honest for
 * judging whitening); below that it would only alias, so stay smooth.
 */
export const PIXELATED_FROM_DEVICE_PX = 3;

export const imageRenderingFor = (screenPxPerImagePx: number, devicePixelRatio: number) =>
  screenPxPerImagePx * devicePixelRatio >= PIXELATED_FROM_DEVICE_PX ? "pixelated" : "auto";
