import { makeCard } from "@/__tests__/fixtures/cards";
import {
  BASE_FINISHES,
  cardNumber,
  CONDITION_MULTIPLIERS,
  conditionMultiplier,
  displayName,
  finishToVariantKey,
  formatLocation,
  getAvailableFinishes,
  parseLocationInput,
  setCode,
  variantKeyToFinish,
} from "@/types";

describe("conditionMultiplier", () => {
  it("exposes the canonical multiplier table", () => {
    expect(CONDITION_MULTIPLIERS).toEqual({ NM: 1.0, LP: 0.85, MP: 0.7, HP: 0.55, DMG: 0.4 });
  });

  it("defaults to 1.0 for undefined or unknown conditions", () => {
    expect(conditionMultiplier(undefined)).toBe(1.0);
    expect(conditionMultiplier("XYZ")).toBe(1.0);
  });
});

describe("displayName", () => {
  it("returns name_en when set", () => {
    const card = makeCard({ name: "Pikachu", name_en: "Pikachu EN" });
    expect(displayName(card)).toBe("Pikachu EN");
  });

  it("returns name when name_en is empty string", () => {
    const card = makeCard({ name: "Pikachu", name_en: "" });
    expect(displayName(card)).toBe("Pikachu");
  });

  it("names both faces of a double-faced card, from either side", () => {
    const front = makeCard({
      name: "Aberrant Researcher",
      name_en: "Aberrant Researcher",
      physical_name: "Aberrant Researcher // Perfected Form",
    });
    const back = makeCard({
      name: "Perfected Form",
      name_en: "Perfected Form",
      physical_name: "Aberrant Researcher // Perfected Form",
    });
    expect(displayName(front)).toBe("Aberrant Researcher // Perfected Form");
    expect(displayName(back)).toBe("Aberrant Researcher // Perfected Form");
  });
});

describe("cardNumber", () => {
  it("returns number/total when set_printed_total exists", () => {
    const card = makeCard({ number: "25", set_printed_total: 102 });
    expect(cardNumber(card)).toBe("25/102");
  });

  it("returns just number when set_printed_total is absent", () => {
    const card = makeCard({ number: "25", set_printed_total: undefined });
    expect(cardNumber(card)).toBe("25");
  });
});

describe("setCode", () => {
  it("returns set_ptcgo_code when set", () => {
    const card = makeCard({ set_ptcgo_code: "BS", set_id: "base1" });
    expect(setCode(card)).toBe("BS");
  });

  it("returns set_id when set_ptcgo_code is not set", () => {
    const card = makeCard({ set_ptcgo_code: undefined, set_id: "base1" });
    expect(setCode(card)).toBe("base1");
  });
});

describe("parseLocationInput", () => {
  it("parses valid input with label and number", () => {
    expect(parseLocationInput("Box A - 42")).toEqual({
      label: "Box A",
      startNumber: 42,
    });
  });

  it("trims whitespace around label", () => {
    expect(parseLocationInput("  Shelf B  -  10")).toEqual({
      label: "Shelf B",
      startNumber: 10,
    });
  });

  it("returns null for input missing dash separator", () => {
    expect(parseLocationInput("Box A 42")).toBeNull();
  });

  it("returns null for input missing number", () => {
    expect(parseLocationInput("Box A -")).toBeNull();
  });

  it("returns null for empty string", () => {
    expect(parseLocationInput("")).toBeNull();
  });

  it("keeps dashes inside the label", () => {
    expect(parseLocationInput("MTG1-3-1")).toEqual({ label: "MTG1-3", startNumber: 1 });
  });
});

describe("formatLocation", () => {
  it("round-trips through parseLocationInput unchanged in shape", () => {
    // Advancing a location must not reformat it — the operator types
    // "MTG1-3-1" and should still be looking at that shape afterwards.
    const parsed = parseLocationInput("MTG1-3-1")!;
    const next = formatLocation(parsed.label, parsed.startNumber + 6);
    expect(next).toBe("MTG1-3-7");
    expect(parseLocationInput(next)).toEqual({ label: "MTG1-3", startNumber: 7 });
  });
});

