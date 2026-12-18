/**
 * Geometry for the identity strip — the magnified band under the match panel's
 * two cards, showing the same sliver of each so the set code and collector
 * number can be read side by side.
 *
 * Everything here works in *card* space: a point is a fraction of the card
 * face, not of the image it happens to be printed on. That is what lets one
 * focal point drive both panes. A catalog image is the card and nothing else,
 * but a scan is a card sitting somewhere in a frame, slightly off square, and
 * both of those vary per scan. `quad` is the card's measured corners in its
 * image (GET /session-store/scan-card-quad), and mapping through it is what
 * keeps the two panes pointed at the same place.
 *
 * Corners rather than a bounding box because the tilt matters twice over: the
 * box of a card that is 1.3° off square is over 1% taller than the card, and
 * across the width of the strip that same tilt walks a line of text about a
 * third of its own height off level. The strip counter-rotates by the measured
 * angle, so a crooked scan reads as straight as the catalog image beside it.
 */

export interface Point {
  x: number;
  y: number;
}

/** The card's corners within its image, clockwise from top-left, as fractions. */
export interface CardQuad {
  tl: Point;
  tr: Point;
  br: Point;
  bl: Point;
}

/** For images that are already nothing but the card — every catalog image. */
export const FULL_CARD_QUAD: CardQuad = {
  tl: { x: 0, y: 0 },
  tr: { x: 1, y: 0 },
  br: { x: 1, y: 1 },
  bl: { x: 0, y: 1 },
};

/**
 * An affine from catalog card space to scan card space, both normalised 0..1
 * (GET /session-store/scan-match-alignment).
 *
 * The quad gets the two panes to within ~0.6% of the card of each other, which
 * is nothing at whole-card size and about a line of text at 3x. This is the
 * measured remainder: `scan = A · catalog + t`.
 */
export interface CardAffine {
  a: number;
  b: number;
  tx: number;
  c: number;
  d: number;
  ty: number;
}

const IDENTITY_AFFINE: CardAffine = { a: 1, b: 0, tx: 0, c: 0, d: 1, ty: 0 };

/** Server shape: two rows of [a, b, tx]. */
export function affineFromRows(rows: [number, number, number][]): CardAffine {
  const [[a, b, tx], [c, d, ty]] = rows;
  return { a, b, tx, c, d, ty };
}

export interface Focal {
  /** Fraction across the card face, 0 = left edge. */
  x: number;
  /** Fraction down the card face, 0 = top edge. */
  y: number;
}

/**
 * The bottom-left identity line. MTG prints `022/289 C` over `TSR • EN` there,
 * and modern Pokemon prints its collector number at y 0.945–0.995, x 0.01–0.30
 * (preprocessing.crop_set_number_region) — near enough to the same place that
 * one default serves both. Older Pokemon frames put the number bottom-*right*;
 * panning reaches it, which is why the strip pans at all.
 *
 * y was measured, not read off the OCR crop boxes: those are deliberately
 * generous, and centering on one clips a line.
 */
export const DEFAULT_STRIP_FOCAL: Focal = { x: 0.17, y: 0.957 };

export const DEFAULT_STRIP_ZOOM = 3;
export const MIN_STRIP_ZOOM = 1.5;
export const MAX_STRIP_ZOOM = 6;

export interface StripLayout {
  /** Absolute-positioned <img> geometry, in CSS px within the strip frame. */
  width: number;
  height: number;
  left: number;
  top: number;
  /** Counter-rotation that levels the card, in degrees, about `origin`. */
  rotation: number;
  /** transform-origin — the focal point, in the image's own scaled px. */
  origin: Point;
  /** The card's own on-screen size — the scale a drag has to be read against. */
  cardW: number;
  cardH: number;
  /** The frame this was laid out for — what `panFocal` clamps against. */
  frameH: number;
  /** The shared focal actually used, after clamping — still in catalog space. */
  focal: Focal;
  /** The card's outline in the image's own scaled px — everything else is frame. */
  clipPolygon: Point[];
}

const scalePoint = (p: Point, w: number, h: number): Point => ({ x: p.x * w, y: p.y * h });
const lerp = (a: Point, b: Point, t: number): Point => ({ x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t });
const distance = (a: Point, b: Point) => Math.hypot(b.x - a.x, b.y - a.y);
const clamp01 = (v: number) => Math.min(1, Math.max(0, v));

/**
 * Hold the aim far enough from the card's edges that the frame stays on the
 * card — vertically only.
 *
 * The frame sits inside the card on an axis when `focal ∈ [f/2, 1 - f/2]` for
 * `f = frame / card`. On y that costs nothing worth having: at 1.5x it pulls
 * the default 0.957 to ~0.949, moving the view up a few px and removing the
 * dead band under the card, and by 3x it does not bind at all.
 *
 * On x it is not worth having, so x is deliberately left alone. The strip is
 * ~4.7x wider than it is tall, so the same rule at 1.5x would force `focal.x`
 * from 0.17 to 0.333 — off the collector number entirely, which
 * `crop_set_number_region` puts at x 0.01–0.30. Aiming at a bottom *corner* at
 * low zoom therefore does put the card's left edge inside the frame, but it now
 * does so identically in both panes and in the same neutral colour, which is
 * the consistency the strip is for.
 */
