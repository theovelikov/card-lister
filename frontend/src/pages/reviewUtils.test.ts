import {
  makeCard,
  makeCardEntry,
  makeIdentificationResponse,
  makeIdentificationResult,
  makeListingItem,
} from "@/__tests__/fixtures/cards";
import {
  buildDisplayRows,
  buildEbaySearchQuery,
  buildListingTitle,
  flipCardSides,
  getConditionAdjustedPrice,
  getSortValue,
  getVariantMarketPrice,
  getVariantTcgplayerUrl,
  matchesTableSearch,
  TITLE_MAX_LENGTH,
  toDatetimeLocalValue,
} from "@/pages/reviewUtils";

describe("getVariantMarketPrice", () => {
  it("returns variant-specific price when finish and tcgplayer_prices match", () => {
    const card = makeCard({
      tcgplayer_prices: { holofoil: { market: 5.0 } },
      tcgplayer_price_market: 2.0,
    });
    expect(getVariantMarketPrice(card, "Holo")).toBe(5.0);
  });

  it("falls back to card-level tcgplayer_price_market when variant has no market", () => {
    const card = makeCard({
      tcgplayer_prices: { holofoil: { low: 1.0 } },
      tcgplayer_price_market: 2.0,
    });
    expect(getVariantMarketPrice(card, "Holo")).toBe(2.0);
  });
});

describe("getVariantTcgplayerUrl", () => {
  const card = makeCard({
    tcgplayer_url: "https://www.tcgplayer.com/product/571581/pokemon-japan-s12a-vstar-universe-toxel",
    tcgplayer_prices: {
      normal: { market: 0.14, product_id: 571581 },
      mirror_holofoil: { market: 1.01, product_id: 577455 },
    },
  });

  it("links to the variant's own product for a variant finish", () => {
    expect(getVariantTcgplayerUrl(card, "Mirror Holo")).toBe("https://www.tcgplayer.com/product/577455");
  });

  it("falls back to the card's base url when the variant has no product_id", () => {
    expect(getVariantTcgplayerUrl(card, "Reverse Holo")).toBe(card.tcgplayer_url);
    expect(getVariantTcgplayerUrl(card, undefined)).toBe(card.tcgplayer_url);
  });

  it("returns null when the card has no link data at all", () => {
    const bare = makeCard({ tcgplayer_url: undefined, tcgplayer_prices: undefined });
    expect(getVariantTcgplayerUrl(bare, "Holo")).toBeNull();
  });
});

describe("getConditionAdjustedPrice", () => {
  it("scales market price by the MP multiplier (0.70)", () => {
    const card = makeCard({ tcgplayer_price_market: 3.0 });
    expect(getConditionAdjustedPrice(card, "Normal", "MP")).toBe(2.1);
  });

  it("uses the variant-specific market price for the chosen finish", () => {
    const card = makeCard({
      tcgplayer_prices: { holofoil: { market: 5.0 } },
      tcgplayer_price_market: 2.0,
    });
    expect(getConditionAdjustedPrice(card, "Holo", "LP")).toBe(4.25);
  });

  it("defaults to NM (no scaling) when condition is undefined", () => {
    const card = makeCard({ tcgplayer_price_market: 3.0 });
    expect(getConditionAdjustedPrice(card, "Normal")).toBe(3.0);
  });

  it("returns null when no price data exists", () => {
    const card = makeCard({ tcgplayer_prices: undefined, tcgplayer_price_market: undefined });
    expect(getConditionAdjustedPrice(card, "Normal", "MP")).toBeNull();
  });
});

describe("getSortValue", () => {
  it("returns display name for name key", () => {
    const entry = makeCardEntry();
    expect(getSortValue(entry, "name")).toBe("Pikachu");
  });

  it("returns condition from listing for condition key", () => {
    const entry = makeCardEntry({
      listing: makeListingItem({ condition: "LP" }),
    });
    expect(getSortValue(entry, "condition")).toBe("LP");
  });

  it("returns finish from listing for finish key", () => {
    const entry = makeCardEntry({
      listing: makeListingItem({ finish: "Holo" }),
    });
    expect(getSortValue(entry, "finish")).toBe("Holo");
  });

  it("returns market price for market_price key", () => {
    const entry = makeCardEntry({
      result: makeIdentificationResponse({
        top_match: makeIdentificationResult({
          card: makeCard({ tcgplayer_price_market: 3.5 }),
        }),
      }),
    });
    expect(getSortValue(entry, "market_price")).toBe(3.5);
  });

  it("returns listing price for price key", () => {
    const entry = makeCardEntry({
      listing: makeListingItem({ price: 4.99 }),
    });
    expect(getSortValue(entry, "price")).toBe(4.99);
  });

  it("returns confidence for confidence key", () => {
    const entry = makeCardEntry({
      result: makeIdentificationResponse({
        top_match: makeIdentificationResult({ confidence: 88.5 }),
      }),
    });
    expect(getSortValue(entry, "confidence")).toBe(88.5);
  });

  it("returns quantity for qty key", () => {
    const entry = makeCardEntry({
      listing: makeListingItem({ quantity: 3 }),
    });
    expect(getSortValue(entry, "qty")).toBe(3);
  });

  it("returns scheduled time for scheduled key", () => {
    const entry = makeCardEntry({
      listing: makeListingItem({ scheduled_upload_time: "2025-01-01T00:00:00Z" }),
    });
    expect(getSortValue(entry, "scheduled")).toBe("2025-01-01T00:00:00Z");
  });

  it("returns formatted location string for location key", () => {
    const entry = makeCardEntry({
      storage: { locationLabel: "Box A", position: 5 },
    });
    expect(getSortValue(entry, "location")).toBe("Box A-000005");
  });

  it("returns zzz for location when no storage", () => {
    const entry = makeCardEntry({ storage: undefined });
    expect(getSortValue(entry, "location")).toBe("zzz");
  });
});

