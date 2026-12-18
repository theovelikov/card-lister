import type { Order } from "@/types";
import { describe, expect, it } from "vitest";
import { buyerGroupKey, groupOrdersByBuyer } from "./orderGrouping";

function mkOrder(partial: Partial<Order>): Order {
  return {
    order_id: "o1",
    status: "AWAITING_SHIPMENT",
    payment_status: "PAID",
    creation_date: "2026-07-18",
    buyer_name: "Ash Ketchum",
    total: 10,
    ship_to_name: "Ash Ketchum",
    ship_to_address1: "1 Pallet Rd",
    ship_to_address2: "",
    ship_to_city: "Pallet Town",
    ship_to_state: "KT",
    ship_to_postal_code: "00001",
    ship_to_country: "US",
    buyer_phone: "",
    line_items: [],
    ...partial,
  };
}

describe("buyerGroupKey", () => {
  it("normalizes case and whitespace", () => {
    const a = mkOrder({ buyer_name: "Ash Ketchum", ship_to_address1: "1 Pallet Rd" });
    const b = mkOrder({ buyer_name: "  ash   ketchum ", ship_to_address1: "1  pallet rd" });
    expect(buyerGroupKey(a)).toBe(buyerGroupKey(b));
  });

  it("differs when the postal code differs", () => {
    const a = mkOrder({ ship_to_postal_code: "00001" });
    const b = mkOrder({ ship_to_postal_code: "00002" });
    expect(buyerGroupKey(a)).not.toBe(buyerGroupKey(b));
  });
});

describe("groupOrdersByBuyer", () => {
  it("combines same-buyer, same-address orders", () => {
    const orders = [
      mkOrder({ order_id: "a" }),
      mkOrder({ order_id: "b" }),
      mkOrder({ order_id: "c", buyer_name: "Misty", ship_to_address1: "2 Cerulean St" }),
    ];
    const groups = groupOrdersByBuyer(orders);
    expect(groups).toHaveLength(2);
    expect(groups[0].orders.map((o) => o.order_id)).toEqual(["a", "b"]);
    expect(groups[0].combinable).toBe(true);
    expect(groups[1].orders.map((o) => o.order_id)).toEqual(["c"]);
    expect(groups[1].combinable).toBe(false);
  });

  it("preserves first-appearance order and does not mutate the input", () => {
    const orders = [
      mkOrder({ order_id: "x", buyer_name: "Brock", ship_to_address1: "9 Pewter Ave" }),
      mkOrder({ order_id: "y" }),
      mkOrder({ order_id: "z", buyer_name: "Brock", ship_to_address1: "9 Pewter Ave" }),
    ];
    const snapshot = orders.map((o) => o.order_id);
    const groups = groupOrdersByBuyer(orders);
    expect(groups.map((g) => g.orders[0].order_id)).toEqual(["x", "y"]);
    expect(groups[0].orders.map((o) => o.order_id)).toEqual(["x", "z"]);
    expect(orders.map((o) => o.order_id)).toEqual(snapshot);
  });

  it("returns an empty array for no orders", () => {
    expect(groupOrdersByBuyer([])).toEqual([]);
  });
});
