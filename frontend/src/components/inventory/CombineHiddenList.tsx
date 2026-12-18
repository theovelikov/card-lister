import type { HiddenCombineItem } from "@/types";
import { ExternalLink, Eye } from "lucide-react";

interface Props {
  items: HiddenCombineItem[];
  onUnhide: (itemIds: string[]) => void;
}

export function CombineHiddenList({ items, onUnhide }: Props) {
  return (
    <div className="mt-3 rounded-xl border border-border bg-surface">
      <div className="flex items-center justify-between border-b border-border px-4 py-3">
        <p className="text-sm font-medium text-content-secondary">
          {items.length} hidden listing{items.length !== 1 ? "s" : ""}
        </p>
        {items.length > 0 && (
          <button onClick={() => onUnhide(items.map((i) => i.item_id))} className="btn-secondary px-3 py-1.5 text-xs">
            <Eye size={13} />
            Unhide All
          </button>
        )}
      </div>
      {items.length === 0 ? (
        <div className="py-12 text-center">
          <p className="text-sm text-content-muted">No hidden listings</p>
        </div>
      ) : (
        <div className="max-h-[calc(100dvh-440px)] divide-y divide-border/30 overflow-auto">
          {items.map((hi) => (
            <div key={hi.item_id} className="flex items-center gap-3 px-4 py-3 transition-colors hover:bg-elevated/40">
              <div className="min-w-0 flex-1">
                <p className="truncate text-xs text-content-secondary">{hi.title || hi.item_id}</p>
                <p className="text-[10px] text-content-faint">Hidden {new Date(hi.hidden_at).toLocaleDateString()}</p>
              </div>
              <a
                href={`https://www.ebay.com/itm/${hi.item_id}`}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex rounded p-1 text-content-faint transition-colors hover:bg-accent/10 hover:text-accent"
              >
                <ExternalLink size={12} />
              </a>
              <button
                onClick={() => onUnhide([hi.item_id])}
                className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium text-content-muted transition-colors hover:bg-emerald-500/10 hover:text-emerald-500"
              >
                <Eye size={12} />
                Unhide
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
