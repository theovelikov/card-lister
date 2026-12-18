export interface TcgplayerSkippedCard {
  index: number;
  name: string;
  number: string;
  set_name: string;
  reason: string;
}

export function parseSkippedHeader(value: string | null): TcgplayerSkippedCard[] {
  if (!value) return [];
  try {
    const parsed: unknown = JSON.parse(decodeURIComponent(value));
    return Array.isArray(parsed) ? (parsed as TcgplayerSkippedCard[]) : [];
  } catch {
    return [];
  }
}

export function parseSkippedIndexes(value: string | null): number[] {
  if (!value) return [];
  return value
    .split(",")
    .map((part) => Number.parseInt(part, 10))
    .filter((index) => Number.isInteger(index));
}

export function describeSkippedCards(skipped: TcgplayerSkippedCard[], total = skipped.length): string {
  const cards = skipped.map((s) => `${s.name} #${s.number} (${s.set_name}): ${s.reason}`);
  const noun = total === 1 ? "card was" : "cards were";
  const more = total > skipped.length ? `; and ${total - skipped.length} more` : "";
  return `${total} ${noun} left out of the TCGplayer CSV and not marked exported. ${cards.join("; ")}${more}`;
}

export class TcgplayerExportError extends Error {
  readonly skipped: TcgplayerSkippedCard[];

  constructor(message: string, skipped: TcgplayerSkippedCard[]) {
    super(skipped.length > 0 ? `${message}. ${describeSkippedCards(skipped)}` : message);
    this.name = "TcgplayerExportError";
    this.skipped = skipped;
  }
}

export function tcgplayerExportError(status: number, body: string): Error {
  try {
    const parsed = JSON.parse(body) as { detail?: { message?: string; skipped?: TcgplayerSkippedCard[] } };
    const detail = parsed.detail;
    if (detail && typeof detail === "object" && detail.message) {
      return new TcgplayerExportError(detail.message, detail.skipped ?? []);
    }
  } catch {
    return new Error(`Export error: ${body || status}`);
  }
  return new Error(`Export error: ${body || status}`);
}
