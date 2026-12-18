import type {
  BulkCardUpdateResult,
  CardUpdatePayload,
  CreateUploadSessionInput,
  StatusResponse,
  UploadSessionDetail,
} from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

export interface UploadSessionSummary {
  id: string;
  name: string;
  language: string;
  mode: string;
  card_count: number;
  identified_count: number;
  listed_platforms: string[] | null;
  created_at: string;
  updated_at: string;
  fully_published_at: string | null;
  last_published_scheduled_time: string | null;
  preview_cards: Array<{ id: string; image_url: string; market_price: number }>;
}

export async function listUploadSessions(
  offset = 0,
  limit = 20
): Promise<{ sessions: UploadSessionSummary[]; has_more: boolean }> {
  const params = new URLSearchParams({ offset: String(offset), limit: String(limit) });
  const resp = await authFetch(`${API_BASE}/upload-sessions?${params}`);
  return handleResponse(resp);
}

export async function getUploadSession(id: string): Promise<UploadSessionDetail> {
  const resp = await authFetch(`${API_BASE}/upload-sessions/${id}`);
  return handleResponse(resp);
}

export async function createUploadSession(data: CreateUploadSessionInput): Promise<UploadSessionDetail> {
  const resp = await authFetch(`${API_BASE}/upload-sessions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return handleResponse(resp);
}

export async function updateUploadSession(
  id: string,
  data: Partial<CreateUploadSessionInput>
): Promise<UploadSessionDetail> {
  const resp = await authFetch(`${API_BASE}/upload-sessions/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return handleResponse(resp);
}

export async function deleteUploadSession(id: string): Promise<void> {
  const resp = await authFetch(`${API_BASE}/upload-sessions/${id}`, { method: "DELETE" });
  if (!resp.ok) throw new Error(`Delete failed: ${resp.status}`);
}

export async function addCards(sessionId: string, cards: CardUpdatePayload[]): Promise<{ added: number }> {
  const resp = await authFetch(`${API_BASE}/upload-sessions/${sessionId}/cards`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cards }),
  });
  return handleResponse(resp);
}

export async function updateCard(
  sessionId: string,
  cardId: string,
  updates: CardUpdatePayload
): Promise<StatusResponse> {
  const resp = await authFetch(`${API_BASE}/upload-sessions/${sessionId}/cards/${cardId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(updates),
  });
  return handleResponse(resp);
}

export async function bulkUpdateCards(
  sessionId: string,
  cardIds: string[],
  updates: CardUpdatePayload
): Promise<BulkCardUpdateResult> {
  const resp = await authFetch(`${API_BASE}/upload-sessions/${sessionId}/cards`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ card_ids: cardIds, updates }),
  });
  return handleResponse(resp);
}

export async function deleteCard(sessionId: string, cardId: string): Promise<void> {
  const resp = await authFetch(`${API_BASE}/upload-sessions/${sessionId}/cards/${cardId}`, { method: "DELETE" });
  if (!resp.ok) throw new Error(`Delete failed: ${resp.status}`);
}
