import type { Order } from "@/types";

/**
 * A bundle of orders that share the same buyer + shipping destination, so they
 * can be fulfilled (and packing-slipped) together. `combinable` is true when the
 * group holds more than one order.
 */
export interface OrderGroup {
  /** Normalized buyer+address key shared by every order in the group. */
  key: string;
  /** Orders in the group, preserving their original relative order. */
  orders: Order[];
  /** True when the group bundles more than one order (worth combining). */
  combinable: boolean;
}

function norm(value: string | undefined): string {
  return (value || "").trim().toLowerCase().replace(/\s+/g, " ");
}

/** Normalized identity key: buyer name + address (line1, city, state, postal). */
export function buyerGroupKey(order: Order): string {
  return [
    norm(order.buyer_name),
    norm(order.ship_to_address1),
    norm(order.ship_to_city),
    norm(order.ship_to_state),
    norm(order.ship_to_postal_code),
  ].join("|");
}

/**
 * Group orders that share the same buyer + shipping address. Pure: preserves the
 * input order of first appearance, never mutates the input. Groups of size > 1
 * are flagged `combinable`.
 */
export function groupOrdersByBuyer(orders: Order[]): OrderGroup[] {
  const byKey = new Map<string, Order[]>();
  const order: string[] = [];
  for (const o of orders) {
    const key = buyerGroupKey(o);
    let bucket = byKey.get(key);
    if (!bucket) {
      bucket = [];
      byKey.set(key, bucket);
      order.push(key);
    }
    bucket.push(o);
  }
  return order.map((key) => {
    const groupOrders = byKey.get(key) ?? [];
    return { key, orders: groupOrders, combinable: groupOrders.length > 1 };
  });
}
