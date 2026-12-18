import {
  affineFromRows,
  clampStripFocal,
  clampZoom,
  computeStripLayout,
  DEFAULT_STRIP_FOCAL,
  FULL_CARD_QUAD,
  panFocal,
  quadFromPairs,
  type CardQuad,
  type Focal,
  type StripLayout,
} from "@/lib/identityStrip";
import { describe, expect, it } from "vitest";

const FRAME = { frameW: 200, frameH: 100 };
const CARD_IMAGE = { naturalW: 500, naturalH: 700 };

/**
 * Where the focal point actually lands in the frame — the same walk along the
 * quad's edges the layout does, then through the layout's own rotation.
 */
function focalPoint(layout: StripLayout, quad: CardQuad, focal: Focal, naturalW: number, naturalH: number) {
  const lerp = (a: { x: number; y: number }, b: { x: number; y: number }, t: number) => ({
    x: a.x + (b.x - a.x) * t,
    y: a.y + (b.y - a.y) * t,
  });
  const px = (p: { x: number; y: number }) => ({ x: p.x * naturalW, y: p.y * naturalH });
  const top = lerp(px(quad.tl), px(quad.tr), focal.x);
  const bottom = lerp(px(quad.bl), px(quad.br), focal.x);
  const point = lerp(top, bottom, focal.y);
  const scale = layout.width / naturalW;
  // Rotation is about the focal point itself, so it never moves it.
  return { x: layout.left + point.x * scale, y: layout.top + point.y * scale };
}

/**
 * A card filling 90% of the image, rotated by `deg`. Built in pixels and then
 * divided down, because a rotation in fraction space isn't one in pixel space
 * unless the image happens to be square.
 */
function tiltedQuad(deg: number, naturalW = CARD_IMAGE.naturalW, naturalH = CARD_IMAGE.naturalH): CardQuad {
  const rad = (deg * Math.PI) / 180;
  const [hw, hh] = [(naturalW * 0.9) / 2, (naturalH * 0.9) / 2];
  const corners: [number, number][] = [
    [-hw, -hh],
    [hw, -hh],
    [hw, hh],
    [-hw, hh],
  ];
  return quadFromPairs(
    corners.map(([x, y]): [number, number] => [
      (naturalW / 2 + (x * Math.cos(rad) - y * Math.sin(rad))) / naturalW,
      (naturalH / 2 + (x * Math.sin(rad) + y * Math.cos(rad))) / naturalH,
    ])
  );
}

