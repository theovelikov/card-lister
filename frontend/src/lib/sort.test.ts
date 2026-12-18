import { describe, expect, it } from "vitest";
import { compareNatural, naturalSortKey } from "./sort";

describe("naturalSortKey", () => {
  it("splits storage location into typed segments", () => {
    expect(naturalSortKey("tcg1-7-77")).toEqual(["tcg", 1, "-", 7, "-", 77, ""]);
  });
});

describe("compareNatural", () => {
  it("returns 0 for identical strings", () => {
    expect(compareNatural("tcg1-7-77", "tcg1-7-77")).toBe(0);
  });

  it("sorts a full list of locations naturally", () => {
    const input = ["tcg1-27-15", "tcg1-7-77", "tcg1-3-1", "tcg2-1-1", "tcg1-12-89"];
    const sorted = [...input].sort(compareNatural);
    expect(sorted).toEqual(["tcg1-3-1", "tcg1-7-77", "tcg1-12-89", "tcg1-27-15", "tcg2-1-1"]);
  });

  it("sorts slots within same section correctly", () => {
    const input = ["tcg1-7-152", "tcg1-7-77", "tcg1-7-78", "tcg1-7-3"];
    const sorted = [...input].sort(compareNatural);
    expect(sorted).toEqual(["tcg1-7-3", "tcg1-7-77", "tcg1-7-78", "tcg1-7-152"]);
  });
});
