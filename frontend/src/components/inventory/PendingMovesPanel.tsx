import { cancelMove, confirmMove, listPendingMoves } from "@/lib/api";
import type { ChannelMove } from "@/lib/api/channel-moves";
import { downloadCsv } from "@/lib/download";
import { AlertTriangle, Check, Download, Loader2, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

interface PendingMovesPanelProps {
  // Called after a move is confirmed/cancelled so the parent can reload inventory.
  onChanged?: () => void;
  refreshKey?: number;
}

export function PendingMovesPanel({ onChanged, refreshKey }: PendingMovesPanelProps) {
  const [moves, setMoves] = useState<ChannelMove[]>([]);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const { moves } = await listPendingMoves();
      setMoves(moves);
    } catch {
      // Non-fatal: just don't show the panel.
    }
  }, []);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  const handleConfirm = async (move: ChannelMove) => {
    setBusyId(move.id);
    setError(null);
    try {
      const res = await confirmMove(move.id);
      if (res.status === "error") {
        setError(
          res.error === "no_cards_matched"
            ? "No cards matched the card database — cannot publish."
            : res.error || "Confirm failed"
        );
      } else if (res.status === "partial") {
        setError(`${res.completed ?? 0} published; ${res.pending ?? 0} still pending. Retry to finish the move.`);
      }
      await load();
      onChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Confirm failed");
    } finally {
      setBusyId(null);
    }
  };

  const handleCancel = async (move: ChannelMove) => {
    setBusyId(move.id);
    setError(null);
    try {
      await cancelMove(move.id);
      await load();
      onChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Cancel failed");
    } finally {
      setBusyId(null);
    }
  };

  if (moves.length === 0) return null;

  return (
    <div className="mb-4 rounded-lg border border-blue-500/20 bg-blue-500/5 px-4 py-3">
      <div className="mb-2 flex items-center gap-2 text-sm font-medium text-blue-400">
        <AlertTriangle size={14} />
        {moves.length} pending move{moves.length !== 1 ? "s" : ""} to eBay — upload the removal CSV to TCGplayer, then
        confirm.
      </div>
      <div className="space-y-2">
        {moves.map((move) => {
          const count = move.card_summary?.length ?? move.storage_locations?.length ?? 0;
          const busy = busyId === move.id;
          return (
            <div
              key={move.id}
              className="flex flex-wrap items-center gap-2 rounded-md border border-border/40 bg-surface px-3 py-2"
            >
              <span className="text-sm text-content-primary">
                {count} card{count !== 1 ? "s" : ""}
                {move.card_summary && move.card_summary.length > 0 && (
                  <span className="ml-1 text-content-faint">
                    (
                    {move.card_summary
                      .slice(0, 3)
                      .map((c) => c.card_name)
                      .join(", ")}
                    {move.card_summary.length > 3 ? "…" : ""})
                  </span>
                )}
              </span>
              <div className="ml-auto flex flex-wrap items-center gap-2">
                {move.removal_csv && (
                  <button
                    onClick={() => downloadCsv(move.removal_csv, `tcgplayer_removal_${move.id}.csv`)}
                    className="inline-flex items-center gap-1 rounded bg-elevated px-2.5 py-1 text-[11px] font-medium text-content-secondary hover:bg-elevated/70"
                  >
                    <Download size={12} />
                    Removal CSV
                  </button>
                )}
                <button
                  onClick={() => handleConfirm(move)}
                  disabled={busy}
                  className="inline-flex items-center gap-1 rounded bg-green-500/15 px-2.5 py-1 text-[11px] font-medium text-green-500 hover:bg-green-500/25 disabled:opacity-50"
                >
                  {busy ? <Loader2 size={12} className="animate-spin" /> : <Check size={12} />}
                  Confirm &amp; publish
                </button>
                <button
                  onClick={() => handleCancel(move)}
                  disabled={busy}
                  className="inline-flex items-center gap-1 rounded bg-red-500/10 px-2.5 py-1 text-[11px] font-medium text-red-400 hover:bg-red-500/20 disabled:opacity-50"
                >
                  <X size={12} />
                  Cancel
                </button>
              </div>
            </div>
          );
        })}
      </div>
      {error && <p className="mt-2 text-xs text-red-400">{error}</p>}
    </div>
  );
}
