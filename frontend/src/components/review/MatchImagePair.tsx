import { IdentityStrip } from "@/components/review/IdentityStrip";
import { ComparisonImagePanel, ScanImagePanel } from "@/components/review/ScanImagePanel";
import type { MatchSidebarState } from "@/hooks/useMatchSidebar";
import { useProgressiveMatchImage } from "@/hooks/useProgressiveMatchImage";
import { cardImageSrc } from "@/lib/cardImage";
import { MAX_STRIP_ZOOM, MIN_STRIP_ZOOM } from "@/lib/identityStrip";
import { Minus, Plus, RotateCcw } from "lucide-react";

/**
 * The scan/match pair and the magnified identity strip beneath it.
 *
 * Both sidebar layouts (fullscreen and the narrow sheet) render this, so the
 * pair stays one thing rather than two copies that can drift apart.
 */
export function MatchImagePair({
  s,
  scanKey,
  comparisonKey,
  comparisonAlt,
  isShowingBack,
  hasBack,
  activeMatchUrl,
  activeMatchLowRes,
  activeMatchLoaded,
  setActiveMatchLoaded,
  toggleBack,
}: {
  s: MatchSidebarState;
  scanKey: string;
  comparisonKey: string;
  comparisonAlt: string;
  isShowingBack: boolean;
  hasBack: boolean;
  activeMatchUrl: string | null;
  activeMatchLowRes: string | null | undefined;
  activeMatchLoaded: boolean;
  setActiveMatchLoaded: (v: boolean) => void;
  toggleBack: () => void;
}) {
  // Resolve exactly as the panels above do, so the strip reuses their already
  // decoded bytes instead of pulling the same image down a second time — and,
  // for the match, so it can't start the full-res download the panel is
  // deliberately holding back while the user is still stepping through cards.
  const scanStripSrc = s.scanImageUrl ? (cardImageSrc(s.scanImageUrl) ?? s.scanImageUrl) : null;
  const matchFull = activeMatchUrl ? (cardImageSrc(activeMatchUrl) ?? activeMatchUrl) : null;
  const matchSmall = activeMatchLowRes ? (cardImageSrc(activeMatchLowRes) ?? activeMatchLowRes) : null;
  const { base: matchBase, largeSrc: matchLarge } = useProgressiveMatchImage(matchFull, matchSmall);

  return (
    <div>
      <div className="flex gap-3">
        <ScanImagePanel
          imageUrl={s.scanImageUrl}
          cardKey={scanKey}
          loaded={s.scanImageLoaded}
          onLoad={() => s.setScanImageLoaded(true)}
          onRotate={() => s.onRotate("front")}
        />
        <ComparisonImagePanel
          imageUrl={activeMatchUrl}
          lowResUrl={activeMatchLowRes}
          cardKey={comparisonKey}
          loaded={activeMatchLoaded}
          onLoad={() => setActiveMatchLoaded(true)}
          altText={comparisonAlt}
          isShowingBack={isShowingBack}
          hasBack={hasBack}
          onRotateBack={() => s.onRotate("back")}
          onToggleBack={toggleBack}
        />
      </div>

      <div className="mt-2 flex gap-3">
        <IdentityStrip
          label="Scan — set & number"
          src={scanStripSrc}
          cardKey={scanKey}
          quad={s.scanCardQuad}
          alignment={s.scanStripAlignment}
          focal={s.stripFocal}
          zoom={s.stripZoom}
          onFocalChange={s.setStripFocal}
        />
        <IdentityStrip
          label={isShowingBack ? "Back — set & number" : "Match — set & number"}
          src={matchLarge ?? matchBase}
          cardKey={comparisonKey}
          quad={s.matchCardQuad}
          focal={s.stripFocal}
          zoom={s.stripZoom}
          onFocalChange={s.setStripFocal}
        />
      </div>

      <div className="mt-1 flex items-center gap-1 text-[10px] text-content-faint">
        <span className="flex-1">Drag either strip to compare another part of the card.</span>
        <button
          onClick={() => s.setStripZoom(s.stripZoom - 0.5)}
          disabled={s.stripZoom <= MIN_STRIP_ZOOM}
          className="rounded p-1 text-content-muted hover:bg-elevated hover:text-content-secondary disabled:opacity-30 disabled:hover:bg-transparent"
          title="Zoom out"
        >
          <Minus size={12} />
        </button>
        <span className="w-7 text-center tabular-nums">{s.stripZoom.toFixed(1)}×</span>
        <button
          onClick={() => s.setStripZoom(s.stripZoom + 0.5)}
          disabled={s.stripZoom >= MAX_STRIP_ZOOM}
          className="rounded p-1 text-content-muted hover:bg-elevated hover:text-content-secondary disabled:opacity-30 disabled:hover:bg-transparent"
          title="Zoom in"
        >
          <Plus size={12} />
        </button>
        <button
          onClick={s.resetStrip}
          className="rounded p-1 text-content-muted hover:bg-elevated hover:text-content-secondary"
          title="Back to the set/number line"
        >
          <RotateCcw size={12} />
        </button>
      </div>
    </div>
  );
}
