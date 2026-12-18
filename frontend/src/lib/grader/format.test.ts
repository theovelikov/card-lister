import { describe, expect, it } from "vitest";
import { wearPct } from "./format";

describe("wearPct", () => {
  it("shows an unread location as unknown rather than its prior", () => {
    expect(wearPct({ pass_prob: 0.9, confidence: 0 })).toBe("—");
  });

  it("shows a read location as a percentage", () => {
    expect(wearPct({ pass_prob: 0.834, confidence: 0.6 })).toBe("83%");
  });
});