describe("buildDisplayRows", () => {
  it("returns one row per card", () => {
    const cards = [makeCardEntry({ id: "a" }), makeCardEntry({ id: "b" })];
    const rows = buildDisplayRows(cards);
    expect(rows).toHaveLength(2);
    expect(rows[0].cardIds).toEqual(["a"]);
    expect(rows[1].cardIds).toEqual(["b"]);
    expect(rows[0].quantity).toBe(1);
  });

  it("skips cards without result or listing", () => {
    const cards = [makeCardEntry({ id: "a", result: undefined, listing: undefined })];
    const rows = buildDisplayRows(cards);
    expect(rows).toHaveLength(0);
  });
});

describe("matchesTableSearch", () => {
  it("returns true for empty query", () => {
    const entry = makeCardEntry();
    expect(matchesTableSearch(entry, "")).toBe(true);
  });

  it("returns false when no token matches", () => {
    const entry = makeCardEntry();
    expect(matchesTableSearch(entry, "Charizard")).toBe(false);
  });

  it("handles multi-word search where all tokens must match", () => {
    const entry = makeCardEntry();
    expect(matchesTableSearch(entry, "Pikachu Base")).toBe(true);
    expect(matchesTableSearch(entry, "Pikachu Unknown")).toBe(false);
  });

  it("returns false for card without result", () => {
    const entry = makeCardEntry({ result: undefined });
    expect(matchesTableSearch(entry, "Pikachu")).toBe(false);
  });

  it("matches Japanese card by name_en", () => {
    const entry = makeCardEntry({
      result: makeIdentificationResponse({
        top_match: makeIdentificationResult({
          card: makeCard({
            name: "ピカチュウ",
            name_en: "Pikachu",
            set_name: "Scarlet",
            language: "ja",
          }),
        }),
      }),
    });
    expect(matchesTableSearch(entry, "Pikachu")).toBe(true);
  });

  it("matches Japanese card by Japanese name", () => {
    const entry = makeCardEntry({
      result: makeIdentificationResponse({
        top_match: makeIdentificationResult({
          card: makeCard({
            name: "ピカチュウ",
            name_en: "Pikachu",
            set_name: "Scarlet",
            language: "ja",
          }),
        }),
      }),
    });
    expect(matchesTableSearch(entry, "ピカチュウ")).toBe(true);
  });
});

