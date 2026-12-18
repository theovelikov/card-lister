import type { CardkingdomOffer, CardkingdomOfferScan } from "@/types";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CardkingdomOffersView } from "./CardkingdomOffersView";

const scanCardkingdomOffers = vi.fn();
const getCachedCardkingdomOffers = vi.fn();
const queueCardkingdomSlots = vi.fn();

// jsdom gives the scroll container zero height, so the real virtualizer renders
// no rows at all. Render a fixed window instead, like the browser would: enough
// for every small fixture, without drawing all 501 rows of the line-cap test.
const RENDERED_ROWS = 50;
vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: ({ count, estimateSize }: { count: number; estimateSize: () => number }) => ({
    getTotalSize: () => count * estimateSize(),
    getVirtualItems: () =>
      Array.from({ length: Math.min(count, RENDERED_ROWS) }, (_, index) => ({
        index,
        key: index,
        start: index * estimateSize(),
        size: estimateSize(),
      })),
  }),
}));

vi.mock("@/lib/api", () => ({
  scanCardkingdomOffers: (...args: unknown[]) => scanCardkingdomOffers(...args),
  getCachedCardkingdomOffers: () => getCachedCardkingdomOffers(),
  queueCardkingdomSlots: (...args: unknown[]) => queueCardkingdomSlots(...args),
}));

function offer(overrides: Partial<CardkingdomOffer> = {}): CardkingdomOffer {
  return {
    storage_location: "MTG1-1-1",
    item_id: "1111",
    card_id: "mtg-akr-1-en",
    card_name: "Angel of Sanctions",
    set_name: "Amonkhet Remastered",
    card_number: "1",
    finish: "Non-Foil",
    condition: "NM",
    image_url: null,
    ck_status: "available",
    ck_match_method: "scryfall_id",
    ck_nm_buy_price: 1.0,
    ck_cash: 1.0,
    ck_variation: "",
    ck_product_url: null,
    ck_edition: "Amonkhet Remastered",
    market_price: 2.0,
    tcgplayer_url: null,
    ebay_price: 3.99,
    days_listed: 4,
    views: 0,
    watchers: 0,
    queued: false,
    ...overrides,
  };
}

function scan(items: CardkingdomOffer[]): CardkingdomOfferScan {
  return {
    total_scanned: items.length,
    total_buying: items.filter((i) => i.ck_cash).length,
    total_unmatched: 0,
    total_queued: 0,
    ck_cash_total: items.reduce((sum, i) => sum + (i.ck_cash ?? 0), 0),
    market_total: items.reduce((sum, i) => sum + (i.market_price ?? 0), 0),
    catalog_created_at: "2026-08-19 18:07:50",
    scan_duration_seconds: 13.5,
    scanned_at: Date.now() / 1000,
    scanned_at_iso: new Date().toISOString(),
    items,
  };
}

/** Render a loaded scan, optionally switching off the default Recommended filter. */
async function renderWith(items: CardkingdomOffer[], filter?: string) {
  getCachedCardkingdomOffers.mockResolvedValue(scan(items));
  render(<CardkingdomOffersView />);
  // Only rendered once the cached scan has landed.
  await screen.findByText(/scanned in 13.5s/);
  if (filter) fireEvent.click(screen.getByText(filter));
}

function table() {
  // The filter chips also render counts; scope assertions to the row area.
  return screen.getByText("Card").closest("div")!.parentElement!.parentElement!;
}

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
});

describe("buy rate", () => {
  it("shows the cash offer as a share of TCGplayer market", async () => {
    await renderWith([offer({ ck_cash: 1.0, market_price: 2.0 })]);

    expect(screen.getByText("50%")).toBeInTheDocument();
  });

  it("shows a dash rather than a rate when the card has no market price", async () => {
    await renderWith([offer({ market_price: null })], "All");

    expect(within(table()).queryByText(/^\d+%$/)).not.toBeInTheDocument();
  });

  it("converts cash to store credit at the configured multiplier", async () => {
    await renderWith([offer({ ck_cash: 2.0 })]);

    // Default bonus is 1.3x.
    expect(screen.getByText("$2.60")).toBeInTheDocument();
  });
});

