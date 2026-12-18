import { makeCard, makeListingItem } from "@/__tests__/fixtures/cards";
import type { CardkingdomValidation } from "@/lib/api";
import { cardkingdomExportItems, withoutQueued } from "@/lib/cardkingdomExport";

const listings = [
  makeListingItem({ card: makeCard({ id: "mtg-a", name: "Root Out", game: "mtg" }), entryIds: ["entry-a"] }),
  makeListingItem({ card: makeCard({ id: "mtg-b", name: "Galvanic Blast", game: "mtg" }), entryIds: ["entry-b"] }),
];

describe("withoutQueued", () => {
  it("holds queued cards out of the session's export set", () => {
    const remaining = withoutQueued(listings, new Set(["entry-b"]));

    expect(remaining.map((l) => l.card.name)).toEqual(["Root Out"]);
  });

  it("keeps a multi-scan listing back when any of its scans is queued", () => {
    const merged = [
      makeListingItem({ card: makeCard({ id: "mtg-c", game: "mtg" }), entryIds: ["entry-c", "entry-d"] }),
    ];

    expect(withoutQueued(merged, new Set(["entry-d"]))).toEqual([]);
  });
});

describe("cardkingdomExportItems", () => {
  const validation: CardkingdomValidation = {
    requested_cards: 2,
    accepted_cards: 1,
    estimated_total: 1,
    results: [
      {
        item_index: 0,
        card_name: "Root Out",
        edition: "Shadows over Innistrad",
        finish: "Non-Foil",
        requested_quantity: 2,
        accepted_quantity: 1,
        status: "partial",
        buy_price: 1,
        cardkingdom_name: "Root Out",
        cardkingdom_edition: "Shadows Over Innistrad",
      },
      {
        item_index: 1,
        card_name: "Galvanic Blast",
        edition: "Duel Decks",
        finish: "Non-Foil",
        requested_quantity: 1,
        accepted_quantity: 0,
        status: "not_buying",
      },
    ],
  };

  it("exports what they're buying, under their own naming, capped at what they'll take", () => {
    const items = cardkingdomExportItems(validation, listings);

    expect(items).toHaveLength(1);
    expect(items[0].quantity).toBe(1);
    expect(items[0].card.set_name).toBe("Shadows Over Innistrad");
  });

  it("honours the preflight's own picks", () => {
    expect(cardkingdomExportItems(validation, listings, new Set([1]))).toEqual([]);
  });
});