describe("computeStripLayout", () => {
  it("centers the focal point in the frame", () => {
    const layout = computeStripLayout({
      ...FRAME,
      ...CARD_IMAGE,
      quad: FULL_CARD_QUAD,
      focal: DEFAULT_STRIP_FOCAL,
      zoom: 3,
    });
    const point = focalPoint(layout, FULL_CARD_QUAD, layout.focal, CARD_IMAGE.naturalW, CARD_IMAGE.naturalH);
    expect(point.x).toBeCloseTo(100);
    expect(point.y).toBeCloseTo(50);
    expect(layout.rotation).toBeCloseTo(0);
  });

  it("centers the same card point when the card is offset inside its image", () => {
    const quad = quadFromPairs([
      [0.1, 0.05],
      [0.95, 0.05],
      [0.95, 0.98],
      [0.1, 0.98],
    ]);
    const layout = computeStripLayout({
      ...FRAME,
      naturalW: 600,
      naturalH: 800,
      quad,
      focal: DEFAULT_STRIP_FOCAL,
      zoom: 3,
    });
    const point = focalPoint(layout, quad, layout.focal, 600, 800);
    expect(point.x).toBeCloseTo(100);
    expect(point.y).toBeCloseTo(50);
  });

  it("levels a tilted scan and still centers the focal point", () => {
    // A degree of tilt is the common case, and the case a bounding box got wrong.
    const quad = tiltedQuad(1.3);
    const layout = computeStripLayout({
      ...FRAME,
      ...CARD_IMAGE,
      quad,
      focal: DEFAULT_STRIP_FOCAL,
      zoom: 3,
    });
    expect(layout.rotation).toBeLessThan(0); // counter-rotates the tilt away
    const point = focalPoint(layout, quad, layout.focal, CARD_IMAGE.naturalW, CARD_IMAGE.naturalH);
    expect(point.x).toBeCloseTo(100);
    expect(point.y).toBeCloseTo(50);
  });

  it("levels against the row it is aimed at, not the top edge", () => {
    // Detection puts the top and bottom edges up to 1.5° apart. Looking at the
    // bottom line of a card, the bottom edge is the one that has to come level.
    const quad = quadFromPairs([
      [0.05, 0.05],
      [0.95, 0.05], // top edge level
      [0.95, 0.93],
      [0.05, 0.97], // bottom edge tilted ~2°
    ]);
    // 0.1/0.9 rather than 0/1 so the clamp has nothing to do and this keeps
    // testing levelling.
    const atTop = computeStripLayout({ ...FRAME, ...CARD_IMAGE, quad, focal: { x: 0.5, y: 0.1 }, zoom: 3 });
    const atBottom = computeStripLayout({ ...FRAME, ...CARD_IMAGE, quad, focal: { x: 0.5, y: 0.9 }, zoom: 3 });
    expect(Math.abs(atTop.rotation)).toBeLessThan(0.5);
    expect(Math.abs(atBottom.rotation)).toBeGreaterThan(1);
  });

  it("measures the card along its own edges, not its bounding box", () => {
    // The bounding box of a tilted card is wider than the card, so scaling off
    // it would magnify a crooked scan less than the straight one beside it.
    const straight = computeStripLayout({
      ...FRAME,
      ...CARD_IMAGE,
      quad: tiltedQuad(0),
      focal: DEFAULT_STRIP_FOCAL,
      zoom: 3,
    });
    const tilted = computeStripLayout({
      ...FRAME,
      ...CARD_IMAGE,
      quad: tiltedQuad(2),
      focal: DEFAULT_STRIP_FOCAL,
      zoom: 3,
    });
    expect(tilted.width).toBeCloseTo(straight.width, 1);
    expect(tilted.cardH).toBeCloseTo(straight.cardH, 1);
  });

  it("magnifies the card, not the image, so padding does not change scale", () => {
    const unpadded = computeStripLayout({
      ...FRAME,
      ...CARD_IMAGE,
      quad: FULL_CARD_QUAD,
      focal: DEFAULT_STRIP_FOCAL,
      zoom: 3,
    });
    const padded = computeStripLayout({
      ...FRAME,
      naturalW: 625,
      naturalH: 875,
      quad: quadFromPairs([
        [0.1, 0.1],
        [0.9, 0.1],
        [0.9, 0.9],
        [0.1, 0.9],
      ]),
      focal: DEFAULT_STRIP_FOCAL,
      zoom: 3,
    });
    expect(padded.cardW).toBeCloseTo(unpadded.cardW);
    // The padded image is drawn larger than the frame's card so the card inside
    // it still comes out the same size.
    expect(padded.width).toBeGreaterThan(unpadded.width);
  });

  it("clips to the card, not to the image box", () => {
    // The scan's backdrop must not fill the frame where the catalog image
    // beside it has already run out of picture.
    const quad = tiltedQuad(2);
    const layout = computeStripLayout({ ...FRAME, ...CARD_IMAGE, quad, focal: DEFAULT_STRIP_FOCAL, zoom: 3 });
    const scale = layout.width / CARD_IMAGE.naturalW;
    const corners = [quad.tl, quad.tr, quad.br, quad.bl];
    expect(layout.clipPolygon).toHaveLength(4);
    layout.clipPolygon.forEach((p, i) => {
      expect(p.x).toBeCloseTo(corners[i].x * CARD_IMAGE.naturalW * scale);
      expect(p.y).toBeCloseTo(corners[i].y * CARD_IMAGE.naturalH * scale);
    });
    // A tilted card's corners are inset from the image box on both axes.
    expect(Math.min(...layout.clipPolygon.map((p) => p.x))).toBeGreaterThan(0);
    expect(Math.max(...layout.clipPolygon.map((p) => p.y))).toBeLessThan(layout.height);
  });

  it("scales linearly with zoom", () => {
    const at = (zoom: number) =>
      computeStripLayout({ ...FRAME, ...CARD_IMAGE, quad: FULL_CARD_QUAD, focal: DEFAULT_STRIP_FOCAL, zoom });
    expect(at(6).width).toBeCloseTo(at(3).width * 2);
    expect(at(6).cardH).toBeCloseTo(at(3).cardH * 2);
  });
});

