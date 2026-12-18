import { makeListingItem, makeSettings } from "@/__tests__/fixtures/cards";
import type { BulkPublishResult } from "@/lib/api";
import {
  bulkPublishToEbay,
  enrichPrices,
  exportCardkingdomCsv,
  exportCsv,
  getEbayPrices,
  identifyCard,
  searchCards,
} from "@/lib/api";

function mockFetchResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(mockFetchResponse({}));
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("identifyCard", () => {
  it("sends FormData with file and includes use_ocr param", async () => {
    const file = new File(["img"], "card.jpg", { type: "image/jpeg" });
    vi.mocked(globalThis.fetch).mockResolvedValue(
      mockFetchResponse({ top_match: {}, alternatives: [], needs_review: false })
    );

    await identifyCard(file, true);

    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
    const [url, options] = vi.mocked(globalThis.fetch).mock.calls[0];
    expect(url).toContain("/identify/");
    expect(url).toContain("use_ocr=true");
    expect(options?.method).toBe("POST");
    expect(options?.body).toBeInstanceOf(FormData);
  });

  it("includes set_ids when provided", async () => {
    const file = new File(["img"], "card.jpg", { type: "image/jpeg" });
    vi.mocked(globalThis.fetch).mockResolvedValue(
      mockFetchResponse({ top_match: {}, alternatives: [], needs_review: false })
    );

    await identifyCard(file, true, ["base1", "base2"]);

    const [url] = vi.mocked(globalThis.fetch).mock.calls[0];
    expect(url).toContain("set_ids=base1");
    expect(url).toContain("set_ids=base2");
  });

  it("includes language when provided", async () => {
    const file = new File(["img"], "card.jpg", { type: "image/jpeg" });
    vi.mocked(globalThis.fetch).mockResolvedValue(
      mockFetchResponse({ top_match: {}, alternatives: [], needs_review: false })
    );

    await identifyCard(file, true, undefined, "ja");

    const [url] = vi.mocked(globalThis.fetch).mock.calls[0];
    expect(url).toContain("language=ja");
  });
});

describe("exportCsv", () => {
  it("sends JSON body and returns the Blob with the count of cards lacking photos", async () => {
    const mockBlob = new Blob(["csv,data"], { type: "text/csv" });
    const mockResponse = {
      ok: true,
      status: 200,
      headers: new Headers({ "X-Cards-Without-Photos": "2" }),
      blob: vi.fn().mockResolvedValue(mockBlob),
      text: vi.fn().mockResolvedValue("csv,data"),
    } as unknown as Response;
    vi.mocked(globalThis.fetch).mockResolvedValue(mockResponse);

    const items = [makeListingItem()];
    const settings = makeSettings();
    const result = await exportCsv(items, settings);

    expect(result.blob).toBeInstanceOf(Blob);
    expect(result.cardsWithoutPhotos).toBe(2);

    const [url, options] = vi.mocked(globalThis.fetch).mock.calls[0];
    expect(url).toContain("/export/csv");
    expect(options?.method).toBe("POST");
    expect(new Headers(options?.headers as HeadersInit).get("Content-Type")).toBe("application/json");
  });
});

describe("exportCardkingdomCsv", () => {
  it("posts items and language to the Card Kingdom endpoint", async () => {
    const mockBlob = new Blob(["Title,Edition,Foil,Qty"], { type: "text/csv" });
    vi.mocked(globalThis.fetch).mockResolvedValue({
      ok: true,
      blob: vi.fn().mockResolvedValue(mockBlob),
    } as unknown as Response);

    const items = [makeListingItem({ card: { ...makeListingItem().card, game: "mtg" } })];
    const result = await exportCardkingdomCsv(items, "en");

    expect(result).toBe(mockBlob);
    const [url, options] = vi.mocked(globalThis.fetch).mock.calls[0];
    expect(url).toContain("/export/cardkingdom/csv");
    expect(typeof options?.body).toBe("string");
    expect(JSON.parse(options?.body as string)).toMatchObject({ items, language: "en" });
  });
});

describe("getEbayPrices", () => {
  it("encodes query parameter", async () => {
    vi.mocked(globalThis.fetch).mockResolvedValue(mockFetchResponse({ q: "Pikachu", active_listings: 10 }));

    await getEbayPrices("Pikachu Base Set");

    const [url] = vi.mocked(globalThis.fetch).mock.calls[0];
    expect(url).toContain("q=Pikachu");
    expect(url).toContain("Base");
  });
});

