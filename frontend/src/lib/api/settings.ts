import type { EbayExportSettings } from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

export async function getPersistedSettings(): Promise<{ settings: EbayExportSettings | null }> {
  const resp = await authFetch(`${API_BASE}/settings/ebay-export`);
  return handleResponse(resp);
}

export async function savePersistedSettings(settings: EbayExportSettings): Promise<{ status: string }> {
  const resp = await authFetch(`${API_BASE}/settings/ebay-export`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ settings }),
  });
  return handleResponse(resp);
}

export interface EstimatorSettings {
  condition_enabled: boolean;
  finish_enabled: boolean;
}

export async function getEstimatorSettings(): Promise<EstimatorSettings> {
  const resp = await authFetch(`${API_BASE}/settings/estimators`);
  return handleResponse(resp);
}

export async function saveEstimatorSettings(settings: EstimatorSettings): Promise<{ status: string }> {
  const resp = await authFetch(`${API_BASE}/settings/estimators`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(settings),
  });
  return handleResponse(resp);
}

// --- learned-model retraining (retrain-from-my-grades) ---

export interface EstimatorModelMeta {
  exists: boolean;
  mtime?: string;
  trained_at?: string;
  n_train?: number;
  n_worn?: number;
  threshold?: number;
  cv_auc?: number; // condition model
  cv_acc?: number; // finish model
}

export interface EstimatorJob {
  status: "idle" | "running" | "done" | "error";
  started_at: number | null;
  finished_at: number | null;
  result: Record<string, unknown> | null;
  error: string | null;
  progress: number; // 0..1, only meaningful while running
  stage: string | null;
}

export interface EstimatorJobs {
  condition: EstimatorJob;
  finish: EstimatorJob;
}

export interface EstimatorLabeledSession {
  id: string;
  n_cards: number;
  n_condition: number;
  n_worn: number;
  n_finish: number;
}

export interface EstimatorModelsResponse {
  models: { condition: EstimatorModelMeta; finish: EstimatorModelMeta };
  jobs: EstimatorJobs;
  sessions: EstimatorLabeledSession[];
}

export async function getRetrainStatus(): Promise<{ jobs: EstimatorJobs }> {
  const resp = await authFetch(`${API_BASE}/settings/estimators/retrain/status`);
  return handleResponse(resp);
}

export async function getEstimatorModels(): Promise<EstimatorModelsResponse> {
  const resp = await authFetch(`${API_BASE}/settings/estimators/models`);
  return handleResponse(resp);
}

export async function retrainEstimator(model: "condition" | "finish"): Promise<{ status: string }> {
  const resp = await authFetch(`${API_BASE}/settings/estimators/retrain`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model }),
  });
  return handleResponse(resp);
}
