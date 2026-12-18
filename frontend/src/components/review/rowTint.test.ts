import { describe, expect, it } from "vitest";
import { conditionRowTint, finishStripeClass } from "./rowTint";

describe("conditionRowTint", () => {
  it("keeps NM and unknown conditions neutral", () => {
    expect(conditionRowTint("NM")).toBe("");
    expect(conditionRowTint("")).toBe("");
    expect(conditionRowTint("Mint")).toBe("");
  });

  it("ramps from yellow to red as the grade worsens", () => {
    expect(conditionRowTint("LP")).toContain("bg-yellow-500");
    expect(conditionRowTint("MP")).toContain("bg-orange-500");
    expect(conditionRowTint("HP")).toContain("bg-red-500");
    expect(conditionRowTint("DMG")).toContain("bg-red-500");
    expect(conditionRowTint("DMG")).not.toBe(conditionRowTint("HP"));
  });
});

describe("finishStripeClass", () => {
  it("gives reverse-family finishes a bold purple stripe", () => {
    expect(finishStripeClass("Reverse Holo")).toContain("border-l-purple-500");
    expect(finishStripeClass("Reverse Holo")).toContain("border-l-4");
    expect(finishStripeClass("reverse holo")).toContain("border-l-purple-500");
  });

  it("leaves holo/foil/etched unmarked since holo is the default", () => {
    expect(finishStripeClass("Holo")).toBe("");
    expect(finishStripeClass("Poke Ball Holo")).toBe("");
    expect(finishStripeClass("Cosmos Holo")).toBe("");
    expect(finishStripeClass("Foil")).toBe("");
    expect(finishStripeClass("Etched")).toBe("");
  });
});
