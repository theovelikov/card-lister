import { describe, expect, it } from "vitest";
import { conditionToCode, finishFromTcgCondition, formatPickListLabel, lookupLanguage } from "./listingUtils";

describe("formatPickListLabel", () => {
  it("shows a special finish before number/total", () => {
    expect(
      formatPickListLabel({ name: "Charizard", finish: "Holo", number: "4/102", set: "Base Set", condition: "NM" })
    ).toBe("Charizard - Holo 4/102 Base Set NM");
  });

  it("omits a Normal finish", () => {
    expect(
      formatPickListLabel({ name: "Mewtwo", finish: "Normal", number: "10/102", set: "Base Set", condition: "NM" })
    ).toBe("Mewtwo - 10/102 Base Set NM");
  });

  it("omits an empty finish", () => {
    expect(formatPickListLabel({ name: "Mewtwo", number: "10/102", set: "Base Set", condition: "NM" })).toBe(
      "Mewtwo - 10/102 Base Set NM"
    );
  });

  it("builds number/total from a bare number plus setTotal", () => {
    expect(
      formatPickListLabel({ name: "Pikachu", number: "58", setTotal: 102, set: "Base Set", condition: "LP" })
    ).toBe("Pikachu - 58/102 Base Set LP");
  });

  it("keeps a bare number when no total is available", () => {
    expect(formatPickListLabel({ name: "Pikachu", number: "58", set: "Base Set", condition: "NM" })).toBe(
      "Pikachu - 58 Base Set NM"
    );
  });

  it("handles a TCGplayer condition that embeds the printing", () => {
    expect(
      formatPickListLabel({
        name: "Charizard",
        finish: finishFromTcgCondition("Near Mint Holofoil"),
        number: "4",
        set: "Base Set",
        condition: "Near Mint Holofoil",
      })
    ).toBe("Charizard - Holo 4 Base Set NM");
  });

  it("falls back to a cleaned raw title when no name is known", () => {
    expect(formatPickListLabel({ fallbackTitle: "Pokemon Gengar 94/102 Base Set Holo Near Mint TCG" })).toBe(
      "Gengar 94/102 Base Set Holo Near Mint"
    );
  });

  it("returns just the name when no tail segments are present", () => {
    expect(formatPickListLabel({ name: "Ditto" })).toBe("Ditto");
  });
});

describe("conditionToCode", () => {
  it("strips a printing suffix", () => {
    expect(conditionToCode("Near Mint Reverse Holofoil")).toBe("NM");
  });
});

describe("finishFromTcgCondition", () => {
  it("detects reverse holo", () => {
    expect(finishFromTcgCondition("Near Mint Reverse Holofoil")).toBe("Reverse Holo");
  });

  it("returns empty for a plain condition", () => {
    expect(finishFromTcgCondition("Near Mint")).toBe("");
  });
});

describe("lookupLanguage", () => {
  it("falls back to the session language when the card has no override", () => {
    expect(lookupLanguage("ja", undefined)).toBe("ja");
  });

  it("prefers a per-card override over the session language", () => {
    expect(lookupLanguage("en", "ja")).toBe("ja");
  });
});
