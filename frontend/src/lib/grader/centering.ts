/**
 * Client-side centering math for the grader's line editor. Mirrors the
 * backend formula so the readout updates live while a line is dragged; the
 * server stays the source of truth once the lines are saved.
 */
import type { Box, Lines, PsaGrade, RatioPair, Side } from "@/types/grader";

export type Ring = keyof Lines;
export type Edge = keyof Box;

/** One of the eight draggable lines. */
export interface LineId {
  readonly ring: Ring;
  readonly edge: Edge;
}

export interface CenteringRatios {
  readonly lr: RatioPair;
  readonly tb: RatioPair;
  readonly worst: number;
}

/**
 * Max worst-side percentage PSA allows per grade (post-2025 standard): a PSA
 * 10 needs the front within 55/45 and the back within 75/25.
 */
export const CENTERING_LIMITS: Readonly<Record<Side, Readonly<Record<Exclude<PsaGrade, 6>, number>>>> = {
  front: { 10: 55, 9: 60, 8: 65, 7: 70 },
  back: { 10: 75, 9: 90, 8: 90, 7: 90 },
};

const GRADES_DESC = [10, 9, 8, 7] as const;

/** Border widths for one side, in image px. */
export function borderWidths(lines: Lines): Box {
  const { outer, inner } = lines;
  return {
    left: inner.left - outer.left,
    right: outer.right - inner.right,
    top: inner.top - outer.top,
    bottom: outer.bottom - inner.bottom,
  };
}

function split(a: number, b: number): RatioPair {
  const total = a + b;
  if (total <= 0) return [50, 50];
  const first = (a / total) * 100;
  return [first, 100 - first];
}

/** L/R and T/B ratios (percent of the border on each side) plus the worst of the four. */
export function centeringFromLines(lines: Lines): CenteringRatios {
  const w = borderWidths(lines);
  const lr = split(w.left, w.right);
  const tb = split(w.top, w.bottom);
  return { lr, tb, worst: Math.max(...lr, ...tb) };
}

/** How a side's centering reads for one grade: PSA judges by eye, so near the limit it's a coin flip. */
export type CenteringVerdict = "pass" | "borderline" | "fail";

// Mirrors grade.py: ~2 px line error in ratio points, inflated by 1/confidence,
// plus ~1 point of grader eyeballing; verdict bands on P(within the limit).
const LINE_ERROR_PX = 2;
const GRADER_SIGMA = 1;
const MIN_CONFIDENCE = 0.1;
const CLEAR = 0.8;
const MARGINAL = 0.2;

/** Standard normal CDF (Abramowitz-Stegun 7.1.26 erf, |error| < 1.5e-7). */
function phi(x: number): number {
  const z = Math.abs(x) / Math.SQRT2;
  const t = 1 / (1 + 0.3275911 * z);
  const poly = t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429))));
  const erf = 1 - poly * Math.exp(-z * z);
  return 0.5 * (1 + Math.sign(x) * erf);
}

/** P(this side's true centering is within PSA's limit for ``grade``), as the backend computes it. */
export function centeringPassProb(side: Side, lines: Lines, confidence: number, grade: Exclude<PsaGrade, 6>): number {
  const ratios = centeringFromLines(lines);
  const w = borderWidths(lines);
  const lrWorse = Math.max(...ratios.lr) >= Math.max(...ratios.tb);
  const border = lrWorse ? (w.left + w.right) / 2 : (w.top + w.bottom) / 2;
  const sigmaLine = ((LINE_ERROR_PX / Math.max(border, 1)) * 50) / Math.max(confidence, MIN_CONFIDENCE);
  return phi((CENTERING_LIMITS[side][grade] - ratios.worst) / Math.hypot(sigmaLine, GRADER_SIGMA));
}

export function centeringVerdict(p: number): CenteringVerdict {
  if (p >= CLEAR) return "pass";
  if (p >= MARGINAL) return "borderline";
  return "fail";
}

/** Highest PSA grade one side's worst centering allows. */
export function sideCenteringGrade(side: Side, worst: number): PsaGrade {
  return GRADES_DESC.find((grade) => worst <= CENTERING_LIMITS[side][grade]) ?? 6;
}

