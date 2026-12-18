import { describe, expect, it } from "vitest";
import { codeField, matchesQuery, normalizeText, scoreQuery, textField } from "./fuzzySearch";

describe("normalizeText", () => {
  it("NFKC-folds full-width characters", () => {
    expect(normalizeText("ＰＩＫＡＣＨＵ")).toBe("pikachu");
  });

  it("preserves Japanese voicing marks", () => {
    // ガ (ga) must NOT collapse to カ (ka)
    expect(normalizeText("ガ")).not.toBe(normalizeText("カ"));
    expect(normalizeText("ピカチュウ")).toBe("ピカチュウ");
  });
});

describe("matchesQuery — substring parity", () => {
  const fields = [textField("Charizard"), textField("Base Set"), codeField("SWSH-001")];

  it("empty query matches everything", () => {
    expect(matchesQuery("", fields)).toBe(true);
    expect(matchesQuery("   ", fields)).toBe(true);
  });

  it("matches a substring of a text field", () => {
    expect(matchesQuery("chari", fields)).toBe(true);
  });

  it("requires every token to match some field (token-AND)", () => {
    expect(matchesQuery("charizard base", fields)).toBe(true);
    expect(matchesQuery("charizard pikachu", fields)).toBe(false);
  });

  it("is accent-insensitive", () => {
    expect(matchesQuery("pokemon", [textField("Pokémon Center")])).toBe(true);
  });

  it("matches code fields by substring", () => {
    expect(matchesQuery("swsh-001", fields)).toBe(true);
    expect(matchesQuery("001", fields)).toBe(true);
  });
});

describe("matchesQuery — fuzzy typo tolerance (text fields only)", () => {
  it("matches single-typo against a long word", () => {
    expect(matchesQuery("charizrd", [textField("Charizard Holo VMAX")])).toBe(true);
    expect(matchesQuery("pikchu", [textField("Pikachu")])).toBe(true);
  });

  it("does NOT fuzz tokens containing digits", () => {
    expect(matchesQuery("vmax2", [textField("Holo VMAX1")])).toBe(false);
  });

  it("rejects words too far apart in edit distance", () => {
    expect(matchesQuery("charizard", [textField("Pikachu")])).toBe(false);
  });
});

describe("scoreQuery — ranking tiers", () => {
  it("returns 0 for no match", () => {
    expect(scoreQuery("charizard", [textField("Pikachu")])).toBe(0);
  });

  it("returns 0 for empty query", () => {
    expect(scoreQuery("", [textField("Pikachu")])).toBe(0);
  });

  it("ranks exact > prefix > substring > fuzzy", () => {
    const exact = scoreQuery("pikachu", [textField("Pikachu")]);
    const prefix = scoreQuery("pika", [textField("Pikachu")]);
    const substr = scoreQuery("kach", [textField("Pikachu")]);
    const fuzzy = scoreQuery("pikchu", [textField("Pikachu")]);
    expect(exact).toBeGreaterThan(prefix);
    expect(prefix).toBeGreaterThan(substr);
    expect(substr).toBeGreaterThan(fuzzy);
    expect(fuzzy).toBeGreaterThan(0);
  });

  it("ranks a closer target above a weaker one", () => {
    const strong = scoreQuery("charizard", [textField("Charizard"), codeField("X")]);
    const weak = scoreQuery("charizard", [textField("Mega Charizard EX Holo"), codeField("Y")]);
    expect(strong).toBeGreaterThan(weak);
  });
});