describe("bulkPublishToEbay", () => {
  it("batches in groups of EBAY_PUBLISH_BATCH_SIZE", async () => {
    const items = Array.from({ length: 30 }, (_, i) => makeListingItem({ custom_label: `card-${i}` }));
    const settings = makeSettings();
    const batchResult: BulkPublishResult = {
      total: 0,
      published: 0,
      errors: 0,
      results: [],
    };

    // First batch: 25 items, second batch: 5 items (EBAY_PUBLISH_BATCH_SIZE = 25)
    vi.mocked(globalThis.fetch)
      .mockResolvedValueOnce(
        mockFetchResponse({
          ...batchResult,
          total: 25,
          results: items.slice(0, 25).map((item) => ({
            sku: item.custom_label,
            status: "published",
            listing_id: "lid-1",
          })),
        })
      )
      .mockResolvedValueOnce(
        mockFetchResponse({
          ...batchResult,
          total: 5,
          results: items.slice(25).map((item) => ({
            sku: item.custom_label,
            status: "published",
            listing_id: "lid-2",
          })),
        })
      );

    const result = await bulkPublishToEbay(items, settings);

    expect(globalThis.fetch).toHaveBeenCalledTimes(2);
    expect(result.total).toBe(30);
    expect(result.published).toBe(30);
  });

  it("calls onCardPublished for published results", async () => {
    const items = [makeListingItem({ custom_label: "card-1" })];
    const settings = makeSettings();
    const onCardPublished = vi.fn();

    vi.mocked(globalThis.fetch).mockResolvedValue(
      mockFetchResponse({
        total: 1,
        published: 1,
        errors: 0,
        results: [{ sku: "card-1", status: "published", listing_id: "lid" }],
      })
    );

    await bulkPublishToEbay(items, settings, "en", onCardPublished);

    expect(onCardPublished).toHaveBeenCalledTimes(1);
    expect(onCardPublished).toHaveBeenCalledWith(expect.objectContaining({ status: "published" }));
  });

  it("handles batch failure by creating error results", async () => {
    const items = [makeListingItem({ custom_label: "card-err" })];
    const settings = makeSettings();
    const onCardProcessed = vi.fn();

    vi.mocked(globalThis.fetch).mockRejectedValue(new Error("Network error"));

    const result = await bulkPublishToEbay(items, settings, "en", undefined, onCardProcessed);

    expect(result.errors).toBe(1);
    expect(result.results[0].status).toBe("error");
    expect(onCardProcessed).toHaveBeenCalledTimes(1);
  });

  it("stops at an expired eBay sign-in and gives every card the plain message", async () => {
    const items = Array.from({ length: 30 }, (_, i) => makeListingItem({ custom_label: `card-${i}` }));
    const detail = "Your eBay sign-in has expired or was revoked. Sign in to eBay again in Settings → eBay Account.";
    vi.mocked(globalThis.fetch).mockResolvedValue(mockFetchResponse({ detail, reason: "ebay_sign_in_required" }, 401));

    const result = await bulkPublishToEbay(items, makeSettings());

    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
    expect(result.errors).toBe(30);
    expect(result.results.every((r) => r.error === detail)).toBe(true);
  });
});

describe("enrichPrices", () => {
  it("sends single batch for <= 500 card IDs", async () => {
    const cardIds = ["id-1", "id-2"];
    vi.mocked(globalThis.fetch).mockResolvedValue(
      mockFetchResponse({
        prices: { "id-1": { market: 1.0 }, "id-2": { market: 2.0 } },
      })
    );

    const result = await enrichPrices(cardIds);

    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
    expect(result["id-1"].market).toBe(1.0);
    expect(result["id-2"].market).toBe(2.0);
  });

  it("sends multiple batches for > 500 card IDs and merges results", async () => {
    const cardIds = Array.from({ length: 600 }, (_, i) => `id-${i}`);
    const batch1Prices: Record<string, { market: number }> = {};
    const batch2Prices: Record<string, { market: number }> = {};
    for (let i = 0; i < 500; i++) batch1Prices[`id-${i}`] = { market: i };
    for (let i = 500; i < 600; i++) batch2Prices[`id-${i}`] = { market: i };

    vi.mocked(globalThis.fetch)
      .mockResolvedValueOnce(mockFetchResponse({ prices: batch1Prices }))
      .mockResolvedValueOnce(mockFetchResponse({ prices: batch2Prices }));

    const result = await enrichPrices(cardIds);

    // Both batches run in parallel via Promise.all, so fetch is called twice
    expect(globalThis.fetch).toHaveBeenCalledTimes(2);
    expect(result["id-0"].market).toBe(0);
    expect(result["id-599"].market).toBe(599);
  });
});

describe("searchCards", () => {
  it("encodes query and limit", async () => {
    vi.mocked(globalThis.fetch).mockResolvedValue(mockFetchResponse([]));

    await searchCards("Charizard", 10);

    const [url] = vi.mocked(globalThis.fetch).mock.calls[0];
    expect(url).toContain("q=Charizard");
    expect(url).toContain("limit=10");
  });

  it("passes an abort signal to fetch", async () => {
    vi.mocked(globalThis.fetch).mockResolvedValue(mockFetchResponse([]));
    const controller = new AbortController();

    await searchCards("Pikachu", 20, "en", "pokemon", controller.signal);

    const [, options] = vi.mocked(globalThis.fetch).mock.calls[0];
    expect(options?.signal).toBe(controller.signal);
  });
});