describe("buildListingTitle", () => {
  it("substitutes template placeholders", () => {
    const entry = makeCardEntry();
    const title = buildListingTitle(entry, "{name} - {set_name} ({condition}) {finish}");
    expect(title).toBe("Pikachu - Base Set (NM) Lightning Basic Arita");
  });

  it("truncates to 80 characters", () => {
    const entry = makeCardEntry({
      result: makeIdentificationResponse({
        top_match: makeIdentificationResult({
          card: makeCard({ name: "A".repeat(100) }),
        }),
      }),
    });
    const title = buildListingTitle(entry, "{name} - {set_name}");
    expect(title.length).toBeLessThanOrEqual(TITLE_MAX_LENGTH);
  });

  it("fills {brand} with the card's game", () => {
    const magic = makeCardEntry({
      result: makeIdentificationResponse({
        top_match: makeIdentificationResult({ card: makeCard({ name: "Cloudseeder", game: "mtg" }) }),
      }),
    });
    expect(buildListingTitle(magic, "{brand} {name}")).toMatch(/^MTG Cloudseeder/);
    expect(buildListingTitle(makeCardEntry(), "{brand} {name}")).toMatch(/^Pokemon Pikachu/);
  });

  it("keeps a leading {brand} and sheds condition first when the title is too long", () => {
    const entry = makeCardEntry({
      result: makeIdentificationResponse({
        top_match: makeIdentificationResult({ card: makeCard({ name: "A".repeat(66) }) }),
      }),
    });
    const title = buildListingTitle(entry, "{brand} {name} {condition} TCG");
    expect(title).toBe(`Pokemon ${"A".repeat(66)} TCG`);
  });

  it("returns empty string when no top_match", () => {
    const entry = makeCardEntry({ result: undefined });
    expect(buildListingTitle(entry, "{name}")).toBe("");
  });

  it("appends [JPN] for Japanese session language", () => {
    const entry = makeCardEntry();
    const title = buildListingTitle(entry, "{name} - {set_name}", "ja");
    expect(title).toContain("[JPN]");
  });

  it("adds [JPN] when card.language is ja even with en session", () => {
    const entry = makeCardEntry({
      result: makeIdentificationResponse({
        top_match: makeIdentificationResult({
          card: makeCard({ language: "ja" }),
        }),
      }),
    });
    const title = buildListingTitle(entry, "{name} - {set_name}", "en");
    expect(title).toContain("[JPN]");
  });

  it("per-card override beats the session language", () => {
    // A stray German card inside a Japanese scan.
    const entry = makeCardEntry({ listing: makeListingItem({ language: "de" }) });
    const title = buildListingTitle(entry, "{name} - {set_name}", "ja");
    expect(title).toContain("[GER]");
    expect(title).not.toContain("JPN");
  });

  it("override back to English drops the tag from a Japanese card", () => {
    const entry = makeCardEntry({
      result: makeIdentificationResponse({
        top_match: makeIdentificationResult({ card: makeCard({ language: "ja" }) }),
      }),
      listing: makeListingItem({ language: "en" }),
    });
    const title = buildListingTitle(entry, "{name} - {set_name}", "ja");
    expect(title).not.toContain("JPN");
  });

  it("resolves {language} placeholder to JPN for Japanese", () => {
    const entry = makeCardEntry();
    const title = buildListingTitle(entry, "{name} {language} - {set_name}", "ja");
    expect(title).toContain("JPN");
    // Should not double up — placeholder already provides it
    expect(title.match(/JPN/g)?.length).toBe(1);
  });
});

describe("buildEbaySearchQuery", () => {
  it("produces name + number + set_name", () => {
    const entry = makeCardEntry();
    const query = buildEbaySearchQuery(entry);
    expect(query).toContain("Pikachu");
    expect(query).toContain("25/102");
    expect(query).toContain("Base Set");
  });

  it("returns empty string without result", () => {
    const entry = makeCardEntry({ result: undefined });
    expect(buildEbaySearchQuery(entry)).toBe("");
  });
});

describe("toDatetimeLocalValue", () => {
  it("formats a Date correctly", () => {
    const d = new Date(2025, 0, 15, 9, 5); // Jan 15, 2025, 9:05 AM
    expect(toDatetimeLocalValue(d)).toBe("2025-01-15T09:05");
  });

  it("formats an ISO string correctly", () => {
    // Note: This creates a local date, so test with explicit local date
    const d = new Date(2025, 11, 3, 14, 30); // Dec 3, 2025, 2:30 PM
    const result = toDatetimeLocalValue(d.toISOString());
    expect(result).toBe("2025-12-03T14:30");
  });
});

describe("flipCardSides", () => {
  const front = new File([""], "front.jpg", { type: "image/jpeg" });
  const back = new File([""], "back.jpg", { type: "image/jpeg" });
  const scanned = () =>
    makeCardEntry({
      preview: "/uploads/watcher/w0/Box1/img_0001.png",
      backPreview: "/uploads/watcher/w0/Box1/img_0002.png",
      file: front,
      backFile: back,
      ingestFront: 1,
      ingestBack: 2,
    });

  it("moves everything that points at a scan, not just the previews", () => {
    const flipped = flipCardSides(scanned());

    expect(flipped.preview).toBe("/uploads/watcher/w0/Box1/img_0002.png");
    expect(flipped.backPreview).toBe("/uploads/watcher/w0/Box1/img_0001.png");
    expect(flipped.file).toBe(back);
    expect(flipped.backFile).toBe(front);
    // A later server-side re-ingest pairs on these; leaving them behind would
    // put the card's two halves back out of step.
    expect(flipped.ingestFront).toBe(2);
    expect(flipped.ingestBack).toBe(1);
  });

  it("is its own inverse, so a mistaken flip costs nothing", () => {
    const original = scanned();
    expect(flipCardSides(flipCardSides(original))).toEqual(original);
  });

  it("leaves a front-only card alone", () => {
    const frontOnly = makeCardEntry({ preview: "/uploads/only-front.png", backPreview: undefined });
    expect(flipCardSides(frontOnly)).toBe(frontOnly);
  });

  it("does not mutate the card it was given", () => {
    const original = scanned();
    flipCardSides(original);
    expect(original.preview).toBe("/uploads/watcher/w0/Box1/img_0001.png");
  });
});
