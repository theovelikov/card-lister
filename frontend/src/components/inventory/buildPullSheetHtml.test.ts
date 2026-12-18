import type { Order, OrderLineItem } from "@/types";
import { describe, expect, it } from "vitest";
import { buildFulfillmentDocsHtml } from "./buildPackingSlipHtml";
import { buildPullSheetHtml } from "./buildPullSheetHtml";

const line = (over: Partial<OrderLineItem> = {}): OrderLineItem => ({
  item_id: "ITEM1",
  title: "Togepi - Ascended Heroes (NM) Love Ball Reverse Holo 80/217",
  sku: "Box4-7-6",
  quantity: 1,
  price: 8.17,
  storage_location: null,
  storage_locations: [],
  inventory_id: null,
  inventory_ids: [],
  ...over,
});

const order = (items: OrderLineItem[]): Order =>
  ({
    order_id: "12-00000-00002",
    status: "AWAITING_SHIPMENT",
    payment_status: "PAID",
    creation_date: "2026-07-30T03:56:24Z",
    buyer_name: "cardfan42",
    buyer_phone: "",
    ship_to_name: "Sam Rivera",
    ship_to_address1: "42 Example St",
    ship_to_address2: "",
    ship_to_city: "Springfield",
    ship_to_state: "TX",
    ship_to_postal_code: "00042",
    ship_to_country: "US",
    total: 8.17,
    line_items: items,
  }) satisfies Order;

describe("buildPullSheetHtml", () => {
  it("prints one row per card owed, not per location resolved", () => {
    // The incident: a qty-3 line that resolved a single location printed one
    // line, so you'd pull one card and ship the order two short.
    const html = buildPullSheetHtml([order([line({ quantity: 3, storage_locations: ["Box7-5-13"] })])]);

    // Locations render split into a box header + position column.
    expect(html).toContain("Box7");
    expect(html).toContain("5-13");
    expect((html.match(/Togepi/g) ?? []).length).toBe(3);
    expect(html).toContain("No Location");
  });

  it("prints a fully located line once per copy with no unknown slots", () => {
    const locs = ["Box6-12-114", "Box7-5-13", "Box7-5-60"];
    const html = buildPullSheetHtml([order([line({ quantity: 3, storage_locations: locs })])]);

    expect((html.match(/Togepi/g) ?? []).length).toBe(3);
    expect(html).not.toContain("No Location");
    for (const pos of ["12-114", "5-13", "5-60"]) expect(html).toContain(pos);
  });

  it("puts an entirely unresolved line under No Location, once per copy", () => {
    const html = buildPullSheetHtml([order([line({ quantity: 2 })])]);

    expect(html).toContain("No Location");
    expect((html.match(/Togepi/g) ?? []).length).toBe(2);
  });

  it("prints fulfillment docs for shipped orders it is handed", () => {
    // Buying the eBay label flips an order to SHIPPED before its cards are pulled.
    const shipped = { ...order([line({ storage_locations: ["Box7-5-13"] })]), status: "SHIPPED" } satisfies Order;
    const html = buildFulfillmentDocsHtml([shipped]);

    expect(html).toContain("5-13");
    expect(html).toContain("Sam Rivera");
  });
});