describe("computeStripLayout with an alignment", () => {
  const base = { ...FRAME, ...CARD_IMAGE, quad: FULL_CARD_QUAD, focal: { x: 0.4, y: 0.6 }, zoom: 3 };
  const identity = affineFromRows([
    [1, 0, 0],
    [0, 1, 0],
  ]);

  it("changes nothing when the fit is the identity", () => {
    const plain = computeStripLayout(base);
    const aligned = computeStripLayout({ ...base, alignment: identity });
    expect(aligned).toEqual(plain);
  });

  it("aims at the corrected point, still dead center", () => {
    // The catalog says "0.6 down the card"; this scan's card sits 1% lower.
    const alignment = affineFromRows([
      [1, 0, 0],
      [0, 1, 0.01],
    ]);
    const aligned = computeStripLayout({ ...base, alignment });
    const plain = computeStripLayout(base);
    // The image slid up by exactly 1% of the card, so the point 1% further
    // down the scan is what now sits in the middle of the frame.
    expect(aligned.top).toBeCloseTo(plain.top - 0.01 * plain.cardH);
    const corrected = { x: base.focal.x, y: base.focal.y + 0.01 };
    const point = focalPoint(aligned, FULL_CARD_QUAD, corrected, CARD_IMAGE.naturalW, CARD_IMAGE.naturalH);
    expect(point.x).toBeCloseTo(100);
    expect(point.y).toBeCloseTo(50);
  });

  it("levels by the fit's own angle as well as the quad's", () => {
    // A rotation the quad could not see, because the quad is what measured it.
    const rad = (0.8 * Math.PI) / 180;
    const cardAspect = CARD_IMAGE.naturalW / CARD_IMAGE.naturalH;
    const alignment = affineFromRows([
      [Math.cos(rad), 0, 0],
      // c is in card fractions, so the pixel angle carries the aspect ratio.
      [Math.sin(rad) * cardAspect, Math.cos(rad), 0],
    ]);
    const aligned = computeStripLayout({ ...base, alignment });
    expect(aligned.rotation).toBeCloseTo(computeStripLayout(base).rotation - 0.8, 1);
  });
});

describe("panFocal", () => {
  const layout = computeStripLayout({
    ...FRAME,
    ...CARD_IMAGE,
    quad: FULL_CARD_QUAD,
    focal: { x: 0.5, y: 0.5 },
    zoom: 2,
  });

  it("moves the image with the pointer", () => {
    // Dragging right reveals what is to the left of the current focal point.
    const panned = panFocal({ x: 0.5, y: 0.5 }, layout.cardW / 4, 0, layout);
    expect(panned.x).toBeCloseTo(0.25);
    expect(panned.y).toBeCloseTo(0.5);
  });

  it("clamps to the card", () => {
    expect(panFocal({ x: 0.1, y: 0.5 }, layout.cardW, 0, layout).x).toBe(0);
    expect(panFocal({ x: 0.9, y: 0.5 }, -layout.cardW, 0, layout).x).toBe(1);
  });

  it("stops at the same bound the layout does", () => {
    // Dragging past the bottom of the card must not keep walking the focal
    // somewhere the view can no longer follow it to.
    const dragged = panFocal({ x: 0.5, y: 0.9 }, 0, -layout.cardH, layout);
    expect(dragged.y).toBeCloseTo(clampStripFocal({ x: 0.5, y: 1 }, layout.frameH, layout.cardH).y);
    expect(dragged.y).toBeLessThan(1);
  });
});

describe("clampStripFocal", () => {
  it("holds y inside the card and leaves x alone", () => {
    // 100px of frame against 840px of card: half a frame is 0.06 of the card.
    const clamped = clampStripFocal({ x: 0.02, y: 0.99 }, 100, 840);
    expect(clamped.y).toBeCloseTo(1 - 100 / 840 / 2);
    // x is deliberately unclamped: the collector number lives at x 0.01–0.30,
    // which a frame-width clamp would push out of reach at low zoom.
    expect(clamped.x).toBe(0.02);
  });
});

describe("clampZoom", () => {
  it("holds the zoom inside the usable range", () => {
    expect(clampZoom(0.2)).toBe(1.5);
    expect(clampZoom(99)).toBe(6);
    expect(clampZoom(3)).toBe(3);
  });
});
