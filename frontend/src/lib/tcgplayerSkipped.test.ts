import { describe, expect, it } from "vitest";
import {
  describeSkippedCards,
  parseSkippedHeader,
  parseSkippedIndexes,
  tcgplayerExportError,
} from "./tcgplayerSkipped";

const lucario = {
  index: 0,
  name: "Lucario V",
  number: "SWSH213",
  set_name: "SWSH Black Star Promos",
  reason: "no TCGplayer product matches this set, number and finish",
};

describe("tcgplayerSkipped", () => {
  it("reads the skipped list from the response header", () => {
    expect(parseSkippedHeader(encodeURIComponent(JSON.stringify([lucario])))).toEqual([lucario]);
    expect(parseSkippedHeader(null)).toEqual([]);
    expect(parseSkippedHeader("%E0%A4%A")).toEqual([]);
  });

  it("names each skipped card and why", () => {
    expect(describeSkippedCards([lucario])).toBe(
      "1 card was left out of the TCGplayer CSV and not marked exported. Lucario V #SWSH213 (SWSH Black Star Promos): no TCGplayer product matches this set, number and finish"
    );
  });

  it("counts every skipped card when only the first few are named", () => {
    expect(describeSkippedCards([lucario], 40)).toMatch(/^40 cards were left out .*; and 39 more$/);
    expect(parseSkippedIndexes("1,2,30")).toEqual([1, 2, 30]);
    expect(parseSkippedIndexes(null)).toEqual([]);
  });

  it("turns a no-match rejection into a readable error", () => {
    const body = JSON.stringify({ detail: { message: "None of these cards could be matched", skipped: [lucario] } });
    const error = tcgplayerExportError(422, body);
    expect(error.message).toContain("None of these cards could be matched. 1 card was left out");
    expect(tcgplayerExportError(500, "boom").message).toBe("Export error: boom");
  });
});
