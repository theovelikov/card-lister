import type { Order } from "@/types";
import { describe, expect, it } from "vitest";
import { buildPackingSlipHtml } from "./buildPackingSlipHtml";

const order = {
  order_id: "12-34567-89012",
  status: "AWAITING_SHIPMENT",
  payment_status: "PAID",
  creation_date: "2026-07-18T12:00:00Z",
  buyer_name: "Pika Fan",
  buyer_phone: "555-867-5309",
  ship_to_name: "Pika Fan",
  ship_to_address1: "123 Kanto Way",
  ship_to_address2: "Apt 25",
  ship_to_city: "Pallet Town",
  ship_to_state: "CA",
  ship_to_postal_code: "90210",
  ship_to_country: "US",
  total: 12.34,
  line_items: [],
} satisfies Order;

describe("buildPackingSlipHtml", () => {
  it("matches the TCGplayer #10-window address and fold-line layout", () => {
    const html = buildPackingSlipHtml([order]);

    expect(html).toContain("top:1.975in;left:.85in");
    expect(html).toContain("width:3.625in;height:.95in");
    expect(html).toContain("top:3.35in");
    expect(html).toContain("<span>Fold Line</span>");
    expect(html.match(/class="ps-fold"/g)).toHaveLength(1);
    expect(html).toContain('<div class="ps-phone">555-867-5309</div>');
    expect(html).not.toContain("<div>555-867-5309</div>");
  });

  it("shows the total quantity of cards on each packing slip", () => {
    const html = buildPackingSlipHtml([
      {
        ...order,
        line_items: [
          {
            item_id: "item-1",
            title: "Pikachu",
            quantity: 2,
            price: 1.5,
            sku: "PIKA-1",
            storage_location: "Box-1",
            storage_locations: ["Box-1", "Box-2"],
            inventory_id: 1,
            inventory_ids: [1, 2],
          },
          {
            item_id: "item-2",
            title: "Raichu",
            quantity: 1,
            price: 2,
            sku: "RAI-1",
            storage_location: "Box-3",
            storage_locations: ["Box-3"],
            inventory_id: 3,
            inventory_ids: [3],
          },
        ],
      },
    ]);

    expect(html).toContain('<div class="ps-card-count">3 cards</div>');
  });

  it("builds a standalone packing slip for a shipped order", () => {
    const html = buildPackingSlipHtml([{ ...order, status: "SHIPPED" }]);

    expect(html).toContain("12-34567-89012");
    expect(html).not.toContain("No pending orders to pack.");
  });
});
