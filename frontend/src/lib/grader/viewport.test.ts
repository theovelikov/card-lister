import {
  centerOn,
  clampView,
  fitView,
  imageRenderingFor,
  imageToScreen,
  MAX_ZOOM,
  panBy,
  pinchView,
  screenToImage,
  zoomAt,
  type Stage,
} from "@/lib/grader/viewport";
import { describe, expect, it } from "vitest";

// 1000x1400 image rendered 250 screen px wide when fitted (0.25 screen px per image px).
const STAGE: Stage = { imageWidth: 1000, imageHeight: 1400, frameWidth: 250 };
const FIT = fitView(STAGE);

describe("screen <-> image mapping", () => {
  it("maps the fitted frame's corners onto the image's", () => {
    expect(imageToScreen(FIT, STAGE, { x: 0, y: 0 })).toEqual({ x: 0, y: 0 });
    expect(imageToScreen(FIT, STAGE, { x: 1000, y: 1400 })).toEqual({ x: 250, y: 350 });
  });

  it("round-trips and scales screen deltas by 1 / (zoom * fit scale)", () => {
    const view = { zoom: 4, cx: 300, cy: 900 };
    const s = { x: 17, y: 203 };
    const p = screenToImage(view, STAGE, s);
    expect(imageToScreen(view, STAGE, p).x).toBeCloseTo(s.x);
    expect(imageToScreen(view, STAGE, p).y).toBeCloseTo(s.y);
    // 10 screen px at 4x of a 0.25 fit scale = 10 image px.
    expect(screenToImage(view, STAGE, { x: s.x + 10, y: s.y }).x - p.x).toBeCloseTo(10);
  });
});

describe("clampView", () => {
  it("limits zoom to the allowed range and pins a fitted view to the centre", () => {
    expect(clampView({ zoom: 0.5, cx: 0, cy: 0 }, STAGE)).toEqual(FIT);
    expect(clampView({ zoom: 99, cx: 500, cy: 700 }, STAGE).zoom).toBe(MAX_ZOOM);
  });

  it("keeps a zoomed view on the image, give or take the overscroll margin", () => {
    // At 4x the view is 250x350 image px (1 screen px = 1 image px), so the
    // centre stops at (125, 1225) less the 24 px margin.
    expect(clampView({ zoom: 4, cx: 10, cy: 5000 }, STAGE)).toEqual({ zoom: 4, cx: 101, cy: 1249 });
  });
});

describe("zoomAt", () => {
  it("keeps the image point under the anchor fixed", () => {
    const anchor = { x: 180, y: 90 };
    const before = screenToImage(FIT, STAGE, anchor);
    const view = zoomAt(FIT, STAGE, 3, anchor);
    expect(view.zoom).toBe(3);
    expect(screenToImage(view, STAGE, anchor).x).toBeCloseTo(before.x);
    expect(screenToImage(view, STAGE, anchor).y).toBeCloseTo(before.y);
  });

  it("returns to the fitted view when zooming all the way out", () => {
    expect(zoomAt({ zoom: 6, cx: 900, cy: 100 }, STAGE, 1, { x: 10, y: 10 })).toEqual(FIT);
  });
});

describe("centerOn", () => {
  it("centres the target, or stops at the image edge", () => {
    expect(centerOn(STAGE, 6, { x: 500, y: 700 })).toEqual({ zoom: 6, cx: 500, cy: 700 });
    // 6x of a 0.25 fit = 1.5 screen px per image px, so the 24 px margin is 16 image px.
    const edge = centerOn(STAGE, 6, { x: 0, y: 700 });
    expect(edge.cx).toBeCloseTo(1000 / 12 - 16);
  });
});

describe("panBy", () => {
  it("moves the image with the finger", () => {
    const view = { zoom: 4, cx: 500, cy: 700 };
    // Dragging right 20 screen px shows 20 image px further left (1 screen px = 1 image px at 4x).
    expect(panBy(view, STAGE, 20, -8)).toEqual({ zoom: 4, cx: 480, cy: 708 });
  });
});

describe("pinchView", () => {
  it("scales by the change in finger spread around the midpoint", () => {
    const from = [
      { x: 100, y: 150 },
      { x: 150, y: 150 },
    ] as const;
    const to = [
      { x: 75, y: 150 },
      { x: 175, y: 150 },
    ] as const;
    const view = pinchView(FIT, STAGE, from, to);
    expect(view.zoom).toBeCloseTo(2);
    const mid = { x: 125, y: 150 };
    expect(screenToImage(view, STAGE, mid).x).toBeCloseTo(screenToImage(FIT, STAGE, mid).x);
    expect(screenToImage(view, STAGE, mid).y).toBeCloseTo(screenToImage(FIT, STAGE, mid).y);
  });

  it("pans when both fingers move together", () => {
    const start = { zoom: 4, cx: 500, cy: 700 };
    const from = [
      { x: 50, y: 50 },
      { x: 100, y: 50 },
    ] as const;
    const to = [
      { x: 60, y: 40 },
      { x: 110, y: 40 },
    ] as const;
    expect(pinchView(start, STAGE, from, to)).toEqual(panBy(start, STAGE, 10, -10));
  });
});

describe("imageRenderingFor", () => {
  it("shows true pixels only once each image px spans 3+ device px", () => {
    expect(imageRenderingFor(1, 3)).toBe("pixelated");
    expect(imageRenderingFor(1.4, 2)).toBe("auto");
    expect(imageRenderingFor(0.5, 3)).toBe("auto");
  });
});
