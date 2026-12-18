import { useAppState } from "@/hooks/useAppState";
import { getSession, saveSession, updateListedPlatforms } from "@/lib/sessionStorage";
import type { ExportPlatform, SessionSummary } from "@/types";
import { useState } from "react";

interface UseHistoryEditingOptions {
  sessions: SessionSummary[];
  setSessions: React.Dispatch<React.SetStateAction<SessionSummary[]>>;
}

export function useHistoryEditing({ setSessions }: UseHistoryEditingOptions) {
  const { dispatch } = useAppState();
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingName, setEditingName] = useState("");
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const startRename = (summary: SessionSummary, e: React.MouseEvent) => {
    e.stopPropagation();
    setEditingId(summary.id);
    setEditingName(summary.name);
  };

  const commitRename = async () => {
    if (!editingId || !editingName.trim()) {
      setEditingId(null);
      return;
    }
    const trimmed = editingName.trim();
    const full = await getSession(editingId);
    if (full) {
      await saveSession({ ...full, name: trimmed });
      setSessions((prev) => prev.map((s) => (s.id === editingId ? { ...s, name: trimmed } : s)));
      dispatch({ type: "RENAME_SESSION", sessionId: editingId, name: trimmed });
    }
    setEditingId(null);
    setEditingName("");
  };

  const cancelRename = () => setEditingId(null);

  const requestDelete = (id: string) => setDeletingId(id);

  const cancelDelete = () => setDeletingId(null);

  const togglePlatform = async (summary: SessionSummary, platform: ExportPlatform) => {
    const current = new Set(summary.listedPlatforms ?? []);
    if (current.has(platform)) {
      current.delete(platform);
    } else {
      current.add(platform);
    }
    const newPlatforms = [...current];
    await updateListedPlatforms(summary.id, newPlatforms, "set");
    setSessions((prev) => prev.map((s) => (s.id === summary.id ? { ...s, listedPlatforms: newPlatforms } : s)));
  };

  return {
    editingId,
    editingName,
    deletingId,
    setEditingName,
    startRename,
    commitRename,
    cancelRename,
    requestDelete,
    cancelDelete,
    togglePlatform,
  };
}
