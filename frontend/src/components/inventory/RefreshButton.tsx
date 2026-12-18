import { Loader2, RefreshCw } from "lucide-react";

// Shared "force a fresh one right now" button. The cheap eBay tabs auto-refresh
// on entry and on window focus, so this is just a manual override — one place so
// the label/loading text/styling stays identical everywhere. (The expensive
// "Sync from eBay" actions are a separate, deliberately-named button.)
export function RefreshButton({
  onClick,
  loading = false,
  disabled,
  variant = "primary",
  size = "md",
  className = "",
}: {
  onClick: () => void;
  loading?: boolean;
  disabled?: boolean;
  variant?: "primary" | "secondary";
  size?: "sm" | "md" | "lg";
  className?: string;
}) {
  const base =
    "inline-flex items-center rounded-lg font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50 disabled:opacity-60";
  const sizing =
    size === "lg"
      ? "gap-2 px-5 py-2.5 text-sm"
      : size === "sm"
        ? "gap-1.5 px-3 py-1.5 text-xs"
        : "gap-2 px-4 py-2 text-sm";
  const look =
    variant === "secondary"
      ? "border border-border bg-elevated/40 text-content-secondary hover:bg-elevated"
      : "bg-accent text-white shadow-md shadow-accent/25 hover:bg-accent-hover";
  const iconSize = size === "sm" ? 13 : 15;

  return (
    <button onClick={onClick} disabled={disabled ?? loading} className={`${base} ${sizing} ${look} ${className}`}>
      {loading ? <Loader2 size={iconSize} className="animate-spin" /> : <RefreshCw size={iconSize} />}
      {loading ? "Refreshing..." : "Refresh"}
    </button>
  );
}
