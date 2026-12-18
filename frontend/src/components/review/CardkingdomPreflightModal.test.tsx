import { makeCard, makeListingItem } from "@/__tests__/fixtures/cards";
import type { CardkingdomValidation } from "@/lib/api";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { CardkingdomPreflightModal } from "./CardkingdomPreflightModal";

const listings = [
  makeListingItem({
    card: makeCard({ id: "mtg-a", name: "Ranger's Guile", game: "mtg", tcgplayer_price_market: 0.05 }),
    finish: "Non-Foil",
    storage: { locationLabel: "MTG1", position: 9 },
  }),
  makeListingItem({
    card: makeCard({ id: "mtg-b", name: "Root Out", game: "mtg", tcgplayer_price_market: 0.12 }),
    finish: "Non-Foil",
    storage: { locationLabel: "MTG1", position: 2 },
  }),
  makeListingItem({
    card: makeCard({ id: "mtg-c", name: "Pathrazer of Ulamog", game: "mtg", tcgplayer_price_market: 1.51 }),
    finish: "Non-Foil",
    storage: { locationLabel: "MTG1", position: 5 },
  }),
];

const validation: CardkingdomValidation = {
  catalog_created_at: "2026-08-03 16:11:02",
  requested_cards: 3,
  accepted_cards: 2,
  estimated_total: 1.18,
  results: [
    {
      item_index: 0,
      card_name: "Ranger's Guile",
      edition: "Magic 2014",
      finish: "Non-Foil",
      requested_quantity: 1,
      accepted_quantity: 0,
      status: "not_buying",
    },
    {
      item_index: 1,
      card_name: "Root Out",
      edition: "Shadows over Innistrad",
      finish: "Non-Foil",
      requested_quantity: 1,
      accepted_quantity: 1,
      status: "available",
      buy_price: 0.03,
    },
    {
      item_index: 2,
      card_name: "Pathrazer of Ulamog",
      edition: "Rise of the Eldrazi",
      finish: "Non-Foil",
      requested_quantity: 1,
      accepted_quantity: 1,
      status: "available",
      buy_price: 1.15,
    },
  ],
};

function renderModal(onConfirm = vi.fn()) {
  render(
    <CardkingdomPreflightModal validation={validation} listings={listings} onCancel={vi.fn()} onConfirm={onConfirm} />
  );
  return onConfirm;
}

function setMinBuy(value: string) {
  fireEvent.change(screen.getByLabelText("Minimum buy price"), { target: { value } });
}

function setMinRate(value: string) {
  fireEvent.change(screen.getByLabelText("Minimum percent of market"), { target: { value } });
}

describe("CardkingdomPreflightModal", () => {
  beforeEach(() => localStorage.clear());

  it("lists only accepted cards, in stack order, with their slot", () => {
    renderModal();

    const names = screen.getAllByText(/Root Out|Pathrazer of Ulamog|Ranger's Guile/);
    expect(names.map((n) => n.textContent)).toEqual(["Root Out", "Pathrazer of Ulamog"]);
    expect(screen.getByText("MTG1 #2")).toBeInTheDocument();
    expect(screen.getByText("MTG1 #5")).toBeInTheDocument();
  });

  it("ticks a card off the pull list", () => {
    renderModal();
    expect(screen.getByText("Pulled 0 of 2")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Root Out"));

    expect(screen.getByText("Pulled 1 of 2")).toBeInTheDocument();
  });

  it("explains why the rest were skipped", () => {
    renderModal();
    fireEvent.click(screen.getByRole("button", { name: "Skipped (1)" }));

    const skipped = screen.getByText("Ranger's Guile").closest("div.rounded-lg");
    expect(within(skipped as HTMLElement).getByText("Not buying")).toBeInTheDocument();
    expect(screen.queryByText("Root Out")).not.toBeInTheDocument();
  });

  it("falls back to scan order when the cards have no storage slot", () => {
    render(
      <CardkingdomPreflightModal
        validation={validation}
        listings={listings.map((l) => ({ ...l, storage: undefined }))}
        onCancel={vi.fn()}
        onConfirm={vi.fn()}
      />
    );

    expect(screen.getByText("Scan #2")).toBeInTheDocument();
    expect(screen.getByText("Scan #3")).toBeInTheDocument();
  });

  it("shows the TCG market price and the buy rate next to each buy price", () => {
    renderModal();

    const pathrazer = screen.getByText("Pathrazer of Ulamog").closest("div.rounded-lg") as HTMLElement;
    expect(within(pathrazer).getByText("$1.15")).toBeInTheDocument();
    expect(within(pathrazer).getByText("mkt $1.51 · 76%")).toBeInTheDocument();
  });

  it("drops cards under the minimum buy price out of the pull list", () => {
    renderModal();
    setMinBuy("0.50");

    expect(screen.getByRole("button", { name: "Pull list (1)" })).toBeInTheDocument();
    expect(screen.queryByText("Root Out")).not.toBeInTheDocument();
    expect(screen.getByText("Pathrazer of Ulamog")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Skipped (2)" }));
    const rootOut = screen.getByText("Root Out").closest("div.rounded-lg") as HTMLElement;
    expect(within(rootOut).getByText("Under $0.50")).toBeInTheDocument();
  });

  it("excludes the filtered cards from the download", () => {
    const onConfirm = renderModal();
    setMinBuy("0.50");

    fireEvent.click(screen.getByRole("button", { name: "Download 1 accepted" }));

    expect(onConfirm).toHaveBeenCalledWith(new Set([2]), "download");
  });

  it("keeps only cards paying at least the minimum share of market", () => {
    renderModal();
    // Root Out pays 0.03 on a 0.12 market (25%); Pathrazer 1.15 on 1.51 (76%).
    setMinRate("50");

    expect(screen.getByRole("button", { name: "Pull list (1)" })).toBeInTheDocument();
    expect(screen.getByText("Pathrazer of Ulamog")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Skipped (2)" }));
    const rootOut = screen.getByText("Root Out").closest("div.rounded-lg") as HTMLElement;
    expect(within(rootOut).getByText("Under 50% of market")).toBeInTheDocument();
  });

  it("remembers the filters across preflights", () => {
    const { unmount } = render(
      <CardkingdomPreflightModal validation={validation} listings={listings} onCancel={vi.fn()} onConfirm={vi.fn()} />
    );
    setMinBuy("0.50");
    setMinRate("70");
    unmount();

    renderModal();

    expect(screen.getByLabelText("Minimum buy price")).toHaveValue(0.5);
    expect(screen.getByLabelText("Minimum percent of market")).toHaveValue(70);
    expect(screen.getByRole("button", { name: "Pull list (1)" })).toBeInTheDocument();
  });
});

describe("CardkingdomPreflightModal queue mode", () => {
  beforeEach(() => localStorage.clear());

  function renderQueueModal(onConfirm = vi.fn()) {
    render(
      <CardkingdomPreflightModal
        validation={validation}
        listings={listings}
        mode="queue"
        onCancel={vi.fn()}
        onConfirm={onConfirm}
      />
    );
    return onConfirm;
  }

  it("queues the picked cards instead of downloading them", () => {
    const onConfirm = renderQueueModal();

    fireEvent.click(screen.getByRole("button", { name: "Add 2 to buylist queue" }));

    expect(onConfirm).toHaveBeenCalledWith(new Set([1, 2]), "queue");
  });

  it("still allows a one-off download for just this session", () => {
    const onConfirm = renderQueueModal();

    fireEvent.click(screen.getByRole("button", { name: "Download now" }));

    expect(onConfirm).toHaveBeenCalledWith(new Set([1, 2]), "download");
  });
});
