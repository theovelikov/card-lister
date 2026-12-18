import { useBackgroundOverlay } from "@/hooks/useBackgroundOverlay";

export function SidebarLogo() {
  const { overlay } = useBackgroundOverlay();
  return (
    <img src={overlay ? overlay.imageUrl : "/logo.svg"} alt="Logo" className="h-9 w-9 rounded-lg object-cover" />
  );
}
