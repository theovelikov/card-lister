import { DEFAULT_SETTINGS } from "@/types";
import { describe, expect, it } from "vitest";
import { computePrice } from "./useAppState.types";

describe("computePrice floor", () => {
  const discounted = { ...DEFAULT_SETTINGS, pricing_adjustment: -2, floor_price: 3, round_to_99: false };

  it("keeps the minimum price after a discount", () => {
    expect(computePrice({ tcgplayer_price_market: 3.67 }, discounted, undefined, "NM")).toBe(3);
  });

  it("keeps the minimum price after .99 rounding", () => {
    expect(computePrice({ tcgplayer_price_market: 3.67 }, { ...discounted, round_to_99: true }, undefined, "NM")).toBe(
      3.99
    );
  });

  it("leaves prices above the minimum alone", () => {
    expect(computePrice({ tcgplayer_price_market: 10 }, discounted, undefined, "NM")).toBe(8);
  });
});
