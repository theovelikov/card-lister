import { getTcgplayerExportItems, getTcgplayerExports } from "@/lib/api";
import type { TcgplayerExport, TcgplayerExportItem } from "@/types";
import { Calendar, ChevronDown, ChevronRight, FileText, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";

export default function TcgplayerExportHistoryView() {
  const [exports, setExports] = useState<TcgplayerExport[]>([]);
  const [loading, setLoading] = useState(true);
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [expandedItems, setExpandedItems] = useState<TcgplayerExportItem[]>([]);
  const [loadingItems, setLoadingItems] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        const data = await getTcgplayerExports();
        setExports(data.exports);
      } catch (e) {
        console.error("Failed to load exports:", e);
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const toggleExpand = async (exportId: number) => {
    if (expandedId === exportId) {
      setExpandedId(null);
      setExpandedItems([]);
      return;
    }
    setExpandedId(exportId);
    setLoadingItems(true);
    try {
      const data = await getTcgplayerExportItems(exportId);
      setExpandedItems(data.items);
    } catch (e) {
      console.error("Failed to load export items:", e);
      setExpandedItems([]);
    } finally {
      setLoadingItems(false);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-20">
        <Loader2 className="animate-spin text-content-muted" size={24} />
      </div>
    );
  }

  if (exports.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-20 text-content-muted">
        <FileText size={48} className="mb-4 opacity-40" />
        <p className="text-lg font-medium">No exports yet</p>
        <p className="mt-1 text-sm">
          TCGPlayer exports will appear here when you export with "Record to inventory" enabled.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      {exports.map((exp) => {
        const expanded = expandedId === exp.id;
        const date = new Date(exp.exported_at);
        return (
          <div key={exp.id} className="rounded-lg border border-overlay/[0.06] bg-surface">
            <button
              onClick={() => toggleExpand(exp.id)}
              className="flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-overlay/[0.02]"
            >
              {expanded ? (
                <ChevronDown size={14} className="text-content-muted" />
              ) : (
                <ChevronRight size={14} className="text-content-muted" />
              )}
              <Calendar size={14} className="text-content-muted" />
              <span className="text-sm font-medium text-content-primary">
                {date.toLocaleDateString()} {date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
              </span>
              <span className="rounded bg-purple-500/10 px-2 py-0.5 text-xs font-medium text-purple-400">
                {exp.card_count} cards
              </span>
              <span className="text-xs text-content-muted">
                {exp.language === "ja" ? "Japanese" : exp.language === "ch" ? "Chinese" : "English"}
              </span>
              <span className="ml-auto max-w-[200px] truncate font-mono text-xs text-content-muted">
                Session: {exp.session_id.slice(0, 8)}...
              </span>
            </button>

            {expanded && (
              <div className="overflow-x-auto border-t border-overlay/[0.06] px-4 py-3">
                {loadingItems ? (
                  <div className="flex items-center justify-center py-4">
                    <Loader2 className="animate-spin text-content-muted" size={16} />
                  </div>
                ) : expandedItems.length === 0 ? (
                  <p className="text-sm text-content-muted">No items found.</p>
                ) : (
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="text-left text-content-muted">
                        <th className="pb-2 pr-3">Card</th>
                        <th className="pb-2 pr-3">Set</th>
                        <th className="pb-2 pr-3">Condition</th>
                        <th className="pb-2 pr-3">SKU</th>
                        <th className="pb-2 pr-3">Location</th>
                        <th className="pb-2 pr-3 text-right">Qty</th>
                        <th className="pb-2 text-right">Price</th>
                      </tr>
                    </thead>
                    <tbody>
                      {expandedItems.map((item) => (
                        <tr key={item.id} className="border-t border-overlay/[0.04]">
                          <td className="py-1.5 pr-3 text-content-primary">
                            {item.card_name}
                            {item.card_number && <span className="ml-1 text-content-muted">#{item.card_number}</span>}
                          </td>
                          <td className="py-1.5 pr-3 text-content-secondary">{item.set_name}</td>
                          <td className="py-1.5 pr-3 text-content-secondary">
                            {item.condition}
                            {item.finish && item.finish !== "Normal" && (
                              <span className="ml-1 text-content-muted">{item.finish}</span>
                            )}
                          </td>
                          <td className="py-1.5 pr-3 font-mono text-content-muted">{item.tcgplayer_sku_id || "—"}</td>
                          <td className="py-1.5 pr-3 font-mono text-content-secondary">{item.storage_location}</td>
                          <td className="py-1.5 pr-3 text-right text-content-primary">{item.quantity}</td>
                          <td className="py-1.5 text-right text-content-primary">
                            {item.price != null ? `$${item.price.toFixed(2)}` : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
