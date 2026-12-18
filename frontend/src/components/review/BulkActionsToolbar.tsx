import type { SelectOption } from "@/components/ui/Select";
import type { Action } from "@/hooks/useAppState";
import type { CardEntry } from "@/types";
import { BASE_FINISHES, getAvailableFinishes } from "@/types";
import {
  ArrowLeftRight,
  CalendarMinus,
  CheckCircle2,
  DollarSign,
  ImageOff,
  Images,
  Languages,
  MapPin,
  Paintbrush,
  RefreshCw,
  RotateCcw,
  ScanLine,
  Sparkles,
  Trash2,
  TrendingUp,
  XCircle,
} from "lucide-react";
import { useCallback, useMemo, useState } from "react";
import { BulkConditionModal } from "./BulkConditionModal";
import { BulkDeleteModal } from "./BulkDeleteModal";
import { BulkFinishModal } from "./BulkFinishModal";
import { BulkLanguageModal } from "./BulkLanguageModal";
import { BulkLocationModal } from "./BulkLocationModal";
import { BulkAdjustPriceModal, BulkSetPriceModal } from "./BulkPriceModal";

type ModalType = "condition" | "finish" | "language" | "setPrice" | "adjustPrice" | "location" | "delete" | null;

interface BulkActionsToolbarProps {
  selectedCount: number;
  selectedCards: CardEntry[];
  dispatch: React.Dispatch<Action>;
  conditionOptions: SelectOption[];
  chaosSortEnabled: boolean;
  floorPrice: number;
  onRescan: () => void;
  onSwapSides: () => void;
  swapEligibleCount: number;
  isSwapping: boolean;
  activeRescanCount: number;
  queuedRescanCount: number;
  rescanEligibleCount: number;
}

