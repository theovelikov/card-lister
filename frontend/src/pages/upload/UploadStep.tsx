import DropZone from "@/components/DropZone";
import { CardDbRequired } from "@/components/setup/CardDbRequired";
import type { CardSet } from "@/lib/api";
import { gameLabel, languageLabel } from "@/lib/constants";
import type { ChaosSortSettings, EbayExportSettings, UploadMode } from "@/types";
import { Loader2, Settings2 } from "lucide-react";

interface UploadStepProps {
  sessionTitle: string;
  sessionNamePlaceholder: string;
  game: string;
  language: string;
  uploadMode: UploadMode;
  settings: EbayExportSettings;
  selectedSetIds: string[];
  allSets: CardSet[];
  chaosSort: ChaosSortSettings;
  locationInput: string;
  isProcessing: boolean;
  uploadProgress: { sent: number; total: number } | null;
  uploadError: string | null;
  cardDbMissing: boolean;
  onFiles: (files: File[]) => void;
}

export default function UploadStep({
  sessionTitle,
  sessionNamePlaceholder,
  game,
  language,
  uploadMode,
  settings,
  selectedSetIds,
  allSets,
  chaosSort,
  locationInput,
  isProcessing,
  uploadProgress,
  uploadError,
  cardDbMissing,
  onFiles,
}: UploadStepProps) {
  return (
    <div>
      {/* Settings summary */}
      <div className="card-panel mb-6">
        <div className="mb-3 flex items-center gap-2 text-[11px] font-semibold uppercase tracking-wider text-content-tertiary">
          <Settings2 size={12} />
          Session Settings
        </div>
        <div className="grid grid-cols-2 gap-x-5 gap-y-2 md:flex md:flex-wrap md:items-center">
          <div>
            <span className="text-[10px] font-medium uppercase tracking-wider text-content-faint">Name</span>
            <p className="text-sm font-medium text-content-primary">{sessionTitle.trim() || sessionNamePlaceholder}</p>
          </div>
          <div className="h-6 w-px bg-border/50" />
          <div>
            <span className="text-[10px] font-medium uppercase tracking-wider text-content-faint">Game</span>
            <p className="text-sm text-content-secondary">{gameLabel(game)}</p>
          </div>
          <div className="h-6 w-px bg-border/50" />
          <div>
            <span className="text-[10px] font-medium uppercase tracking-wider text-content-faint">Language</span>
            <p className="text-sm text-content-secondary">{languageLabel(language)}</p>
          </div>
          <div className="h-6 w-px bg-border/50" />
          <div>
            <span className="text-[10px] font-medium uppercase tracking-wider text-content-faint">Mode</span>
            <p className="text-sm text-content-secondary">
              {uploadMode === "front-back" ? "Front + Back" : "Front Only"}
            </p>
          </div>
          <div className="h-6 w-px bg-border/50" />
          <div>
            <span className="text-[10px] font-medium uppercase tracking-wider text-content-faint">Finish</span>
            <p className="text-sm text-content-secondary">
              {settings.default_finish === "auto" ? "Auto-detect" : settings.default_finish}
            </p>
          </div>
          <div className="h-6 w-px bg-border/50" />
          <div>
            <span className="text-[10px] font-medium uppercase tracking-wider text-content-faint">Condition</span>
            <p className="text-sm text-content-secondary">{settings.default_condition}</p>
          </div>
          <div className="h-6 w-px bg-border/50" />
          <div>
            <span className="text-[10px] font-medium uppercase tracking-wider text-content-faint">Floor Price</span>
            <p className="text-sm text-content-secondary">${settings.floor_price.toFixed(2)}</p>
          </div>
          {selectedSetIds.length > 0 && (
            <>
              <div className="h-6 w-px bg-border/50" />
              <div>
                <span className="text-[10px] font-medium uppercase tracking-wider text-content-faint">Sets</span>
                <p className="text-sm text-content-secondary">
                  {selectedSetIds.length <= 3
                    ? selectedSetIds.map((id) => allSets.find((s) => s.set_id === id)?.set_name ?? id).join(", ")
                    : `${selectedSetIds.length} sets selected`}
                </p>
              </div>
            </>
          )}
          {chaosSort.enabled && locationInput.trim() && (
            <>
              <div className="h-6 w-px bg-border/50" />
              <div>
                <span className="text-[10px] font-medium uppercase tracking-wider text-accent/70">Storage slot</span>
                <p className="text-sm text-accent">{locationInput}</p>
              </div>
            </>
          )}
        </div>
      </div>

      <DropZone onFiles={onFiles} disabled={isProcessing || uploadProgress !== null} mode={uploadMode} />
      {uploadProgress && (
        <div className="mt-3 rounded-lg border border-accent/30 bg-accent/5 px-4 py-3 text-sm text-accent">
          <div className="mb-2 flex items-center gap-2">
            <Loader2 size={16} className="animate-spin" />
            <span>
              Uploading scans… {uploadProgress.sent}/{uploadProgress.total}
            </span>
          </div>
          <div className="h-1.5 overflow-hidden rounded-full bg-accent/20">
            <div
              className="h-full rounded-full bg-accent transition-all duration-200"
              style={{
                width: `${uploadProgress.total > 0 ? (uploadProgress.sent / uploadProgress.total) * 100 : 0}%`,
              }}
            />
          </div>
        </div>
      )}
      {cardDbMissing && <CardDbRequired />}
      {uploadError && !cardDbMissing && (
        <div className="mt-3 rounded-lg border border-red-500/30 bg-red-500/5 px-4 py-3 text-sm text-red-500">
          {uploadError}
        </div>
      )}
    </div>
  );
}