describe("thresholds", () => {
  it("recommends only the cards clearing the minimum buy rate", async () => {
    await renderWith([
      offer({ storage_location: "MTG1-1-1", card_name: "Angel of Sanctions", ck_cash: 1.6, market_price: 2.0 }),
      offer({ storage_location: "MTG1-1-2", card_name: "Gust Walker", ck_cash: 0.2, market_price: 2.0 }),
    ]);

    // Default minimum rate is 50%: 80% is in, 10% is out.
    expect(screen.getByText("Angel of Sanctions")).toBeInTheDocument();
    expect(screen.queryByText("Gust Walker")).not.toBeInTheDocument();
  });

  it("keeps every buying card under the Buying filter regardless of rate", async () => {
    await renderWith([
      offer({ storage_location: "MTG1-1-1", card_name: "Angel of Sanctions", ck_cash: 1.6 }),
      offer({ storage_location: "MTG1-1-2", card_name: "Gust Walker", ck_cash: 0.2 }),
    ]);

    fireEvent.click(screen.getByText("Buying"));

    expect(screen.getByText("Gust Walker")).toBeInTheDocument();
  });
});

describe("cards Card Kingdom's CSV importer cannot express", () => {
  it("flags a printing they catalog under a variation", async () => {
    await renderWith([offer({ ck_variation: "Extended Art", ck_cash: 1.6 })]);

    expect(screen.getByText("Extended Art")).toBeInTheDocument();
  });

  it("flags a card that matched more than one of their products", async () => {
    await renderWith([offer({ ck_status: "ambiguous", ck_cash: 1.6 })], "Manual entry");

    expect(screen.getByText("Ambiguous")).toBeInTheDocument();
  });
});

describe("queueing", () => {
  it("sends the selected slots and marks them queued", async () => {
    queueCardkingdomSlots.mockResolvedValue({ added: 1, updated: 0, total: 1 });
    await renderWith([offer({ ck_cash: 1.6 })]);

    fireEvent.click(within(table()).getAllByRole("checkbox")[1]);
    fireEvent.click(screen.getByRole("button", { name: /Add 1 to pull queue/ }));

    await waitFor(() => expect(queueCardkingdomSlots).toHaveBeenCalledWith(["MTG1-1-1"]));
    await screen.findByText("Queued");
  });

  it("cannot select a card they are not buying", async () => {
    await renderWith([offer({ ck_cash: null, ck_status: "not_buying" })], "All");

    const rowCheckbox = within(table()).getAllByRole("checkbox")[1];
    expect(rowCheckbox).toBeDisabled();
  });

  it("warns instead of queueing when the selection exceeds Card Kingdom's line cap", async () => {
    const many = Array.from({ length: 501 }, (_, index) =>
      offer({
        storage_location: `MTG1-1-${index}`,
        card_id: `mtg-akr-${index}-en`,
        card_name: index === 0 ? "Angel of Sanctions" : `Card ${index}`,
        ck_cash: 1.6,
      })
    );
    await renderWith(many);

    fireEvent.click(within(table()).getAllByRole("checkbox")[0]);

    expect(await screen.findByText(/imports at most 500 lines/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Add 501 to pull queue/ })).toBeDisabled();
  });
});

describe("postage", () => {
  it("shows what the order is worth after the cost of shipping it", async () => {
    await renderWith([
      offer({ storage_location: "MTG1-1-1", ck_cash: 1.6 }),
      offer({ storage_location: "MTG1-1-2", card_name: "Gust Walker", ck_cash: 1.6 }),
    ]);

    fireEvent.click(within(table()).getAllByRole("checkbox")[0]);

    // $3.20 of cash against the $5 default postage — a losing order, in red.
    const net = await screen.findByText("$-1.80");
    expect(net.className).toContain("text-red-500");
  });
});
