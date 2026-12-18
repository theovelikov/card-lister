/**
 * Marketplace brand marks, drawn to drop straight into a lucide icon slot
 * (same `size` / `className` props, same 24x24 viewBox).
 *
 * Colours are taken from each marketplace's own favicon, so the collapsed
 * sidebar rail is scannable by colour instead of showing two identical grey
 * shopping bags.
 */

import { useId } from "react";

interface BrandIconProps {
  size?: number;
  className?: string;
}

/**
 * eBay — the four brand colours as one tile. This is eBay's own 16px favicon
 * treatment: the wordmark is illegible that small, so the colour signature
 * carries the recognition.
 */
export function EbayIcon({ size = 16, className }: BrandIconProps) {
  // Separate bars read as a barcode at 16px, so the stripes butt together
  // inside one rounded tile — more colour mass, less noise.
  const clipId = useId();
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" className={className} role="img" aria-label="eBay">
      <defs>
        <clipPath id={clipId}>
          <rect x="1.5" y="4.5" width="21" height="15" rx="3.5" />
        </clipPath>
      </defs>
      <g clipPath={`url(#${clipId})`} shapeRendering="crispEdges">
        <rect x="1.5" y="4.5" width="5.25" height="15" fill="#E53238" />
        <rect x="6.75" y="4.5" width="5.25" height="15" fill="#0064D2" />
        <rect x="12" y="4.5" width="5.25" height="15" fill="#F5AF02" />
        <rect x="17.25" y="4.5" width="5.25" height="15" fill="#86B817" />
      </g>
    </svg>
  );
}

/**
 * TCGplayer — three fanned cards (yellow / blue / red) with the bolt on the
 * front card, matching their current app mark.
 */
export function TcgplayerIcon({ size = 16, className }: BrandIconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" className={className} role="img" aria-label="TCGplayer">
      <rect x="2.4" y="5.6" width="6.2" height="13.2" rx="1.6" fill="#FFBD14" transform="rotate(-9 5.5 12.2)" />
      <rect x="15.4" y="5.6" width="6.2" height="13.2" rx="1.6" fill="#F02D2D" transform="rotate(9 18.5 12.2)" />
      <rect x="7.4" y="3.6" width="9.2" height="16.8" rx="2.2" fill="#0968F6" />
      {/* lucide's zap outline (MIT), scaled to sit on the front card */}
      <path
        transform="translate(6.75 6.75) scale(0.4375)"
        d="M4 14a1 1 0 0 1-.78-1.63l9.9-10.2a.5.5 0 0 1 .86.46l-1.92 6.02A1 1 0 0 0 13 10h7a1 1 0 0 1 .78 1.63l-9.9 10.2a.5.5 0 0 1-.86-.46l1.92-6.02A1 1 0 0 0 11 14z"
        fill="#fff"
      />
    </svg>
  );
}
