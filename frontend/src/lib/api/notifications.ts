import type { NotificationsResponse, PushSubscriptionPayload } from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

export async function getNotifications(limit = 50): Promise<NotificationsResponse> {
  return handleResponse(await authFetch(`${API_BASE}/notifications?limit=${limit}`));
}

export async function markNotificationRead(id: number): Promise<{ status: string }> {
  return handleResponse(await authFetch(`${API_BASE}/notifications/${id}/read`, { method: "POST" }));
}

export async function markAllNotificationsRead(): Promise<{ status: string; updated: number }> {
  return handleResponse(await authFetch(`${API_BASE}/notifications/read-all`, { method: "POST" }));
}

export async function getVapidPublicKey(): Promise<string> {
  const result = await handleResponse<{ public_key: string }>(await authFetch(`${API_BASE}/push/vapid-public-key`));
  return result.public_key;
}

export async function subscribeToPush(subscription: PushSubscriptionPayload): Promise<{ status: string }> {
  return handleResponse(
    await authFetch(`${API_BASE}/push/subscribe`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(subscription),
    })
  );
}

export async function unsubscribeFromPush(endpoint: string): Promise<{ status: string; removed: boolean }> {
  return handleResponse(
    await authFetch(`${API_BASE}/push/unsubscribe`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ endpoint }),
    })
  );
}

export async function sendTestNotification(): Promise<{ status: string }> {
  return handleResponse(await authFetch(`${API_BASE}/push/test`, { method: "POST" }));
}