/** Highest PSA grade the card's centering allows; a missing back only constrains by the front. */
export function psaCenteringGrade(frontWorst: number, backWorst: number | null): PsaGrade {
  const front = sideCenteringGrade("front", frontWorst);
  if (backWorst === null) return front;
  const back = sideCenteringGrade("back", backWorst);
  return back < front ? back : front;
}

/** "58/42" in measured order (left/right or top/bottom), rounded so both halves sum to 100. */
export function formatRatio([a, b]: RatioPair): string {
  const first = Math.round(split(a, b)[0]);
  return `${first}/${100 - first}`;
}

const clamp = (v: number, min: number, max: number) => Math.min(max, Math.max(min, v));

/** Order one axis as outer-start < inner-start < inner-end < outer-end, 1px apart, inside [0, size]. */
function clampAxis(oStart: number, iStart: number, iEnd: number, oEnd: number, size: number) {
  const os = clamp(oStart, 0, size - 3);
  const oe = clamp(oEnd, os + 3, size);
  const is = clamp(iStart, os + 1, oe - 2);
  const ie = clamp(iEnd, is + 1, oe - 1);
  return [os, is, ie, oe] as const;
}

/**
 * Force a set of lines into a valid layout: inside the image, outer strictly
 * outside inner with at least a 1px border on every side.
 */
export function clampLines(lines: Lines, width: number, height: number): Lines {
  const { outer, inner } = lines;
  const [ol, il, ir, or] = clampAxis(outer.left, inner.left, inner.right, outer.right, width);
  const [ot, it, ib, ob] = clampAxis(outer.top, inner.top, inner.bottom, outer.bottom, height);
  return {
    outer: { left: ol, top: ot, right: or, bottom: ob },
    inner: { left: il, top: it, right: ir, bottom: ib },
  };
}

/** The range a single line may move in without crossing its neighbours. */
export function lineRange({ ring, edge }: LineId, lines: Lines, width: number, height: number): [number, number] {
  const { outer, inner } = lines;
  switch (`${ring}.${edge}` as const) {
    case "outer.left":
      return [0, inner.left - 1];
    case "inner.left":
      return [outer.left + 1, inner.right - 1];
    case "inner.right":
      return [inner.left + 1, outer.right - 1];
    case "outer.right":
      return [inner.right + 1, width];
    case "outer.top":
      return [0, inner.top - 1];
    case "inner.top":
      return [outer.top + 1, inner.bottom - 1];
    case "inner.bottom":
      return [inner.top + 1, outer.bottom - 1];
    case "outer.bottom":
      return [inner.bottom + 1, height];
  }
}

/** Move one line to `value`, stopping at its neighbours and the image edge. */
export function moveLine(lines: Lines, id: LineId, value: number, width: number, height: number): Lines {
  const [min, max] = lineRange(id, lines, width, height);
  return { ...lines, [id.ring]: { ...lines[id.ring], [id.edge]: clamp(value, min, max) } };
}

/** Vertical lines (left/right) move along x; horizontal ones along y. */
export const isVertical = (edge: Edge) => edge === "left" || edge === "right";

/**
 * The eight lines in stepping order: each side's cut then its border edge, so
 * "next line" finishes one border (both lines in view at the same zoom) before
 * moving round the card.
 */
export const LINE_IDS: readonly LineId[] = (["left", "top", "right", "bottom"] as const).flatMap((edge) =>
  (["outer", "inner"] as const).map((ring) => ({ ring, edge }))
);

/** Line colours, shared by the canvas and the editor's chips: cyan cut, magenta border. */
export const RING_STROKE: Readonly<Record<Ring, string>> = { outer: "#22d3ee", inner: "#e879f9" };

export const sameLine = (a: LineId | null, b: LineId) => a?.ring === b.ring && a.edge === b.edge;

/** Where to look at a line: its position across, the card's middle along it. */
export function lineFocus({ ring, edge }: LineId, lines: Lines): { x: number; y: number } {
  const { outer } = lines;
  const value = lines[ring][edge];
  return isVertical(edge)
    ? { x: value, y: (outer.top + outer.bottom) / 2 }
    : { x: (outer.left + outer.right) / 2, y: value };
}
