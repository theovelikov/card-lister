import {
  centeringFromLines,
  centeringPassProb,
  centeringVerdict,
  clampLines,
  formatRatio,
  moveLine,
  psaCenteringGrade,
} from "@/lib/grader/centering";
import type { Lines } from "@/types/grader";
import { describe, expect, it } from "vitest";

// 600x840 card: 30px border left, 20px right; 40px top, 40px bottom.
const LINES: Lines = {
  outer: { left: 0, top: 0, right: 600, bottom: 840 },
  inner: { left: 30, top: 40, right: 580, bottom: 800 },
};

describe("centeringFromLines", () => {
  it("measures each axis as border share in left/right, top/bottom order", () => {
    const c = centeringFromLines(LINES);
    expect(c.lr[0]).toBeCloseTo(60);
    expect(c.lr[1]).toBeCloseTo(40);
    expect(c.tb).toEqual([50, 50]);
    expect(c.worst).toBeCloseTo(60);
  });

  it("treats a zero-width border pair as perfectly centred", () => {
    const flat: Lines = { outer: LINES.outer, inner: { ...LINES.outer } };
    expect(centeringFromLines(flat).lr).toEqual([50, 50]);
  });
});

describe("psaCenteringGrade", () => {
  it("applies the front thresholds inclusively", () => {
    expect(psaCenteringGrade(55, null)).toBe(10);
    expect(psaCenteringGrade(55.1, null)).toBe(9);
    expect(psaCenteringGrade(65, null)).toBe(8);
    expect(psaCenteringGrade(70, null)).toBe(7);
    expect(psaCenteringGrade(70.5, null)).toBe(6);
  });

  it("is capped by the looser back standard", () => {
    expect(psaCenteringGrade(52, 75)).toBe(10);
    expect(psaCenteringGrade(52, 80)).toBe(9);
    expect(psaCenteringGrade(52, 91)).toBe(6);
    expect(psaCenteringGrade(62, 70)).toBe(8);
  });
});

describe("formatRatio", () => {
  it("keeps measured order and sums to 100", () => {
    expect(formatRatio([57.6, 42.4])).toBe("58/42");
    expect(formatRatio([41.5, 58.5])).toBe("42/58");
    expect(formatRatio([50.5, 49.5])).toBe("51/49");
  });
});

describe("clampLines", () => {
  it("leaves valid lines untouched", () => {
    expect(clampLines(LINES, 600, 840)).toEqual(LINES);
  });

  it("pulls lines into the image and keeps outer outside inner by 1px", () => {
    const bad: Lines = {
      outer: { left: -10, top: 50, right: 700, bottom: 900 },
      inner: { left: -5, top: 20, right: 650, bottom: 845 },
    };
    expect(clampLines(bad, 600, 840)).toEqual({
      outer: { left: 0, top: 50, right: 600, bottom: 840 },
      inner: { left: 1, top: 51, right: 599, bottom: 839 },
    });
  });
});

describe("moveLine", () => {
  it("stops a dragged line at its neighbour instead of crossing it", () => {
    expect(moveLine(LINES, { ring: "inner", edge: "left" }, -100, 600, 840).inner.left).toBe(1);
    expect(moveLine(LINES, { ring: "outer", edge: "right" }, 400, 600, 840).outer.right).toBe(581);
    expect(moveLine(LINES, { ring: "outer", edge: "bottom" }, 2000, 600, 840).outer.bottom).toBe(840);
  });
});

describe("centeringVerdict", () => {
  // 710 px wide card, 25 px left / 31 px right border: 44.6/55.4, like a slab photo at ~11 px/mm.
  const lines = {
    outer: { left: 0, top: 0, right: 710, bottom: 992 },
    inner: { left: 25, top: 30, right: 679, bottom: 962 },
  };
  it("reads a measurement within line error of 55/45 as borderline, not a fail", () => {
    const p = centeringPassProb("front", lines, 1, 10);
    expect(p).toBeGreaterThan(0.3);
    expect(p).toBeLessThan(0.6);
    expect(centeringVerdict(p)).toBe("borderline");
    expect(centeringVerdict(centeringPassProb("front", lines, 1, 9))).toBe("pass");
  });
});