describe("variantKeyToFinish", () => {
  it.each([
    ["normal", "Normal"],
    ["holofoil", "Holo"],
    ["reverse_holofoil", "Reverse Holo"],
    ["first_edition_holofoil", "1st Edition Holo"],
    ["first_edition_normal", "1st Edition Normal"],
    ["poke_ball_holofoil", "Poke Ball Holo"],
    ["poke_ball_reverse_holofoil", "Poke Ball Reverse Holo"],
    ["master_ball_holofoil", "Master Ball Holo"],
    ["master_ball_reverse_holofoil", "Master Ball Reverse Holo"],
    ["cosmos_holofoil", "Cosmos Holo"],
    ["cosmos_reverse_holofoil", "Cosmos Reverse Holo"],
    ["cosmos_holo_holofoil", "Cosmos Holo"],
  ])("maps %s to %s", (key, expected) => {
    expect(variantKeyToFinish(key)).toBe(expected);
  });

  it("handles unknown keys by splitting, capitalizing, and replacing Holofoil with Holo", () => {
    expect(variantKeyToFinish("ultra_holofoil")).toBe("Ultra Holo");
    expect(variantKeyToFinish("friend_ball_reverse_holofoil")).toBe("Friend Ball Reverse Holo");
    expect(variantKeyToFinish("energy_symbol_reverse_holofoil")).toBe("Energy Symbol Reverse Holo");
  });
});

describe("finishToVariantKey", () => {
  it.each([
    ["Normal", "normal"],
    ["Holo", "holofoil"],
    ["Reverse Holo", "reverse_holofoil"],
    ["1st Edition Holo", "first_edition_holofoil"],
    ["1st Edition Normal", "first_edition_normal"],
    ["Poke Ball Holo", "poke_ball_holofoil"],
    ["Poke Ball Reverse Holo", "poke_ball_reverse_holofoil"],
    ["Master Ball Holo", "master_ball_holofoil"],
    ["Master Ball Reverse Holo", "master_ball_reverse_holofoil"],
    ["Cosmos Holo", "cosmos_holofoil"],
    ["Cosmos Reverse Holo", "cosmos_reverse_holofoil"],
  ])("maps %s to %s", (finish, expected) => {
    expect(finishToVariantKey(finish)).toBe(expected);
  });

  it("handles unknown finishes by lowercasing and snake_casing with Holo expansion", () => {
    expect(finishToVariantKey("Ultra Holo")).toBe("ultra_holofoil");
    expect(finishToVariantKey("Friend Ball Reverse Holo")).toBe("friend_ball_reverse_holofoil");
    expect(finishToVariantKey("Energy Symbol Reverse Holo")).toBe("energy_symbol_reverse_holofoil");
  });
});

