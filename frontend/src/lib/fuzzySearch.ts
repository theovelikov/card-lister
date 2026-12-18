/**
 * Shared client-side search matcher.
 *
 * Generalizes the original `matchesTableSearch` (token-AND across whitespace,
 * field-OR, NFKC-normalized) and adds:
 *  - accent stripping (Latin diacritics only — Japanese voicing marks preserved)
 *  - typo tolerance via bounded edit distance, applied ONLY to human-text fields
 *
 * Fields are tagged `text` (fuzzy-eligible) or `code`. Code fields (SKU, item id,
 * set id, card number) are substring-only — never fuzzed — because edit-distance
 * matching on identifiers produces garbage (e.g. "abc123" matching "abc124").
 */

/** Minimum token length before fuzzy (edit-distance) matching kicks in. */
const FUZZY_MIN_LEN = 4;

export interface SearchField {
  value: string | null | undefined;
  kind: "text" | "code";
}

/** Build a fuzzy-eligible field. */
export const textField = (value: string | null | undefined): SearchField => ({ value, kind: "text" });
/** Build a substring-only (never fuzzed) field, e.g. SKU / item id / set id. */
export const codeField = (value: string | null | undefined): SearchField => ({ value, kind: "code" });

/**
 * NFKC compatibility fold, strip Latin combining diacritics (é→e), lowercase,
 * collapse whitespace. Japanese/CJK voicing marks (U+3099/U+309A) are outside the
 * stripped range and are recomposed, so katakana like ピカチュウ is preserved.
 */
export function normalizeText(s: string): string {
  const decomposed = s.normalize("NFKC").normalize("NFD");
  let stripped = "";
  for (const ch of decomposed) {
    const cp = ch.codePointAt(0) ?? 0;
    // Strip only the Combining Diacritical Marks block (U+0300–U+036F): é→e, ñ→n.
    // Japanese voicing marks (U+3099/U+309A) sit outside this range and survive.
    if (cp >= 0x0300 && cp <= 0x036f) continue;
    stripped += ch;
  }
  return stripped.normalize("NFC").toLowerCase().replace(/\s+/g, " ").trim();
}

/** Levenshtein distance with an early-exit ceiling; returns `max + 1` if it exceeds `max`. */
function boundedLevenshtein(a: string, b: string, max: number): number {
  const al = a.length;
  const bl = b.length;
  if (Math.abs(al - bl) > max) return max + 1;
  let prev = new Array<number>(bl + 1);
  for (let j = 0; j <= bl; j++) prev[j] = j;
  for (let i = 1; i <= al; i++) {
    const curr = new Array<number>(bl + 1);
    curr[0] = i;
    let rowMin = curr[0];
    for (let j = 1; j <= bl; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      curr[j] = Math.min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost);
      if (curr[j] < rowMin) rowMin = curr[j];
    }
    if (rowMin > max) return max + 1; // whole remaining matrix can only grow
    prev = curr;
  }
  return prev[bl];
}

/** Edit budget for a token: 1 typo for short words, 2 for longer ones. */
function maxEditsFor(token: string): number {
  return token.length >= 8 ? 2 : 1;
}

/** True if a token is eligible for fuzzy matching (long enough, no digits). */
function fuzzable(token: string): boolean {
  return token.length >= FUZZY_MIN_LEN && !/\d/.test(token);
}

function tokenMatchesField(fieldText: string, kind: "text" | "code", token: string): boolean {
  if (!fieldText) return false;
  if (fieldText.includes(token)) return true;
  if (kind !== "text" || !fuzzable(token)) return false;
  const max = maxEditsFor(token);
  for (const word of fieldText.split(" ")) {
    if (word.length < FUZZY_MIN_LEN) continue;
    if (boundedLevenshtein(token, word, max) <= max) return true;
  }
  return false;
}

interface NormField {
  text: string;
  kind: "text" | "code";
}

function normalizeFields(fields: SearchField[]): NormField[] {
  return fields.map((f) => ({ text: normalizeText(f.value ?? ""), kind: f.kind }));
}

/**
 * Primary matcher. Every whitespace-separated query token must match at least one
 * field (token-AND, field-OR). Empty query matches everything.
 */
export function matchesQuery(query: string, fields: SearchField[]): boolean {
  const q = normalizeText(query);
  if (!q) return true;
  const tokens = q.split(" ").filter(Boolean);
  const norm = normalizeFields(fields);
  return tokens.every((token) => norm.some((f) => tokenMatchesField(f.text, f.kind, token)));
}

/** Per-token relevance: exact > whole-prefix > word-exact > word-prefix > substring > fuzzy. */
function tokenScore(field: NormField, token: string): number {
  const { text, kind } = field;
  if (!text) return 0;
  if (text === token) return 1;
  if (text.startsWith(token)) return 0.9;
  const words = text.split(" ");
  if (words.includes(token)) return 0.85;
  if (words.some((w) => w.startsWith(token))) return 0.75;
  if (text.includes(token)) return 0.6;
  if (kind !== "text" || !fuzzable(token)) return 0;
  const max = maxEditsFor(token);
  let bestEdits = max + 1;
  for (const word of words) {
    if (word.length < FUZZY_MIN_LEN) continue;
    const d = boundedLevenshtein(token, word, max);
    if (d < bestEdits) bestEdits = d;
  }
  if (bestEdits > max) return 0;
  return Math.max(0.3, 0.5 - 0.1 * (bestEdits - 1));
}

/**
 * Relevance score in [0, 1] for ranking. Returns 0 if any token is unmatched
 * (consistent with {@link matchesQuery}), otherwise the mean of best per-token scores.
 */
export function scoreQuery(query: string, fields: SearchField[]): number {
  const q = normalizeText(query);
  if (!q) return 0;
  const tokens = q.split(" ").filter(Boolean);
  const norm = normalizeFields(fields);
  let total = 0;
  for (const token of tokens) {
    let best = 0;
    for (const f of norm) {
      const s = tokenScore(f, token);
      if (s > best) best = s;
    }
    if (best === 0) return 0;
    total += best;
  }
  return total / tokens.length;
}
