import type { Card, IdentificationResponse } from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

export async function identifyCard(
  file: File,
  useOcr = true,
  setIds?: string[],
  language?: string,
  verifySet = true,
  game?: string,
  backFile?: File
): Promise<IdentificationResponse> {
  const formData = new FormData();
  formData.append("file", file);
  if (backFile) formData.append("back_file", backFile);

  const params = new URLSearchParams({ use_ocr: String(useOcr) });
  if (setIds?.length) {
    for (const id of setIds) params.append("set_ids", id);
  }
  if (language) {
    params.set("language", language);
  }
  if (!verifySet) {
    params.set("verify_set", "false");
  }
  if (game && game !== "pokemon") {
    params.set("game", game);
  }

  const resp = await authFetch(`${API_BASE}/identify/?${params}`, { method: "POST", body: formData });
  return handleResponse(resp);
}

// --- Card Sets & Search ---

export interface CardSet {
  set_id: string;
  set_name: string;
  set_series: string | null;
  set_symbol_url?: string | null;
}

export async function fetchSets(language?: string, game?: string): Promise<CardSet[]> {
  const params = new URLSearchParams();
  if (language) params.set("language", language);
  if (game) params.set("game", game);
  const qs = params.toString();
  const resp = await authFetch(`${API_BASE}/cards/sets${qs ? `?${qs}` : ""}`);
  return handleResponse(resp);
}

export async function searchCards(
  query: string,
  limit = 20,
  language?: string,
  game?: string,
  signal?: AbortSignal
): Promise<Card[]> {
  const params = new URLSearchParams({ q: query, limit: String(limit) });
  if (language) params.set("language", language);
  // Always send the game so a Pokemon session's search never surfaces MTG
  // rows (the backend applies no game filter when the param is absent).
  params.set("game", game || "pokemon");
  const resp = await authFetch(`${API_BASE}/cards/search?${params}`, { signal });
  return handleResponse(resp);
}