describe("getAvailableFinishes", () => {
  it("returns BASE_FINISHES for null card", () => {
    expect(getAvailableFinishes(null)).toEqual(BASE_FINISHES);
  });

  it("returns Normal and Reverse Holo for Common rarity", () => {
    const card = makeCard({ rarity: "Common" });
    expect(getAvailableFinishes(card)).toEqual(["Normal", "Reverse Holo"]);
  });

  it("returns Holo only for Ultra Rare rarity", () => {
    const card = makeCard({ rarity: "Ultra Rare" });
    expect(getAvailableFinishes(card)).toEqual(["Holo"]);
  });

  it("filters by market presence in tcgplayer_prices", () => {
    const card = makeCard({
      rarity: "Common",
      tcgplayer_prices: {
        normal: { market: 0.5 },
        reverse_holofoil: { market: 1.0 },
        holofoil: { market: null as unknown as undefined },
      },
    });
    const finishes = getAvailableFinishes(card);
    expect(finishes).toContain("Normal");
    expect(finishes).toContain("Reverse Holo");
    expect(finishes).not.toContain("Holo");
  });

  it("returns allowed rarity finishes when no tcgplayer_prices have market data", () => {
    const card = makeCard({
      rarity: "Common",
      tcgplayer_prices: {
        normal: { low: 0.1 },
      },
    });
    expect(getAvailableFinishes(card)).toEqual(["Normal", "Reverse Holo"]);
  });

  it("includes Prerelease and Prerelease Staff Holo for SV promos", () => {
    // svp-38 Togekiss: TCGplayer only sells (Prerelease) and (Prerelease) [Staff].
    const card = makeCard({
      rarity: "Promo",
      tcgplayer_prices: {
        prerelease_holofoil: { market: 6.09 },
        prerelease_staff_holofoil: { market: 36.94 },
      },
    });
    const finishes = getAvailableFinishes(card);
    expect(finishes).toContain("Prerelease Holo");
    expect(finishes).toContain("Prerelease Staff Holo");
  });

  it("shows Poke Ball Holo for a JP Common whose only holo is the mirror/poke-ball foil", () => {
    // ja-SV8a-150 Bug Catching Set after enrichment: the mirror foil maps to
    // poke_ball_holofoil; the SKU-backfilled plain holofoil is suppressed for a
    // Common by the rarity filter, leaving Normal + Poke Ball Holo.
    const card = makeCard({
      rarity: "Common",
      tcgplayer_prices: {
        normal: { market: 0.1 },
        holofoil: { market: 0.32 },
        poke_ball_holofoil: { market: 0.32 },
      },
    });
    const finishes = getAvailableFinishes(card);
    expect(finishes).toContain("Normal");
    expect(finishes).toContain("Poke Ball Holo");
    expect(finishes).not.toContain("Holo");
  });

  it("includes Pokemon Center Holo when a store-exclusive printing is present", () => {
    // SVP Pecharunt 129: normal Holo headline plus the pricier PC exclusive.
    const card = makeCard({
      rarity: "Promo",
      tcgplayer_prices: {
        holofoil: { market: 2.01 },
        pokemon_center_holofoil: { market: 19.69 },
      },
    });
    const finishes = getAvailableFinishes(card);
    expect(finishes).toContain("Holo");
    expect(finishes).toContain("Pokemon Center Holo");
  });

  it("ignores null variant entries the backend model always serializes", () => {
    // A Card returned by the API carries every optional CardPrices field, so a
    // Pokemon card ships foil/etched as null. Those are not printings it comes in.
    const card = makeCard({
      rarity: "Common",
      tcgplayer_prices: {
        normal: { market: 0.07 },
        holofoil: null,
        reverse_holofoil: null,
        first_edition_holofoil: null,
        first_edition_normal: null,
        foil: null,
        etched: null,
        friend_ball_reverse_holofoil: { market: 0.19 },
        energy_symbol_reverse_holofoil: { market: 0.22 },
      },
    });
    expect(getAvailableFinishes(card)).toEqual(["Normal", "Friend Ball Reverse Holo", "Energy Symbol Reverse Holo"]);
  });

  it("keeps bare 1st Edition and Unlimited edition finishes (WOTC commons)", () => {
    // Mirrors base5-57 Grimer (Team Rocket): only edition subtypes, no Normal price.
    const card = makeCard({
      rarity: "Common",
      tcgplayer_prices: {
        "1st_edition": { market: 2.31 },
        unlimited: { market: 0.68 },
      },
    });
    expect(getAvailableFinishes(card)).toEqual(["1st Edition", "Unlimited"]);
  });

  it("keeps Unlimited holo/normal edition finishes distinct", () => {
    const card = makeCard({
      rarity: "Rare",
      tcgplayer_prices: {
        first_edition_holofoil: { market: 120.0 },
        unlimited_holofoil: { market: 30.0 },
      },
    });
    const finishes = getAvailableFinishes(card);
    expect(finishes).toContain("1st Edition Holo");
    expect(finishes).toContain("Unlimited Holo");
  });

  it("collapses junk variant keys to their base finish and drops non-finishes", () => {
    const card = makeCard({
      rarity: "Rare",
      tcgplayer_prices: {
        holofoil: { market: 5.0 },
        omega_normal: { market: 0.5 }, // Ancient Trait tag (xy5)
        f_holofoil: { market: 40.0 }, // Unown letter (ex10)
        jason_klaczynski_normal: { market: 2.0 }, // World Championship player (wcd)
        full_art_holofoil: { market: 20.0 }, // rarity, not a finish
      },
    });
    const finishes = getAvailableFinishes(card);
    expect(finishes).toContain("Holo");
    expect(finishes).toContain("Normal");
    expect(finishes).not.toContain("Omega Normal");
    expect(finishes).not.toContain("F Holo");
    expect(finishes).not.toContain("Jason Klaczynski Normal");
    expect(finishes).not.toContain("Full Art Holo");
    for (const f of finishes) {
      expect(["Holo", "Reverse Holo", "Normal"]).toContain(f);
    }
  });

  it("keeps genuine foil patterns distinct while collapsing junk", () => {
    const card = makeCard({
      rarity: "Rare",
      tcgplayer_prices: {
        normal: { market: 0.5 },
        mirror_holofoil: { market: 3.0 },
        omega_reverse_holofoil: { market: 1.0 },
      },
    });
    const finishes = getAvailableFinishes(card);
    expect(finishes).toContain("Mirror Holo");
    expect(finishes).toContain("Reverse Holo"); // omega_reverse_holofoil collapses here
    expect(finishes).not.toContain("Omega Reverse Holo");
  });
});
