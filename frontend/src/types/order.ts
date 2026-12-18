export interface OrderLineItem {
  item_id: string;
  line_item_id?: string;
  title: string;
  sku: string;
  quantity: number;
  price: number;
  storage_location: string | null;
  storage_locations: string[];
  inventory_id: number | null;
  inventory_ids: number[];
  image_url?: string;
  /** Fewer real inventory rows resolved than the ordered quantity — whatever
   *  location is shown (if any) does not account for the whole line. */
  location_unresolved?: boolean;
  auto_sold?: boolean;
  card_name?: string;
  set_name?: string;
  card_number?: string;
  condition?: string;
  finish?: string;
}

export interface Order {
  order_id: string;
  status: string;
  payment_status: string;
  creation_date: string;
  buyer_name: string;
  total: number;
  ship_to_name: string;
  ship_to_address1: string;
  ship_to_address2: string;
  ship_to_city: string;
  ship_to_state: string;
  ship_to_postal_code: string;
  ship_to_country: string;
  buyer_phone: string;
  line_items: OrderLineItem[];
}

export interface OrderSyncInfo {
  auto_sold: number;
  reverted: number;
  skipped: number;
  warnings: string[];
}

export interface OrdersResponse {
  orders?: Order[];
  sync?: OrderSyncInfo | null;
  /** Server served stale-but-cached orders and is revalidating in the background. */
  stale?: boolean;
}
