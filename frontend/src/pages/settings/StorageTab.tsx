import { useAppState } from "@/hooks/useAppState";

export default function StorageTab() {
  const { chaosSort, dispatch } = useAppState();

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold text-content-primary">Auto-numbered storage slots</h2>
        <p className="mt-1 text-sm text-content-muted">
          Auto-assign a storage location to each card during upload. Enter a label and starting number on the Upload
          page (e.g. <span className="font-mono text-content-secondary">Box A - 1</span>) and each card will increment
          from there.
        </p>
      </div>

      <div className="flex items-center justify-between rounded-lg border border-border bg-inset p-4">
        <div>
          <p className="text-sm font-medium text-content-primary">Number storage slots automatically</p>
          <p className="mt-0.5 text-xs text-content-muted">
            Auto-assign cards to incrementing storage slots during upload.
          </p>
        </div>
        <button
          role="switch"
          aria-checked={chaosSort.enabled}
          onClick={() =>
            dispatch({
              type: "SET_CHAOS_SORT_MODE",
              enabled: !chaosSort.enabled,
            })
          }
          className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-all duration-200 ${
            chaosSort.enabled ? "bg-accent" : "bg-content-muted/30"
          }`}
        >
          <span
            className={`inline-block h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${
              chaosSort.enabled ? "translate-x-[22px]" : "translate-x-[3px]"
            }`}
          />
        </button>
      </div>
    </div>
  );
}
