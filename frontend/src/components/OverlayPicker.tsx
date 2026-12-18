import { useAppInfo } from "@/hooks/useAppInfo";
import { POKEMON_OVERLAYS, useBackgroundOverlay } from "@/hooks/useBackgroundOverlay";
import { ImageIcon, X } from "lucide-react";
import { useMemo } from "react";
import { DropdownPicker } from "./DropdownPicker";

export function OverlayPicker() {
  const { overlayId, setOverlay } = useBackgroundOverlay();
  const { devMode } = useAppInfo();
  const emptyLabel = devMode ? "None" : "Background";

  const items = useMemo(
    () =>
      POKEMON_OVERLAYS.map((p) => ({
        id: p.id,
        label: p.name,
        icon: <img src={p.imageUrl} alt={p.name} className="h-6 w-6 flex-shrink-0 object-contain" />,
      })),
    []
  );

  return (
    <DropdownPicker
      items={items}
      selectedId={overlayId}
      onSelect={setOverlay}
      triggerIcon={<ImageIcon size={16} className="text-content-muted" />}
      triggerLabel={POKEMON_OVERLAYS.find((p) => p.id === overlayId)?.name ?? emptyLabel}
      title="Background overlay"
      width="w-72"
      defaultOption={{ label: "None", icon: <X size={16} className="flex-shrink-0" /> }}
    />
  );
}
