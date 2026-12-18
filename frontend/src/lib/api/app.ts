import type { AppInfo, CardDbStatus, EbayKeys, EbayKeysInput, RestoreResult } from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

export const BACKUP_URL = `${API_BASE}/app/backup`;

export async function getAppInfo(): Promise<AppInfo> {
  return handleResponse(await authFetch(`${API_BASE}/app/info`));
}

export async function getCardDbStatus(): Promise<CardDbStatus> {
  return handleResponse(await authFetch(`${API_BASE}/app/card-db/status`));
}

export async function installCardDb(): Promise<CardDbStatus> {
  return handleResponse(await authFetch(`${API_BASE}/app/card-db/install`, { method: "POST" }));
}

export async function setDevMode(enabled: boolean): Promise<{ enabled: boolean }> {
  return handleResponse(
    await authFetch(`${API_BASE}/app/dev-mode`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    })
  );
}

export async function getEbayKeys(): Promise<EbayKeys> {
  return handleResponse(await authFetch(`${API_BASE}/app/ebay-keys`));
}

export async function saveEbayKeys(keys: EbayKeysInput): Promise<EbayKeys> {
  return handleResponse(
    await authFetch(`${API_BASE}/app/ebay-keys`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(keys),
    })
  );
}

export async function restoreBackup(file: File): Promise<RestoreResult> {
  const body = new FormData();
  body.append("file", file);
  return handleResponse(await authFetch(`${API_BASE}/app/restore`, { method: "POST", body }));
}
