function formatSessionName(): string {
  const now = new Date();
  const month = now.toLocaleString([], { month: "short" });
  const day = now.getDate();
  const time = now.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return `${month} ${day} ${time}`;
}

/**
 * Auto session name. Chaos-sorted scans land in one contiguous run of storage
 * slots, so the run itself ("MTG1 #1-139") names the session far better than
 * the time of day; without a location there's nothing to name it after.
 */
export function autoSessionName(
  location: { label: string; startNumber: number } | null,
  chaosSortEnabled: boolean,
  cardCount?: number
): string {
  if (!chaosSortEnabled || !location) return formatSessionName();
  const { label, startNumber } = location;
  if (!cardCount || cardCount <= 1) return `${label} #${startNumber}`;
  return `${label} #${startNumber}-${startNumber + cardCount - 1}`;
}
