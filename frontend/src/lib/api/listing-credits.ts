import type {
  CreditForecastCycle,
  CreditGuardRun,
  CreditRelistProgress,
  CreditRelistRun,
  CreditSettingsData,
  CreditStatus,
  PendingRelistRow,
} from "@/types";
import { API_BASE, authFetch, handleResponse } from "./client";

export async function getCreditStatus(cycle?: string): Promise<CreditStatus> {
  const qs = cycle ? `?cycle=${encodeURIComponent(cycle)}` : "";
  return handleResponse(await authFetch(`${API_BASE}/inventory/credits/status${qs}`));
}

export async function getCreditForecast(months = 3): Promise<{ cycles: CreditForecastCycle[] }> {
  return handleResponse(await authFetch(`${API_BASE}/inventory/credits/forecast?months=${months}`));
}

export async function getCreditSettings(): Promise<{ settings: CreditSettingsData }> {
  return handleResponse(await authFetch(`${API_BASE}/inventory/credits/settings`));
}

export async function saveCreditSettings(
  patch: Partial<CreditSettingsData>
): Promise<{ status: string; settings: CreditSettingsData }> {
  return handleResponse(
    await authFetch(`${API_BASE}/inventory/credits/settings`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    })
  );
}

/** Anchor the ledger to Seller Hub's own count; it supersedes the derived total. */
export async function reconcileCredits(
  reportedUsed: number,
  note?: string
): Promise<{ status: string; status_after: CreditStatus }> {
  return handleResponse(
    await authFetch(`${API_BASE}/inventory/credits/reconcile`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reported_used: reportedUsed, note }),
    })
  );
}

/** Rebuild the renewal schedule and record any renewals that have since fired. */
export async function syncCredits(): Promise<{ listings_tracked: number; renewals_recorded: number }> {
  return handleResponse(await authFetch(`${API_BASE}/inventory/credits/sync`, { method: "POST" }));
}

export async function runCreditGuard(dryRun = true): Promise<CreditGuardRun> {
  return handleResponse(
    await authFetch(`${API_BASE}/inventory/credits/guard/run-now?dry_run=${dryRun}`, { method: "POST" })
  );
}

/**
 * Plan or perform a round of queue restoration. `ignoreBudget` front-loads past
 * the projection; a live front-load is answered with `{ status: "started" }` and
 * followed via `getRelistProgress` rather than the request itself.
 */
export async function runCreditRelist(
  dryRun = true,
  options: { ignoreBudget?: boolean; limit?: number } = {}
): Promise<CreditRelistRun | { status: "started"; detached: true }> {
  const params = new URLSearchParams({ dry_run: String(dryRun) });
  if (options.ignoreBudget) params.set("ignore_budget", "true");
  if (options.limit != null) params.set("limit", String(options.limit));
  return handleResponse(await authFetch(`${API_BASE}/inventory/credits/relist/run-now?${params}`, { method: "POST" }));
}

export async function getRelistProgress(): Promise<CreditRelistProgress> {
  return handleResponse(await authFetch(`${API_BASE}/inventory/credits/relist/progress`));
}

export async function getPendingRelists(
  status = "pending",
  limit = 500
): Promise<{ rows: PendingRelistRow[]; counts: Record<string, number> }> {
  return handleResponse(
    await authFetch(`${API_BASE}/inventory/credits/pending-relist?status=${status}&limit=${limit}`)
  );
}

export async function queueOrphanRelists(itemIds: string[]): Promise<{
  status: "queued";
  requested: number;
  queued: number;
  already_queued: number;
  skipped: number;
  counts: Record<string, number>;
}> {
  return handleResponse(
    await authFetch(`${API_BASE}/inventory/credits/pending-relist/import-orphans`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ item_ids: itemIds }),
    })
  );
}
