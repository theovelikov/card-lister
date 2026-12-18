/** Small display helpers shared by the grader components. */
import { ApiError } from "@/lib/api/client";
import type { WearLocationKey } from "@/types/grader";

/** 0.734 -> "73%" */
export const pct = (p: number) => `${Math.round(p * 100)}%`;

export const usd = (n: number) => `$${n.toFixed(2)}`;

export const LOCATION_LABELS: Record<WearLocationKey, string> = {
  tl: "Top-left",
  tr: "Top-right",
  br: "Bottom-right",
  bl: "Bottom-left",
  top: "Top",
  right: "Right",
  bottom: "Bottom",
  left: "Left",
};

/** Readable label for a server-sent location string, falling back to the raw value. */
export function locationLabel(location: string): string {
  const labels: Partial<Record<string, string>> = LOCATION_LABELS;
  return labels[location] ?? location;
}

/** FastAPI errors carry `{detail: "..."}`; surface that instead of the raw status line. */
export function apiErrorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    try {
      const body: unknown = JSON.parse(err.responseBody);
      if (body && typeof body === "object" && "detail" in body && typeof body.detail === "string") {
        return body.detail;
      }
    } catch {}
    return err.responseBody || `Request failed (${err.status})`;
  }
  return err instanceof Error ? err.message : "Something went wrong";
}