export function BulkActionsToolbar({
  selectedCount,
  selectedCards,
  dispatch,
  conditionOptions,
  chaosSortEnabled,
  floorPrice,
  onRescan,
  onSwapSides,
  swapEligibleCount,
  isSwapping,
  activeRescanCount,
  queuedRescanCount,
  rescanEligibleCount,
}: BulkActionsToolbarProps) {
  const disabled = selectedCount === 0;
  const isRescanning = activeRescanCount + queuedRescanCount > 0;

  // Derive finish options from the union of all selected cards' available finishes
  const finishOptions = useMemo<SelectOption[]>(() => {
    if (selectedCards.length === 0) {
      return BASE_FINISHES.map((f) => ({ label: f, value: f }));
    }
    const seen = new Set<string>();
    const ordered: string[] = [];
    for (const card of selectedCards) {
      for (const f of getAvailableFinishes(card.listing?.card)) {
        if (!seen.has(f)) {
          seen.add(f);
          ordered.push(f);
        }
      }
    }
    return ordered.length > 0
      ? ordered.map((f) => ({ label: f, value: f }))
      : BASE_FINISHES.map((f) => ({ label: f, value: f }));
  }, [selectedCards]);

  const [activeModal, setActiveModal] = useState<ModalType>(null);

  const openModal = useCallback((type: ModalType) => {
    setActiveModal(type);
  }, []);

  const closeModal = useCallback(() => {
    setActiveModal(null);
  }, []);

  const btnClass =
    "flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-content-muted transition-colors hover:bg-elevated hover:text-content-secondary disabled:pointer-events-none disabled:opacity-30";

  const separatorClass = "h-4 w-px bg-border shrink-0";

  return (
    <>
      <div
        className={`flex items-center gap-0.5 border-b px-2 py-1 transition-opacity duration-150 ${
          disabled ? "pointer-events-none border-border opacity-40" : "border-border"
        }`}
      >
        {/* Edit actions */}
        <button onClick={() => openModal("condition")} disabled={disabled} className={btnClass} title="Set condition">
          <Paintbrush size={13} />
          <span className="hidden sm:inline">Condition</span>
        </button>
        <button onClick={() => openModal("finish")} disabled={disabled} className={btnClass} title="Set finish">
          <Sparkles size={13} />
          <span className="hidden sm:inline">Finish</span>
        </button>
        <button onClick={() => openModal("language")} disabled={disabled} className={btnClass} title="Set language">
          <Languages size={13} />
          <span className="hidden sm:inline">Language</span>
        </button>
        <button onClick={() => openModal("setPrice")} disabled={disabled} className={btnClass} title="Set price">
          <DollarSign size={13} />
          <span className="hidden sm:inline">Set Price</span>
        </button>
        <button onClick={() => openModal("adjustPrice")} disabled={disabled} className={btnClass} title="Adjust prices">
          <TrendingUp size={13} />
          <span className="hidden sm:inline">Adjust</span>
        </button>
        {chaosSortEnabled && (
          <button
            onClick={() => openModal("location")}
            disabled={disabled}
            className={btnClass}
            title="Assign location"
          >
            <MapPin size={13} />
            <span className="hidden sm:inline">Location</span>
          </button>
        )}

        <div className={separatorClass} />

        {/* Quick actions (no input needed) */}
        <button
          onClick={onRescan}
          disabled={disabled || rescanEligibleCount === 0}
          className={`${btnClass} text-accent hover:text-accent`}
          title={
            rescanEligibleCount === 0 && selectedCount > 0
              ? "All selected cards are already queued or rescanning"
              : isRescanning
                ? `Add ${rescanEligibleCount} selected card${rescanEligibleCount === 1 ? "" : "s"} to the rescan queue`
                : "Re-identify selected cards from their stored front scans"
          }
        >
          <RefreshCw size={13} className={isRescanning ? "animate-spin" : ""} />
          <span className="hidden sm:inline">
            {isRescanning && rescanEligibleCount > 0 ? `Queue ${rescanEligibleCount}` : "Rescan"}
          </span>
        </button>
        {isRescanning && (
          <span className="ml-1 whitespace-nowrap text-[11px] tabular-nums text-content-faint">
            {activeRescanCount} running{queuedRescanCount > 0 ? ` · ${queuedRescanCount} queued` : ""}
          </span>
        )}
        <button
          onClick={onSwapSides}
          disabled={disabled || swapEligibleCount === 0 || isSwapping}
          className={btnClass}
          title={
            swapEligibleCount === 0 && selectedCount > 0
              ? "Only uploaded cards with both scans can be swapped"
              : "Swap front and back, then re-identify — for a box scanned backs-first"
          }
        >
          <ArrowLeftRight size={13} className={isSwapping ? "animate-pulse" : ""} />
          <span className="hidden sm:inline">Swap Sides</span>
        </button>
        <button
          onClick={() => dispatch({ type: "BULK_ACCEPT_ESTIMATES" })}
          disabled={disabled}
          className={btnClass}
          title="Accept scan suggestions (condition & finish) — applied values keep an 'auto' tag"
        >
          <ScanLine size={13} />
          <span className="hidden sm:inline">Accept Scans</span>
        </button>
        <button
          onClick={() => dispatch({ type: "BULK_RESET_PRICE" })}
          disabled={disabled}
          className={btnClass}
          title="Reset prices to market value"
        >
          <RotateCcw size={13} />
        </button>
        <button
          onClick={() => dispatch({ type: "BULK_CLEAR_SCHEDULE" })}
          disabled={disabled}
          className={btnClass}
          title="Clear schedule"
        >
          <CalendarMinus size={13} />
        </button>
        <button
          onClick={() => dispatch({ type: "BULK_SET_CATALOG_IMAGES", enabled: true })}
          disabled={disabled}
          className={btnClass}
          title="List these cards with the catalog art instead of their own scans"
        >
          <Images size={13} />
        </button>
        <button
          onClick={() => dispatch({ type: "BULK_SET_CATALOG_IMAGES", enabled: false })}
          disabled={disabled}
          className={btnClass}
          title="Go back to listing these cards' own scans"
        >
          <ImageOff size={13} />
        </button>
        <button
          onClick={() => dispatch({ type: "BULK_MARK_PUBLISHED", published: true })}
          disabled={disabled}
          className={btnClass}
          title="Mark as published"
        >
          <CheckCircle2 size={13} />
        </button>
        <button
          onClick={() => dispatch({ type: "BULK_MARK_PUBLISHED", published: false })}
          disabled={disabled}
          className={btnClass}
          title="Mark as unpublished"
        >
          <XCircle size={13} />
        </button>

        <div className={separatorClass} />

        <button
          onClick={() => openModal("delete")}
          disabled={disabled}
          className="flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-content-muted transition-colors hover:bg-red-500/10 hover:text-red-500 disabled:pointer-events-none disabled:opacity-30"
          title="Delete selected"
        >
          <Trash2 size={13} />
        </button>
      </div>

      {/* Modals */}
      {activeModal === "condition" && (
        <BulkConditionModal
          selectedCount={selectedCount}
          conditionOptions={conditionOptions}
          dispatch={dispatch}
          onClose={closeModal}
        />
      )}

      {activeModal === "finish" && (
        <BulkFinishModal
          selectedCount={selectedCount}
          finishOptions={finishOptions}
          dispatch={dispatch}
          onClose={closeModal}
        />
      )}

      {activeModal === "language" && (
        <BulkLanguageModal selectedCount={selectedCount} dispatch={dispatch} onClose={closeModal} />
      )}

      {activeModal === "setPrice" && (
        <BulkSetPriceModal
          selectedCount={selectedCount}
          defaultFloorPrice={floorPrice}
          dispatch={dispatch}
          onClose={closeModal}
        />
      )}

      {activeModal === "adjustPrice" && (
        <BulkAdjustPriceModal selectedCount={selectedCount} dispatch={dispatch} onClose={closeModal} />
      )}

      {chaosSortEnabled && activeModal === "location" && (
        <BulkLocationModal
          selectedCount={selectedCount}
          selectedCards={selectedCards}
          dispatch={dispatch}
          onClose={closeModal}
        />
      )}

      {activeModal === "delete" && (
        <BulkDeleteModal selectedCount={selectedCount} dispatch={dispatch} onClose={closeModal} />
      )}
    </>
  );
}
