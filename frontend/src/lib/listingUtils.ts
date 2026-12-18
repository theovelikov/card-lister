import type { Card, CardEntry } from "@/types";
import { cardNumber, displayName, setCode } from "@/types";
import { LANGUAGE_TAGS } from "./constants";

export const TITLE_MAX_LENGTH = 80;

function languageTag(lang?: string): string {
  if (!lang || lang === "en") return "";
  return LANGUAGE_TAGS[lang] ?? lang.toUpperCase();
}

/**
 * Resolve a card's language: explicit per-card override > session language > DB row.
 * Mirrors _effective_language in backend/app/services/ebay_export.py — the two must
 * agree or the previewed title differs from the published one.
 */
export function effectiveLanguage(sessionLanguage: string, cardLanguage?: string, override?: string): string {
  if (override) return override;
  return sessionLanguage !== "en" ? sessionLanguage : (cardLanguage ?? "en");
}

/**
 * Which language partition of the card catalog to query for one card — used by
 * the Review search box and by a targeted rescan. An explicit per-card override
 * wins; otherwise the session's language does.
 *
 * Unlike effectiveLanguage this ignores the matched row's own language: that is
 * the *output* of the last identification, so letting it pick the partition
 * would lock a card matched to the wrong language into that language forever.
 */
export function lookupLanguage(sessionLanguage: string, override?: string): string {
  return override || sessionLanguage;
}

const DROP_ORDER = ["{brand}", "{condition}", "{rarity}", "{finish}"];

const MIN_TITLE_LENGTH = 60;

function getSuffixCandidates(c: Card): string[] {
  const candidates: string[] = [];
  if (c.types?.length) candidates.push(c.types[0]);
  if (c.subtypes?.length) candidates.push(c.subtypes[0]);
  if (c.artist) {
    const parts = c.artist.trim().split(/\s+/);
    candidates.push(parts[parts.length - 1]);
  }
  if (c.national_pokedex_numbers?.length) {
    candidates.push(`#${c.national_pokedex_numbers[0]}`);
  }
  return candidates;
}

const SPECIFIC_FINISH_WORDS = [
  "friend ball",
  "master ball",
  "quick ball",
  "great ball",
  "ultra ball",
  "repeat ball",
  "heavy ball",
  "level ball",
  "timer ball",
  "premier ball",
  "luxury ball",
  "dream ball",
  "beast ball",
  "love ball",
  "dusk ball",
  "nest ball",
  "moon ball",
  "lure ball",
  "dive ball",
  "heal ball",
  "net ball",
  "poke ball",
  "pokeball",
  "masterball",
  "energy symbol",
  "darkness energy",
  "darkeness energy",
  "psychic energy",
  "fighting energy",
  "lightning energy",
  "fire energy",
  "water energy",
  "grass energy",
  "metal energy",
  "fairy energy",
  "team rocket",
  "cosmos",
  "cracked ice",
  "1st edition",
];

function isSpecificFinish(finish: string): boolean {
  const fl = finish.toLowerCase();
  return SPECIFIC_FINISH_WORDS.some((w) => fl.includes(w));
}

function dedupRarityFinish(rarity: string, finish: string): [string, string] {
  if (finish === "Normal") return [rarity, ""];
  if (isSpecificFinish(finish)) {
    if (/\s+holo\b/i.test(rarity)) {
      rarity = rarity.replace(/\s+[Hh]olo\b/, "");
    }
    return [rarity, finish];
  }
  if ((finish === "Holo" || finish === "Holofoil") && rarity.toLowerCase().includes("holo")) {
    return [rarity, ""];
  }
  if (finish === "Reverse Holo" && /\s+holo\b/i.test(rarity)) {
    rarity = rarity.replace(/\s+[Hh]olo\b/, "");
    return [rarity, finish];
  }
  return [rarity, finish];
}

/**
 * Clean up the punctuation a dropped/empty token leaves behind. A template like
 * "{name} - {set_name} ({condition}) {finish}" renders "()" and a dangling dash
 * once length-trimming empties a token. Mirrors _tidy_dropped_tokens in
 * backend/app/services/ebay_export.py — the two must agree or the preview
 * differs from the published title.
 */
function tidyDroppedTokens(title: string): string {
  return title
    .replace(/[([]\s*[)\]]/g, "")
    .replace(/(?:\s*[-|,]\s*){2,}/g, " - ")
    .replace(/^\s*[-|,]\s*|\s*[-|,]\s*$/g, "");
}

