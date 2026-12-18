import type { PullSheetImportResult, PullSheetItem } from "@/types";
import { describe, expect, it } from "vitest";
import { buildTcgPullSheetHtml } from "./buildTcgPullSheetHtml";

function item(overrides: Partial<PullSheetItem>): PullSheetItem {
  return {
    product_name: "Charizard",
    sku_id: "sku-1",
    condition: "NM",
    card_number: "4",
    set_name: "Base Set",
    quantity: 1,
    storage_locations: [],
    matched_count: 0,
    sold_count: 0,
    orders: [],
    status: "matched",
    ...overrides,
  };
}

function result(items: PullSheetItem[]): PullSheetImportResult {
  return { orders_processed: 1, items, total_matched: 0, total_unmatched: 0 };
}

describe("buildTcgPullSheetHtml shortage signalling", () => {
  it("flags a partial shortage (ordered 57, only 54 in inventory)", () => {
    const locs = Array.from({ length: 54 }, (_, i) => `Box A - 1 - ${i + 1}`);
    const html = buildTcgPullSheetHtml(result([item({ quantity: 57, storage_locations: locs })]));

    expect(html).toContain("Inventory Shortage");
    expect(html).toContain("order needs 57, only 54 in inventory");
    expect(html).toContain("(short 3)");
    // meta-line summary of total missing copies
    expect(html).toContain("3 short");
  });

  it("flags a fully missing item (ordered 2, none in inventory)", () => {
    const html = buildTcgPullSheetHtml(
      result([item({ product_name: "Pikachu", card_number: "58", set_name: "Jungle", quantity: 2 })])
    );

    expect(html).toContain("order needs 2, none in inventory");
    expect(html).toContain("(short 2)");
  });

  it("omits the shortage section when every line is fully covered", () => {
    const html = buildTcgPullSheetHtml(
      result([item({ quantity: 2, storage_locations: ["Box A - 1 - 1", "Box A - 1 - 2"] })])
    );

    expect(html).not.toContain("Inventory Shortage");
    expect(html).not.toContain("(short ");
    expect(html).not.toContain('class="meta-short"');
  });
});
