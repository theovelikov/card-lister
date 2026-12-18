import type { ReactNode } from "react";

interface ChartCardProps {
  title: string;
  subtitle?: string;
  right?: ReactNode;
  /** Body height in px (defaults to 240). */
  height?: number;
  className?: string;
  children: ReactNode;
}

/** Titled panel wrapper that matches the inventory card idiom. */
export function ChartCard({ title, subtitle, right, height = 240, className = "", children }: ChartCardProps) {
  return (
    <div className={`rounded-xl border border-border bg-surface p-4 ${className}`}>
      <div className="mb-3 flex items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-content-primary">{title}</h3>
          {subtitle && <p className="mt-0.5 text-xs text-content-faint">{subtitle}</p>}
        </div>
        {right}
      </div>
      <div style={{ height }}>{children}</div>
    </div>
  );
}
