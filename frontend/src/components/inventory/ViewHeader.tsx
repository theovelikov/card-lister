import { relativeTime } from "@/lib/format";
import type { ReactNode } from "react";

interface ViewHeaderProps {
  title: string;
  description: string;
  /** Unix seconds; when set, renders "· {lastSyncedLabel} {relativeTime}". */
  lastSyncedAt?: number | null;
  lastSyncedLabel?: string;
  /** Right-aligned action buttons. */
  actions: ReactNode;
  /** Optional status strip rendered beneath the description. */
  children?: ReactNode;
}

/**
 * Shared header for inventory sub-views: a primary-color title, a muted
 * description with an optional "last synced/scanned" stamp, an actions slot on
 * the right, and an optional status strip below. Keeps the Refresher and Health
 * headers visually identical.
 */
export function ViewHeader({
  title,
  description,
  lastSyncedAt,
  lastSyncedLabel = "Last synced",
  actions,
  children,
}: ViewHeaderProps) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
      <div className="min-w-0">
        <h2 className="text-base font-semibold text-content-primary">{title}</h2>
        <p className="mt-0.5 text-sm text-content-muted">
          {description}
          {lastSyncedAt != null && lastSyncedAt > 0 && (
            <span className="text-content-faint">
              {" "}
              &middot; {lastSyncedLabel} {relativeTime(lastSyncedAt)}
            </span>
          )}
        </p>
        {children && <div className="mt-2">{children}</div>}
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>
    </div>
  );
}
