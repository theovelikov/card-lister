import Select, { type SelectOption } from "@/components/ui/Select";
import type { Action } from "@/hooks/useAppState";
import { REVIEW_LANGUAGE_OPTIONS } from "@/lib/constants";
import { Languages } from "lucide-react";
import { useCallback, useState } from "react";
import { BulkActionModal } from "./BulkActionModal";

const LANGUAGE_OPTIONS: SelectOption[] = REVIEW_LANGUAGE_OPTIONS.map((o) => ({ label: o.label, value: o.value }));

interface BulkLanguageModalProps {
  selectedCount: number;
  dispatch: React.Dispatch<Action>;
  onClose: () => void;
}

export function BulkLanguageModal({ selectedCount, dispatch, onClose }: BulkLanguageModalProps) {
  const [language, setLanguage] = useState<string | null>(null);

  const handleConfirm = useCallback(() => {
    if (!language) return;
    dispatch({ type: "BULK_UPDATE_LANGUAGE", language });
    onClose();
  }, [language, dispatch, onClose]);

  return (
    <BulkActionModal
      title={`Set Language — ${selectedCount} card${selectedCount !== 1 ? "s" : ""}`}
      icon={<Languages size={16} className="text-accent" />}
      onClose={onClose}
      onConfirm={handleConfirm}
      confirmDisabled={!language}
    >
      <Select
        options={LANGUAGE_OPTIONS}
        value={language}
        onChange={(val) => setLanguage(val)}
        placeholder="Select language..."
        isSearchable={false}
      />
      <p className="mt-2 text-xs text-content-muted">
        Changes the listed language only — the matched card and its price stay as they are.
      </p>
    </BulkActionModal>
  );
}
