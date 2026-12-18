import { useBackgroundOverlay } from "../hooks/useBackgroundOverlay";

export default function BackgroundOverlay() {
  const { overlay } = useBackgroundOverlay();

  if (!overlay) return null;

  return (
    <div className="pointer-events-none fixed inset-0 z-0 flex items-center justify-center overflow-hidden pl-56">
      <img
        src={overlay.imageUrl}
        alt=""
        draggable={false}
        className="h-[120vh] w-auto select-none object-contain opacity-[0.07] grayscale-[30%]"
      />
    </div>
  );
}
