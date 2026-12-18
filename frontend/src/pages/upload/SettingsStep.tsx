import ExcludedSetsManager from "@/components/ExcludedSetsManager";
import NumberInput from "@/components/ui/NumberInput";
import Select, { type SelectOption, type SelectOptionOrGroup } from "@/components/ui/Select";
import type { Action } from "@/hooks/useAppState";
import type { CardSet } from "@/lib/api";
import { GAME_OPTIONS, languageOptionsForGame } from "@/lib/constants";
import type { ChaosSortSettings, EbayExportSettings, UploadMode } from "@/types";
import { BASE_FINISHES, CONDITIONS } from "@/types";
import { Gamepad2, Globe, Image as ImageLucide, Layers, Package } from "lucide-react";
import { useMemo } from "react";

interface SettingsStepProps {
  sessionTitle: string;
  onSessionTitleChange: (value: string) => void;
  sessionNamePlaceholder: string;
  uploadMode: UploadMode;
  dispatch: React.Dispatch<Action>;
  game: string;
  onGameChange: (game: string) => void;
  language: string;
  onLanguageChange: (lang: string) => void;
  verifySet: boolean;
  onVerifySetChange: (value: boolean) => void;
  allSets: CardSet[];
  selectedSetIds: string[];
  onSelectedSetIdsChange: (ids: string[]) => void;
  settings: EbayExportSettings;
  chaosSort: ChaosSortSettings;
  locationInput: string;
  onLocationInputChange: (value: string) => void;
  parsedLocation: { label: string; startNumber: number } | null;
}

