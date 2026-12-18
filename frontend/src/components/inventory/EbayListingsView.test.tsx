import type { InventoryCacheItem } from "@/types";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { EbayListingsView } from "./EbayListingsView";

function makeItem(overrides: Partial<InventoryCacheItem>): InventoryCacheItem {
  return {
    item_id: "1",
    sku: "BOX1-1",
    title: "Pikachu 025/165 (NM)",
    price: 5.0,
    quantity: 1,
    quantity_sold: 0,
    image_url: "https://example.com/a.jpg",
    ...overrides,
  };
}

const cacheResponse = (items: InventoryCacheItem[]) => ({
  metadata: {
    fetched_at: Math.floor(Date.now() / 1000) - 120,
    fetched_at_iso: "",
    total_items: items.length,
    total_from_api: items.length,
    total_pages: 1,
    environment: "PRODUCTION",
    fetch_duration_seconds: 1,
  },
  total_items: items.length,
  is_stale: false,
  age_seconds: 120,
  items,
});

const dupsResponse = (titles: string[]) => ({
  total_duplicates: titles.length,
  total_affected_items: titles.length * 2,
  is_stale: false,
  cache_fetched_at: "",
  groups: titles.map((t) => ({ title: t, count: 2, items: [] })),
});

const metricsResponse = (metrics: Record<string, { views: number | null; watchers: number | null }>) => ({
  metrics: Object.fromEntries(Object.entries(metrics).map(([k, v]) => [k, { ...v, date: "2026-07-14" }])),
  latest_date: "2026-07-14",
});

function mockFetchByUrl(bodies: { cache: unknown; dups: unknown; metrics: unknown }) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = input instanceof Request ? input.url : String(input);
    let body: unknown;
    if (url.includes("listing-metrics")) body = bodies.metrics;
    else if (url.includes("duplicates")) body = bodies.dups;
    else body = bodies.cache;
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("EbayListingsView", () => {
  it("renders stat tiles, filter chips, and views column", async () => {
    const items = [
      makeItem({ item_id: "1", sku: "BOX1-1", title: "Pikachu 025/165 (NM)", price: 5, quantity: 1 }),
      makeItem({
        item_id: "2",
        sku: "BOX1-2",
        title: "Charizard 006/165 (LP)",
        price: 20,
        quantity: 0,
        quantity_sold: 2,
        image_url: undefined,
      }),
    ];
    mockFetchByUrl({
      cache: cacheResponse(items),
      dups: dupsResponse(["Pikachu 025/165 (NM)"]),
      metrics: metricsResponse({ "1": { views: 12, watchers: 3 }, "2": { views: null, watchers: null } }),
    });

    await act(async () => {
      render(<EbayListingsView visible />);
    });

    // Stat tiles
    expect(screen.getByText("Listings")).toBeInTheDocument();
    expect(screen.getByText("Avg Price")).toBeInTheDocument();
    expect(screen.getByText("Duplicate Titles")).toBeInTheDocument();

    // Quick-filter chips with counts
    expect(screen.getByRole("button", { name: /Duplicates 1/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Sold out 1/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /No image 1/ })).toBeInTheDocument();

    // Sortable Views column header
    expect(screen.getByRole("button", { name: /Views/ })).toBeInTheDocument();
  });

  it("sold-out chip filters the footer count", async () => {
    const items = [
      makeItem({ item_id: "1", quantity: 1 }),
      makeItem({ item_id: "2", sku: "BOX1-2", title: "Charizard 006/165 (LP)", quantity: 0 }),
    ];
    mockFetchByUrl({
      cache: cacheResponse(items),
      dups: dupsResponse([]),
      metrics: metricsResponse({}),
    });

    await act(async () => {
      render(<EbayListingsView visible />);
    });

    expect(screen.getByText(/Showing 2 of 2 listings/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Sold out 1/ }));
    expect(screen.getByText(/Showing 1 of 2 listings/)).toBeInTheDocument();
  });
});
