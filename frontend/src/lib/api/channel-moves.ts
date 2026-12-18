import { API_BASE, authFetch, handleResponse } from "./client";

// One moved card's compact description, surfaced in results and the panel.
export interface MoveCardSummary {
  storage_location: string;
  card_name: string;
  set_name: string;
  card_number: string;
  condition: string;
  finish: string;
  tcgplayer_sku_id: string | null;
}

export interface MoveSkipped {
  location_id: number;
  reason: string;
}

export interface MoveSourceUpdate {
  ebay_item_id: string;
  action: "revised" | "ended" | "error";
  new_quantity?: number;
  status?: string;
  error?: string;
}

export interface MoveToTcgplayerResult {
  status: string;
  moved: number;
  skipped: MoveSkipped[];
  unmatched: MoveCardSummary[];
  source_updates: MoveSourceUpdate[];
  add_csv: string;
  move_id: number | null;
}

export interface InitiateMoveToEbayResult {
  status: string;
  staged: number;
  skipped: MoveSkipped[];
  removal_csv: string;
  move_id: number | null;
}

export interface ChannelMove {
  id: number;
  direction: "ebay_to_tcg" | "tcg_to_ebay" | "oversell_removal";
  status: string;
  storage_locations: string[] | null;
  card_summary: MoveCardSummary[] | null;
  add_csv: string;
  removal_csv: string;
  images: Record<string, string[]> | null;
  created_at: string;
}

export interface ConfirmMoveResult {
  status: "completed" | "partial" | "error";
  move_id: number;
  published?: number;
  updated_existing?: number;
  errors?: number;
  completed?: number;
  pending?: number;
  unmatched?: MoveCardSummary[];
  already?: boolean;
  error?: string;
}

// eBay -> TCGplayer (immediate): reduce/end the eBay listing, create TCG rows,
// return an "Add to Quantity" CSV to upload.
export async function moveToTcgplayer(locationIds: number[], language = "en"): Promise<MoveToTcgplayerResult> {
  const resp = await authFetch(`${API_BASE}/moves/move-to-tcgplayer`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ location_ids: locationIds, language }),
  });
  return handleResponse(resp);
}

// TCGplayer -> eBay (stage only): mark TCG rows pending, return a removal CSV.
// The eBay listing is created later via confirmMove.
export async function initiateMoveToEbay(
  locationIds: number[],
  images: Record<string, string[]>,
  language = "en"
): Promise<InitiateMoveToEbayResult> {
  const resp = await authFetch(`${API_BASE}/moves/move-to-ebay/initiate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ location_ids: locationIds, images, language }),
  });
  return handleResponse(resp);
}

export async function listPendingMoves(): Promise<{ moves: ChannelMove[]; total: number }> {
  const resp = await authFetch(`${API_BASE}/moves`);
  return handleResponse(resp);
}

export async function confirmMove(moveId: number): Promise<ConfirmMoveResult> {
  const resp = await authFetch(`${API_BASE}/moves/${moveId}/confirm`, { method: "POST" });
  return handleResponse(resp);
}

export async function cancelMove(moveId: number): Promise<{ status: string; move_id: number }> {
  const resp = await authFetch(`${API_BASE}/moves/${moveId}/cancel`, { method: "POST" });
  return handleResponse(resp);
}
