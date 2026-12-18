import type { SyncUserResponse } from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

export async function syncUser(data: { display_name?: string; avatar_url?: string }): Promise<SyncUserResponse> {
  const resp = await authFetch(`${API_BASE}/auth/sync`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return handleResponse(resp);
}