export function buildListingTitle(card: CardEntry, template: string, sessionLanguage: string = "en"): string {
  const match = card.result?.top_match;
  const listing = card.listing;
  if (!match) return "";
  const c = match.card;
  const rawFinish = listing?.finish ?? "Normal";
  const [displayRarity, displayFinish] = dedupRarityFinish(c.rarity ?? "", rawFinish);
  const replacements: Record<string, string> = {
    "{name}": displayName(c),
    "{card_number}": cardNumber(c),
    "{set_name}": c.set_name,
    "{set}": setCode(c),
    "{set_id}": setCode(c),
    "{rarity}": displayRarity,
    "{finish}": displayFinish,
    "{condition}": listing?.condition ?? "",
    "{brand}": c.game === "mtg" ? "MTG" : "Pokemon",
  };
  const effLang = effectiveLanguage(sessionLanguage, c.language, listing?.language);
  replacements["{language}"] = languageTag(effLang);

  function build(repl: Record<string, string>): string {
    let t = template;
    for (const [key, val] of Object.entries(repl)) {
      t = t.split(key).join(val);
    }
    t = t.normalize("NFKD").replace(/[^\x20-\x7E]/g, "");
    t = tidyDroppedTokens(t);
    t = t.replace(/\s+/g, " ").trim();
    const tag = languageTag(effLang);
    if (tag && !t.includes(tag)) {
      t = `${t} [${tag}]`;
      t = t.replace(/\s+/g, " ").trim();
    }
    return t;
  }

  let title = build(replacements);

  // Phase 1: DROP — if over 80 chars, progressively remove low-priority tokens
  if (title.length > TITLE_MAX_LENGTH) {
    const leadsWithBrand = template.trimStart().startsWith("{brand}");
    for (const token of DROP_ORDER) {
      if (token === "{brand}" && leadsWithBrand) continue;
      if (template.includes(token)) {
        replacements[token] = "";
        title = build(replacements);
        if (title.length <= TITLE_MAX_LENGTH) break;
      }
    }
    if (title.length > TITLE_MAX_LENGTH) {
      title = title.slice(0, 77).replace(/\s+\S*$/, "") + "...";
    }
  }

  // Phase 2: PAD — if under 60 chars, append suffix candidates for searchability
  if (title.length < MIN_TITLE_LENGTH) {
    const candidates = getSuffixCandidates(c).filter((s) => !title.toLowerCase().includes(s.toLowerCase()));
    for (const suffix of candidates) {
      const padded = `${title} ${suffix}`;
      if (padded.length <= TITLE_MAX_LENGTH) {
        title = padded;
      }
      if (title.length >= MIN_TITLE_LENGTH) break;
    }
  }

  return title;
}

const CONDITION_CODES = new Set(["NM", "LP", "MP", "HP", "DMG"]);

const CONDITION_NAME_TO_CODE: Record<string, string> = {
  "near mint": "NM",
  "lightly played": "LP",
  "moderately played": "MP",
  "heavily played": "HP",
  damaged: "DMG",
};

// TCGplayer embeds the printing in its condition column ("Near Mint Holofoil").
function stripPrintingSuffix(s: string): string {
  return s
    .replace(/\b(reverse holofoil|holofoil|foil|normal)\b/gi, "")
    .replace(/\s+/g, " ")
    .trim();
}

/** Normalize a condition value (code or full name, possibly with a printing suffix) to a short code. */
export function conditionToCode(condition?: string): string {
  if (!condition) return "";
  const base = stripPrintingSuffix(condition);
  if (!base) return "";
  const upper = base.toUpperCase();
  if (CONDITION_CODES.has(upper)) return upper;
  const mapped = CONDITION_NAME_TO_CODE[base.toLowerCase()];
  if (mapped) return mapped;
  const first = upper.split(/\s+/)[0];
  if (CONDITION_CODES.has(first)) return first;
  return base;
}

/** Derive a display finish from a TCGplayer condition string (which embeds the printing). */
export function finishFromTcgCondition(condition?: string): string {
  if (!condition) return "";
  const c = condition.toLowerCase();
  if (/reverse\s+holo(foil)?/.test(c)) return "Reverse Holo";
  if (/holo(foil)?|\bfoil\b/.test(c)) return "Holo";
  return "";
}

function cleanRawTitle(title: string): string {
  return (title || "")
    .replace(/^\s*pok[eé]mon\s+/i, "")
    .replace(/\s+tcg\s*$/i, "")
    .replace(/\s+/g, " ")
    .trim();
}

function buildNumber(number?: string, setTotal?: string | number): string {
  const n = (number || "").trim();
  if (!n) return "";
  if (n.includes("/")) return n;
  const total = setTotal != null ? String(setTotal).trim() : "";
  return total ? `${n}/${total}` : n;
}

export interface PickListParts {
  name?: string;
  finish?: string; // "Holo", "Reverse Holo", "Normal", ""
  number?: string; // "4" or "4/102"
  setTotal?: string | number; // optional denominator if `number` lacks one
  set?: string;
  condition?: string; // code ("NM") or full ("Near Mint Holofoil")
  fallbackTitle?: string;
}

/**
 * Build a uniform pick-list label: `Name - [Finish] Number/Total Set ConditionCode`.
 * Drops the "Pokemon" prefix, omits a "Normal"/empty finish, and renders the
 * condition as a short code. Falls back to a cleaned raw title when no name is known.
 */
export function formatPickListLabel(parts: PickListParts): string {
  const name = (parts.name || "").trim();
  if (!name) return cleanRawTitle(parts.fallbackTitle || "");

  const segments: string[] = [];

  const finish = (parts.finish || "").trim();
  if (finish && finish.toLowerCase() !== "normal") segments.push(finish);

  const num = buildNumber(parts.number, parts.setTotal);
  if (num) segments.push(num);

  const set = (parts.set || "").trim();
  if (set) segments.push(set);

  const cond = conditionToCode(parts.condition);
  if (cond) segments.push(cond);

  const tail = segments.join(" ");
  return tail ? `${name} - ${tail}` : name;
}

export function buildEbaySearchQuery(card: CardEntry): string {
  const match = card.result?.top_match;
  if (!match) return "";
  const c = match.card;
  const finish = card.listing?.finish;
  const condition = card.listing?.condition;
  const parts = [displayName(c), cardNumber(c), c.set_name];
  if (condition) {
    parts.push(condition);
  }
  if (finish && finish !== "Normal") {
    parts.push(finish);
  }
  return parts.filter(Boolean).join(" ");
}
