import { makeCard, makeListingItem } from "@/__tests__/fixtures/cards";
import type { CardkingdomQueueRow } from "@/lib/api";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import CardkingdomQueuePage from "./CardkingdomQueuePage";

const getCardkingdomQueue = vi.fn();
const removeFromCardkingdomQueue = vi.fn();
const clearCardkingdomQueue = vi.fn();
const validateCardkingdomBuylist = vi.fn();
const exportCardkingdomCsv = vi.fn();
const initiateCardkingdomSell = vi.fn();
const getOpenCardkingdomSellOrders = vi.fn();
const getCachedCardkingdomOffers = vi.fn();

vi.mock("@/lib/api", () => ({
  getCardkingdomQueue: (...args: unknown[]) => getCardkingdomQueue(...args),
  removeFromCardkingdomQueue: (...args: unknown[]) => removeFromCardkingdomQueue(...args),
  clearCardkingdomQueue: (...args: unknown[]) => clearCardkingdomQueue(...args),
  validateCardkingdomBuylist: (...args: unknown[]) => validateCardkingdomBuylist(...args),
  exportCardkingdomCsv: (...args: unknown[]) => exportCardkingdomCsv(...args),
  initiateCardkingdomSell: (...args: unknown[]) => initiateCardkingdomSell(...args),
  getOpenCardkingdomSellOrders: () => getOpenCardkingdomSellOrders(),
  cancelCardkingdomSell: vi.fn(),
  confirmCardkingdomSell: vi.fn(),
  getCachedCardkingdomOffers: () => getCachedCardkingdomOffers(),
  scanCardkingdomOffers: vi.fn(),
  queueCardkingdomSlots: vi.fn(),
}));

/** The page opens on the eBay-listings tab; these tests are about the queue. */
async function openQueueTab() {
  render(<CardkingdomQueuePage />);
  await userEvent.click(screen.getByRole("tab", { name: /Pull queue/ }));
}

function queueRow(overrides: Partial<CardkingdomQueueRow> & { name: string; position: number }): CardkingdomQueueRow {
  const { name, position, ...rest } = overrides;
  const card = makeCard({ id: `mtg-${name}`, name, game: "mtg", tcgplayer_price_market: 1.5 });
  return {
    queue_key: `slot:MTG1#${position}`,
    card_name: name,
    edition: "Dominaria United",
    finish: "Non-Foil",
    quantity: 1,
    storage_label: `MTG1 #${position}`,
    session_id: "session-a",
    added_at: "2026-08-04T00:00:00Z",
    item: makeListingItem({ card, finish: "Non-Foil", storage: { locationLabel: "MTG1", position } }),
    ...rest,
  };
}

const ROWS = [queueRow({ name: "Shivan", position: 10 }), queueRow({ name: "Llanowar Elves", position: 2 })];

describe("CardkingdomQueuePage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    getCardkingdomQueue.mockResolvedValue({ items: ROWS, count: 2, total_quantity: 2 });
    getOpenCardkingdomSellOrders.mockResolvedValue({ orders: [], count: 0 });
    getCachedCardkingdomOffers.mockResolvedValue(null);
    URL.createObjectURL = vi.fn(() => "blob:csv");
    URL.revokeObjectURL = vi.fn();
  });

  it("lists the queue in pull order, not the order it was added", async () => {
    await openQueueTab();

    await screen.findByText("Shivan");
    const slots = screen.getAllByText(/^MTG1 #\d+$/).map((el) => el.textContent);
    expect(slots).toEqual(["MTG1 #2", "MTG1 #10"]);
  });

  it("takes a card back off the queue", async () => {
    removeFromCardkingdomQueue.mockResolvedValue({ removed: 1, count: 1 });
    await openQueueTab();
    await screen.findByText("Shivan");

    const row = screen.getByText("Shivan").closest("div.rounded-lg") as HTMLElement;
    await userEvent.click(within(row).getByTitle("Remove from queue"));

    expect(removeFromCardkingdomQueue).toHaveBeenCalledWith(["slot:MTG1#10"]);
    await waitFor(() => expect(screen.queryByText("Shivan")).not.toBeInTheDocument());
  });

  it("re-prices the whole queue against the live buylist before exporting", async () => {
    validateCardkingdomBuylist.mockResolvedValue({
      requested_cards: 2,
      accepted_cards: 1,
      estimated_total: 0.5,
      results: [
        {
          item_index: 0,
          card_name: "Shivan",
          edition: "Dominaria United",
          finish: "Non-Foil",
          requested_quantity: 1,
          accepted_quantity: 0,
          status: "not_buying",
        },
        {
          item_index: 1,
          card_name: "Llanowar Elves",
          edition: "Dominaria United",
          finish: "Non-Foil",
          requested_quantity: 1,
          accepted_quantity: 1,
          status: "available",
          buy_price: 0.5,
          cardkingdom_name: "Llanowar Elves",
          cardkingdom_edition: "Dominaria United (foil-etched)",
        },
      ],
    });
    initiateCardkingdomSell.mockResolvedValue({
      order: { order_id: "abc", card_count: 1, storage_locations: ["MTG1-2"] },
      accepted: [{ storage_location: "MTG1-2" }],
      rejected: [],
    });
    await openQueueTab();
    await screen.findByText("Shivan");

    await userEvent.click(screen.getByRole("button", { name: /Price and sell/ }));

    await screen.findByText("Card Kingdom buylist preflight");
    expect(validateCardkingdomBuylist).toHaveBeenCalledWith(ROWS.map((row) => row.item));

    await userEvent.click(screen.getByRole("button", { name: "Sell 1 to Card Kingdom" }));

    // Only the card they're still buying, addressed by its storage slot.
    await waitFor(() => expect(initiateCardkingdomSell).toHaveBeenCalledWith(["MTG1-2"]));
    // Staging an order neither empties the queue nor ends anything on eBay —
    // the pending-order panel does that after the user confirms the upload.
    expect(clearCardkingdomQueue).not.toHaveBeenCalled();
    expect(screen.getByText("Llanowar Elves")).toBeInTheDocument();
  });

  it("shows the staged order as pending until the user confirms they submitted it", async () => {
    getOpenCardkingdomSellOrders.mockResolvedValue({
      orders: [
        {
          order_id: "abc",
          status: "awaiting_confirmation",
          storage_locations: ["MTG1-2"],
          accepted_locations: null,
          csv_content: "Llanowar Elves,Dominaria United,FALSE,1",
          card_count: 1,
          line_count: 1,
          estimated_cash: 0.5,
          estimated_market: 1.5,
          takedown_json: null,
          error: null,
          created_at: "2026-08-19T00:00:00Z",
          confirmed_at: null,
        },
      ],
      count: 1,
    });
    await openQueueTab();

    expect(await screen.findByText(/Sell order ready/)).toBeInTheDocument();
    expect(screen.getByText(/still listed on eBay/)).toBeInTheDocument();
  });

  it("only clears the queue once that is confirmed", async () => {
    clearCardkingdomQueue.mockResolvedValue({ removed: 2, count: 0 });
    await openQueueTab();
    await screen.findByText("Shivan");

    await userEvent.click(screen.getByRole("button", { name: /Clear queue/ }));
    expect(clearCardkingdomQueue).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: "Keep queue" }));
    expect(clearCardkingdomQueue).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: /Clear queue/ }));
    const dialog = screen.getByText("Clear the buylist queue?").closest("div") as HTMLElement;
    await userEvent.click(within(dialog).getByRole("button", { name: /Clear queue/ }));

    expect(clearCardkingdomQueue).toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByText("Shivan")).not.toBeInTheDocument());
  });
});
