/**
 * A single labelled number in a panel's summary row.
 *
 * Hoisted out of the auto-job panels, which each carried a near-identical private
 * copy — so a tone or spacing change had to be made in every one to keep them
 * looking like the same product.
 */

export type StatTileTone = "default" | "soft" | "hard" | "muted" | "pos" | "neg";

const TONE_CLASS: Record<StatTileTone, string> = {
  default: "text-content-primary",
  soft: "text-accent",
  hard: "text-amber-500",
  muted: "text-content-faint",
  pos: "text-green-600 dark:text-green-400",
  neg: "text-red-600 dark:text-red-400",
};

interface StatTileProps {
  label: string;
  value: number | string;
  tone?: StatTileTone;
  hint?: string;
  /** Hover text, for detail that doesn't fit the one-line hint. */
  title?: string;
}

export function StatTile({ label, value, tone = "default", hint, title }: StatTileProps) {
  return (
    <div className="rounded-lg border border-border bg-inset px-3 py-2.5" title={title}>
      <p className={`font-mono text-2xl font-semibold tabular-nums ${TONE_CLASS[tone]}`}>{value}</p>
      <p className="mt-0.5 text-[11px] font-medium text-content-muted">{label}</p>
      {hint && <p className="text-[10px] text-content-faint">{hint}</p>}
    </div>
  );
}

export default StatTile;
