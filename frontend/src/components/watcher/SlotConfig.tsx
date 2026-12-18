import Toggle from "@/components/ui/Toggle";
import DirectoryBrowser from "@/components/watcher/DirectoryBrowser";
import type { SlotState } from "@/components/watcher/watcherTypes";
import { validateWatcherDirectory } from "@/lib/api";
import { Check, Eye, FolderOpen, FolderSearch, Loader2, X } from "lucide-react";

export default function SlotConfig({
  slot,
  onUpdate,
}: {
  slot: SlotState;
  onUpdate: (patch: Partial<SlotState>) => void;
}) {
  const handleValidate = async () => {
    if (!slot.directory.trim()) return;
    onUpdate({ validating: true, validation: null });
    try {
      const v = await validateWatcherDirectory(slot.directory.trim());
      onUpdate({ validation: v, validating: false });
    } catch {
      onUpdate({
        validation: { valid: false, exists: false, readable: false, subfolder_count: 0, subfolders: [] },
        validating: false,
      });
    }
  };

  return (
    <>
      {/* Directory input */}
      <div className="space-y-2">
        <label className="block text-sm font-medium text-content-primary">Watch Directory</label>
        <div className="flex gap-2">
          <div className="relative flex-1">
            <FolderSearch size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-content-muted" />
            <input
              type="text"
              value={slot.directory}
              onChange={(e) => {
                onUpdate({ directory: e.target.value, validation: null });
              }}
              placeholder="/Users/you/Scans"
              className="w-full rounded-lg border border-border bg-inset py-2 pl-9 pr-3 text-sm text-content-primary placeholder:text-content-muted/50 focus:border-accent focus:outline-none focus:ring-1 focus:ring-accent"
            />
          </div>
          <button
            onClick={() => onUpdate({ showBrowser: true })}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-3 py-2 text-sm font-medium text-content-primary transition-colors hover:bg-inset"
          >
            <FolderOpen size={14} />
            Browse
          </button>
          <button
            onClick={handleValidate}
            disabled={slot.validating || !slot.directory.trim()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-3 py-2 text-sm font-medium text-content-primary transition-colors hover:bg-inset disabled:opacity-50"
          >
            {slot.validating ? <Loader2 size={14} className="animate-spin" /> : <Eye size={14} />}
            Validate
          </button>
        </div>

        {slot.showBrowser && (
          <DirectoryBrowser
            initialPath={slot.directory || undefined}
            onSelect={(path) => {
              onUpdate({ directory: path, validation: null, showBrowser: false });
              validateWatcherDirectory(path)
                .then((v) => onUpdate({ validation: v }))
                .catch(() => {});
            }}
            onClose={() => onUpdate({ showBrowser: false })}
          />
        )}

        {slot.validation && (
          <div
            className={`rounded-lg border p-3 text-sm ${
              slot.validation.valid
                ? "border-green-500/30 bg-green-500/5 text-green-400"
                : "border-red-500/30 bg-red-500/5 text-red-400"
            }`}
          >
            {slot.validation.valid ? (
              <div className="space-y-1">
                <div className="flex items-center gap-1.5">
                  <Check size={14} />
                  <span>
                    Directory valid · {slot.validation.subfolder_count} subfolder
                    {slot.validation.subfolder_count !== 1 ? "s" : ""} found
                  </span>
                </div>
                {slot.validation.subfolders.length > 0 && (
                  <div className="ml-5 text-xs text-content-muted">
                    {slot.validation.subfolders.slice(0, 10).join(", ")}
                    {slot.validation.subfolders.length > 10 && ` +${slot.validation.subfolders.length - 10} more`}
                  </div>
                )}
              </div>
            ) : (
              <div className="flex items-center gap-1.5">
                <X size={14} />
                <span>
                  {!slot.validation.exists
                    ? "Directory does not exist"
                    : !slot.validation.readable
                      ? "Directory is not readable"
                      : "Invalid directory"}
                </span>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Settings grid */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div className="rounded-lg border border-border bg-inset p-4">
          <label className="block text-sm font-medium text-content-primary">Scan Mode</label>
          <p className="mb-2 text-xs text-content-muted">How scanned images are paired.</p>
          <select
            value={slot.mode}
            onChange={(e) => onUpdate({ mode: e.target.value as "front-back" | "front-only" })}
            className="w-full rounded-md border border-border bg-surface px-3 py-1.5 text-sm text-content-primary focus:border-accent focus:outline-none"
          >
            <option value="front-back">Front + Back</option>
            <option value="front-only">Front Only</option>
          </select>
        </div>

        <div className="rounded-lg border border-border bg-inset p-4">
          <label className="block text-sm font-medium text-content-primary">Game</label>
          <p className="mb-2 text-xs text-content-muted">Which trading card game to identify.</p>
          <select
            value={slot.game}
            onChange={(e) => onUpdate({ game: e.target.value as "pokemon" | "mtg" })}
            className="w-full rounded-md border border-border bg-surface px-3 py-1.5 text-sm text-content-primary focus:border-accent focus:outline-none"
          >
            <option value="pokemon">Pokémon</option>
            <option value="mtg">Magic: The Gathering</option>
          </select>
        </div>

        <div className="rounded-lg border border-border bg-inset p-4">
          <label className="block text-sm font-medium text-content-primary">Language</label>
          <p className="mb-2 text-xs text-content-muted">Card language for identification.</p>
          <select
            value={slot.language}
            onChange={(e) => onUpdate({ language: e.target.value as "en" | "ja" | "ch" })}
            className="w-full rounded-md border border-border bg-surface px-3 py-1.5 text-sm text-content-primary focus:border-accent focus:outline-none"
          >
            <option value="en">English</option>
            <option value="ja">Japanese</option>
            <option value="ch">Chinese</option>
          </select>
        </div>

        <div className="rounded-lg border border-border bg-inset p-4">
          <label className="block text-sm font-medium text-content-primary">Debounce (seconds)</label>
          <p className="mb-2 text-xs text-content-muted">Wait time after last file before processing batch.</p>
          <input
            type="number"
            min={1}
            max={30}
            step={0.5}
            value={slot.debounce}
            onChange={(e) => onUpdate({ debounce: Math.max(1, Math.min(30, parseFloat(e.target.value) || 5)) })}
            className="w-full rounded-md border border-border bg-surface px-3 py-1.5 text-sm text-content-primary focus:border-accent focus:outline-none"
          />
        </div>

        <div className="flex items-center justify-between rounded-lg border border-border bg-inset p-4">
          <div>
            <p className="text-sm font-medium text-content-primary">Move Processed Files</p>
            <p className="mt-0.5 text-xs text-content-muted">
              Move originals to <code className="text-content-secondary">_processed/</code> subfolder.
            </p>
          </div>
          <Toggle checked={slot.moveProcessed} onChange={(v) => onUpdate({ moveProcessed: v })} />
        </div>
      </div>

      {/* Image Extensions */}
      <div className="space-y-2">
        <label className="block text-sm font-medium text-content-primary">Image Extensions</label>
        <p className="text-xs text-content-muted">Comma-separated list of file extensions to watch.</p>
        <input
          type="text"
          value={slot.extensions}
          onChange={(e) => onUpdate({ extensions: e.target.value })}
          className="w-full rounded-lg border border-border bg-inset px-3 py-2 text-sm text-content-primary placeholder:text-content-muted/50 focus:border-accent focus:outline-none focus:ring-1 focus:ring-accent"
        />
      </div>
    </>
  );
}