export default function SettingsStep({
  sessionTitle,
  onSessionTitleChange,
  sessionNamePlaceholder,
  uploadMode,
  dispatch,
  game,
  onGameChange,
  language,
  onLanguageChange,
  verifySet,
  onVerifySetChange,
  allSets,
  selectedSetIds,
  onSelectedSetIdsChange,
  settings,
  chaosSort,
  locationInput,
  onLocationInputChange,
  parsedLocation,
}: SettingsStepProps) {
  const finishOptions = useMemo<SelectOption[]>(
    () => [{ label: "Auto-detect", value: "auto" }, ...BASE_FINISHES.map((f) => ({ label: f, value: f }))],
    []
  );

  const conditionOptions = useMemo<SelectOption[]>(
    () => CONDITIONS.map((c) => ({ label: c.label, value: c.label })),
    []
  );

  const langOptions = useMemo(() => languageOptionsForGame(game), [game]);

  const setFilterOptions = useMemo<SelectOptionOrGroup[]>(() => {
    const groups = new Map<string, SelectOption[]>();
    for (const s of allSets) {
      const series = s.set_series || "Other";
      let arr = groups.get(series);
      if (!arr) {
        arr = [];
        groups.set(series, arr);
      }
      arr.push({ label: s.set_name, value: s.set_id });
    }
    return Array.from(groups.entries()).map(([series, opts]) => ({
      label: series,
      options: opts,
    }));
  }, [allSets]);

  return (
    <div className="card-panel">
      {/* Row 1: Session Name + Scan Mode */}
      <div className="flex flex-col gap-5 sm:flex-row sm:flex-wrap sm:items-end">
        <div className="flex-1 sm:min-w-[20rem]">
          <label className="mb-1.5 block text-[11px] font-semibold uppercase tracking-wider text-content-tertiary">
            Session Name
          </label>
          <input
            type="text"
            value={sessionTitle}
            onChange={(e) => onSessionTitleChange(e.target.value)}
            placeholder={sessionNamePlaceholder}
            className="input-field h-11 w-full text-base font-semibold"
          />
        </div>
        <div className="shrink-0">
          <label className="mb-1.5 block text-[11px] font-semibold uppercase tracking-wider text-content-tertiary">
            Scan Mode
          </label>
          <div className="inline-flex rounded-lg border border-border bg-transparent p-0.5">
            <button
              onClick={() => dispatch({ type: "SET_UPLOAD_MODE", mode: "front-back" })}
              className={`flex items-center gap-2 rounded-md px-3.5 py-2 text-sm font-medium transition-all ${
                uploadMode === "front-back"
                  ? "bg-accent text-white shadow-sm"
                  : "text-content-tertiary hover:text-content-primary"
              }`}
            >
              <Layers size={14} />
              Front + Back
            </button>
            <button
              onClick={() => dispatch({ type: "SET_UPLOAD_MODE", mode: "front-only" })}
              className={`flex items-center gap-2 rounded-md px-3.5 py-2 text-sm font-medium transition-all ${
                uploadMode === "front-only"
                  ? "bg-accent text-white shadow-sm"
                  : "text-content-tertiary hover:text-content-primary"
              }`}
            >
              <ImageLucide size={14} />
              Front Only
            </button>
          </div>
        </div>
        <div className="shrink-0">
          <label className="mb-1.5 block text-[11px] font-semibold uppercase tracking-wider text-content-tertiary">
            Game
          </label>
          <div className="inline-flex rounded-lg border border-border bg-transparent p-0.5">
            {GAME_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                onClick={() => onGameChange(opt.value)}
                className={`flex items-center gap-2 rounded-md px-3.5 py-2 text-sm font-medium transition-all ${
                  game === opt.value
                    ? "bg-accent text-white shadow-sm"
                    : "text-content-tertiary hover:text-content-primary"
                }`}
              >
                <Gamepad2 size={14} />
                {opt.label}
              </button>
            ))}
          </div>
        </div>
        <div className="shrink-0">
          <label className="mb-1.5 block text-[11px] font-semibold uppercase tracking-wider text-content-tertiary">
            Language
          </label>
          {langOptions.length <= 3 ? (
            <div className="inline-flex rounded-lg border border-border bg-transparent p-0.5">
              {langOptions.map((opt) => (
                <button
                  key={opt.value}
                  onClick={() => onLanguageChange(opt.value)}
                  className={`flex items-center gap-2 rounded-md px-3.5 py-2 text-sm font-medium transition-all ${
                    language === opt.value
                      ? "bg-accent text-white shadow-sm"
                      : "text-content-tertiary hover:text-content-primary"
                  }`}
                >
                  <Globe size={14} />
                  {opt.label}
                </button>
              ))}
            </div>
          ) : (
            <div className="w-44">
              <Select
                options={langOptions.map((o) => ({ label: o.label, value: o.value }))}
                value={language}
                onChange={(val) => val && onLanguageChange(val)}
                isSearchable={false}
              />
            </div>
          )}
        </div>
        {/* Set verification is a Pokemon-only pass; MTG uses OCR-first info-line ID. */}
        {game === "pokemon" && (
          <div className="flex shrink-0 items-end">
            <label className="hover:bg-surface-secondary flex cursor-pointer select-none items-center gap-2 rounded-lg border border-border px-3.5 py-2.5 transition-colors">
              <input
                type="checkbox"
                checked={verifySet}
                onChange={(e) => onVerifySetChange(e.target.checked)}
                className="h-4 w-4 rounded border-border accent-accent"
              />
              <div>
                <span className="text-sm font-medium text-content-primary">Verify sets</span>
                <p className="text-[10px] leading-tight text-content-tertiary">Slower, catches reprints</p>
              </div>
            </label>
          </div>
        )}
      </div>

      {/* Divider */}
      <div className="mt-5 border-t border-border/40 pt-5" />

      {/* Row 2: Settings — responsive grid */}
      <div className={`grid gap-x-5 gap-y-4 ${chaosSort.enabled ? "sm:grid-cols-2 lg:grid-cols-5" : "sm:grid-cols-4"}`}>
        {allSets.length > 0 && (
          <div className={chaosSort.enabled ? "sm:col-span-2 lg:col-span-2" : "sm:col-span-2"}>
            <label className="mb-1 block text-xs font-medium text-content-muted">Filter by Set</label>
            <Select
              isMulti
              options={setFilterOptions}
              value={selectedSetIds}
              onChange={onSelectedSetIdsChange}
              placeholder="All sets..."
              isClearable
            />
          </div>
        )}
        <div>
          <label className="mb-1 block text-xs font-medium text-content-muted">Finish</label>
          <Select
            options={finishOptions}
            value={settings.default_finish}
            onChange={(val) =>
              dispatch({
                type: "UPDATE_SETTINGS",
                settings: { default_finish: val ?? "auto" },
              })
            }
            isSearchable={false}
          />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-content-muted">Condition</label>
          <Select
            options={conditionOptions}
            value={settings.default_condition}
            onChange={(val) => {
              if (!val) return;
              const opt = CONDITIONS.find((c) => c.label === val);
              if (opt) {
                dispatch({
                  type: "UPDATE_SETTINGS",
                  settings: {
                    default_condition: opt.label,
                    default_condition_id: opt.id,
                  },
                });
              }
            }}
            isSearchable={false}
          />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-content-muted">Floor Price</label>
          <NumberInput
            value={settings.floor_price}
            onChange={(val) =>
              dispatch({
                type: "UPDATE_SETTINGS",
                settings: { floor_price: val ?? 0 },
              })
            }
            step={0.01}
            min={0}
            prefix="$"
          />
        </div>
        {chaosSort.enabled && (
          <div className="sm:col-span-2 lg:col-span-2">
            <label className="mb-1 flex items-center gap-1.5 text-xs font-medium text-accent">
              <Package size={12} />
              Storage slot (auto-numbered)
            </label>
            <div className="flex items-center gap-2">
              <input
                type="text"
                value={locationInput}
                onChange={(e) => onLocationInputChange(e.target.value)}
                placeholder="Box A - 1"
                className="input-field h-9 flex-1 border-accent/30 focus:border-accent"
              />
              {parsedLocation && (
                <span className="shrink-0 text-xs text-content-muted">
                  {parsedLocation.label} #{parsedLocation.startNumber}
                </span>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Excluded sets */}
      {allSets.length > 0 && (
        <>
          <div className="mt-5 border-t border-border/40 pt-5" />
          <ExcludedSetsManager allSets={allSets} />
        </>
      )}
    </div>
  );
}
