import type {
  BrowseDirectoryResult,
  DirectoryValidation,
  ExcludedSetsResponse,
  WatcherConfig,
  WatcherStatusResponse,
} from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

export async function getWatcherStatus(): Promise<WatcherStatusResponse> {
  const resp = await authFetch(`${API_BASE}/watcher/status`);
  return handleResponse(resp);
}

export async function configureWatcher(
  slot: number,
  config: WatcherConfig
): Promise<{ status: string; running: boolean }> {
  const resp = await authFetch(`${API_BASE}/watcher/configure/${slot}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(config),
  });
  return handleResponse(resp);
}

export async function restartWatcher(slot: number): Promise<{ status: string; running: boolean }> {
  const resp = await authFetch(`${API_BASE}/watcher/restart/${slot}`, {
    method: "POST",
  });
  return handleResponse(resp);
}

export async function validateWatcherDirectory(directory: string): Promise<DirectoryValidation> {
  const resp = await authFetch(`${API_BASE}/watcher/validate-directory`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ directory }),
  });
  return handleResponse(resp);
}

export async function browseDirectory(path?: string): Promise<BrowseDirectoryResult> {
  const resp = await authFetch(`${API_BASE}/watcher/browse-directory`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path: path || null }),
  });
  return handleResponse(resp);
}

export async function getExcludedSets(): Promise<ExcludedSetsResponse> {
  const resp = await authFetch(`${API_BASE}/watcher/excluded-sets`);
  return handleResponse(resp);
}

export async function updateExcludedSets(
  excludedSetIds: string[]
): Promise<{ status: string; excluded_count: number }> {
  const resp = await authFetch(`${API_BASE}/watcher/excluded-sets`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ excluded_set_ids: excludedSetIds }),
  });
  return handleResponse(resp);
}

export async function retryWatcherErrors(subfolder?: string): Promise<{ cleared: number; scan_triggered: boolean }> {
  const params = subfolder ? `?subfolder=${encodeURIComponent(subfolder)}` : "";
  const resp = await authFetch(`${API_BASE}/watcher/retry-errors${params}`, {
    method: "POST",
  });
  return handleResponse(resp);
}

export async function clearWatcherProcessed(subfolder?: string): Promise<{ cleared: number }> {
  const params = subfolder ? `?subfolder=${encodeURIComponent(subfolder)}` : "";
  const resp = await authFetch(`${API_BASE}/watcher/processed${params}`, {
    method: "DELETE",
  });
  return handleResponse(resp);
}