export function clampStripFocal(focal: Focal, frameH: number, cardH: number): Focal {
  const h = frameH / cardH;
  return {
    x: clamp01(focal.x),
    y: h >= 1 ? 0.5 : Math.min(1 - h / 2, Math.max(h / 2, focal.y)),
  };
}

/**
 * Place an image inside the strip frame so `focal` lands dead center, level.
 *
 * Sizing the image explicitly (rather than object-contain plus a transform)
 * keeps this arithmetic honest: no letterbox bars to back out of, and no
 * translate percentages, which resolve against the element and not the frame.
 */
export function computeStripLayout({
  frameW,
  frameH,
  naturalW,
  naturalH,
  quad,
  focal,
  zoom,
  alignment,
}: {
  frameW: number;
  frameH: number;
  naturalW: number;
  naturalH: number;
  quad: CardQuad;
  focal: Focal;
  zoom: number;
  /**
   * Only the scan pane has one, and only when the server could fit it: the
   * catalog image *is* the card space the focal is defined in.
   */
  alignment?: CardAffine | null;
}): StripLayout {
  const align = alignment ?? IDENTITY_AFFINE;
  const tl = scalePoint(quad.tl, naturalW, naturalH);
  const tr = scalePoint(quad.tr, naturalW, naturalH);
  const br = scalePoint(quad.br, naturalW, naturalH);
  const bl = scalePoint(quad.bl, naturalW, naturalH);

  // Average opposing edges: the two disagree only by the slight perspective of
  // a card not lying perfectly flat, which is well under a pixel of text.
  // Scaled by the alignment, so both panes magnify the *printing* by the same
  // amount even where the measured quad is a percent generous.
  const cardWpx = Math.max(((distance(tl, tr) + distance(bl, br)) / 2) * align.a, 1);
  const cardHpx = Math.max(((distance(tl, bl) + distance(tr, br)) / 2) * align.d, 1);

  // Zoom is defined against the card, not the image, so the same zoom means the
  // same magnification in a padded scan and an unpadded catalog image alike.
  const cardW = zoom * frameW;
  const scale = cardW / cardWpx;
  const cardH = cardHpx * scale;

  // The focal is shared, and it is defined in the catalog's card space; only
  // this pane converts, and only if it was given the conversion.
  const clamped = clampStripFocal(focal, frameH, cardH);
  const aim = {
    x: align.a * clamped.x + align.b * clamped.y + align.tx,
    y: align.c * clamped.x + align.d * clamped.y + align.ty,
  };

  // The focal point, found by walking the quad's own edges rather than a
  // bounding box — on a tilted card those are not the same place.
  const focalPx = lerp(lerp(tl, tr, aim.x), lerp(bl, br, aim.x), aim.y);
  const origin = { x: focalPx.x * scale, y: focalPx.y * scale };

  // Level against the card's horizontal *at the row being looked at*, not its
  // top edge. Detection puts the two edges up to 1.5° apart, and the identity
  // line sits at the far end of the card from the top edge — leveling by the
  // top there leaves the text visibly climbing across the strip.
  const rowDir = lerp({ x: tr.x - tl.x, y: tr.y - tl.y }, { x: br.x - bl.x, y: br.y - bl.y }, aim.y);
  // Plus whatever the alignment says the quad's own horizontal is still off by:
  // a level catalog row maps to (a, c) in card fractions, which is this angle in
  // pixels. A median 0.32° is ~2.5px of climb across the strip's width.
  const alignRotation = Math.atan2(align.c * (cardHpx / cardWpx), align.a);
  const rotation = ((Math.atan2(rowDir.y, rowDir.x) + alignRotation) * 180) / Math.PI;

  return {
    width: naturalW * scale,
    height: naturalH * scale,
    left: frameW / 2 - origin.x,
    top: frameH / 2 - origin.y,
    rotation: -rotation,
    origin,
    cardW,
    cardH,
    frameH,
    focal: clamped,
    // Clip to the card so a scan can never show its backdrop where the catalog
    // image beside it has run out of picture. `clip-path` resolves in the
    // element's own box, before `transform`, so this rotates with the image and
    // lands on the card rather than on an axis-aligned box around it.
    clipPolygon: [tl, tr, br, bl].map((p) => ({ x: p.x * scale, y: p.y * scale })),
  };
}

/**
 * Drag the card under the strip: moving the pointer right by `dxPx` should
 * carry the image right by `dxPx`, which walks the focal point left.
 *
 * The image is drawn levelled, so screen axes and card axes already agree and
 * the rotation needs no undoing here. Clamped the same way the layout is, so a
 * drag stops where the view stops rather than running on invisibly.
 */
export function panFocal(focal: Focal, dxPx: number, dyPx: number, layout: StripLayout): Focal {
  return clampStripFocal(
    { x: focal.x - dxPx / layout.cardW, y: focal.y - dyPx / layout.cardH },
    layout.frameH,
    layout.cardH
  );
}

export function clampZoom(zoom: number): number {
  return Math.min(MAX_STRIP_ZOOM, Math.max(MIN_STRIP_ZOOM, zoom));
}

/** Server shape: four [x, y] pairs, clockwise from top-left. */
export function quadFromPairs(pairs: [number, number][]): CardQuad {
  const [tl, tr, br, bl] = pairs.map(([x, y]) => ({ x, y }));
  return { tl, tr, br, bl };
}
