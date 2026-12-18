import { browseDirectory } from "@/lib/api";
import { ArrowUp, ChevronRight, FolderOpen, Loader2, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

export default function DirectoryBrowser({
  initialPath,
  onSelect,
  onClose,
}: {
  initialPath?: string;
  onSelect: (path: string) => void;
  onClose: () => void;
}) {
  const [current, setCurrent] = useState("");
  const [parent, setParent] = useState<string | null>(null);
  const [dirs, setDirs] = useState<{ name: string; path: string }[]>([]);
  const [loading, setLoading] = useState(true);
  const [browseError, setBrowseError] = useState<string | null>(null);

  const loadDir = useCallback(async (path?: string) => {
    setLoading(true);
    setBrowseError(null);
    try {
      const result = await browseDirectory(path);
      setCurrent(result.current);
      setParent(result.parent);
      setDirs(result.directories);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "Failed to browse";
      setBrowseError(msg);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadDir(initialPath || undefined);
  }, [initialPath, loadDir]);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
      <div className="flex max-h-[70vh] w-full max-w-lg flex-col rounded-xl border border-border bg-surface shadow-2xl">
        <div className="flex items-center justify-between border-b border-border px-4 py-3">
          <h3 className="text-sm font-semibold text-content-primary">Choose Folder</h3>
          <button
            onClick={onClose}
            className="rounded-md p-1 text-content-muted transition-colors hover:text-content-primary"
          >
            <X size={16} />
          </button>
        </div>
        <div className="border-b border-border bg-inset px-4 py-2">
          <p className="truncate font-mono text-xs text-content-secondary">{current}</p>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">
          {loading ? (
            <div className="flex items-center justify-center py-8">
              <Loader2 size={20} className="animate-spin text-content-muted" />
            </div>
          ) : browseError ? (
            <div className="px-4 py-6 text-center text-sm text-red-400">{browseError}</div>
          ) : (
            <div className="py-1">
              {parent && (
                <button
                  onClick={() => loadDir(parent)}
                  className="flex w-full items-center gap-2.5 px-4 py-2 text-sm text-content-secondary transition-colors hover:bg-inset"
                >
                  <ArrowUp size={14} className="shrink-0 text-content-muted" />
                  <span>..</span>
                </button>
              )}
              {dirs.length === 0 && <p className="px-4 py-6 text-center text-xs text-content-muted">No subfolders</p>}
              {dirs.map((d) => (
                <button
                  key={d.path}
                  onClick={() => loadDir(d.path)}
                  className="flex w-full items-center gap-2.5 px-4 py-2 text-sm text-content-primary transition-colors hover:bg-inset"
                >
                  <FolderOpen size={14} className="shrink-0 text-accent/70" />
                  <span className="truncate">{d.name}</span>
                  <ChevronRight size={12} className="ml-auto shrink-0 text-content-muted" />
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="flex items-center justify-end gap-2 border-t border-border px-4 py-3">
          <button
            onClick={onClose}
            className="rounded-lg px-3 py-1.5 text-sm text-content-muted transition-colors hover:text-content-primary"
          >
            Cancel
          </button>
          <button
            onClick={() => onSelect(current)}
            disabled={!current}
            className="rounded-lg bg-accent px-4 py-1.5 text-sm font-medium text-white transition-colors hover:bg-accent/90 disabled:opacity-50"
          >
            Select This Folder
          </button>
        </div>
      </div>
    </div>
  );
}
