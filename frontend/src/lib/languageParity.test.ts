import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { LANGUAGE_TAGS, PRICED_LANGUAGES, REVIEW_LANGUAGE_OPTIONS } from "./constants";

/**
 * The frontend renders the title preview; the backend publishes the real title
 * and the Language aspect. If these two tables drift, a card previews as [CHN]
 * and publishes as [CH] — which is exactly the bug that existed before this file.
 * Rather than duplicating the table in a fixture, parse the backend's own source.
 */
const LANGUAGES_PY = join(__dirname, "../../../backend/app/services/languages.py");

function parseBackendTable(src: string): Record<string, { name: string; tag: string }> {
  const body = src.slice(src.indexOf("LANGUAGES: dict[str, tuple[str, str]] = {"), src.indexOf("\n}\n"));
  const out: Record<string, { name: string; tag: string }> = {};
  for (const m of body.matchAll(/"([a-z]+)":\s*\("([^"]*)",\s*"([^"]*)"\)/g)) {
    out[m[1]] = { name: m[2], tag: m[3] };
  }
  return out;
}

function parseBackendTuple(src: string, name: string): string[] {
  const start = src.indexOf(name);
  const body = src.slice(start, src.indexOf(")", start));
  return [...body.matchAll(/"([a-z]+)"/g)].map((m) => m[1]);
}

describe("language table parity with the backend", () => {
  const src = readFileSync(LANGUAGES_PY, "utf-8");

  it("title tags match backend LANGUAGES exactly", () => {
    const backend = parseBackendTable(src);
    expect(Object.keys(backend).length).toBeGreaterThan(0);
    const backendTags = Object.fromEntries(Object.entries(backend).map(([code, v]) => [code, v.tag]));
    expect(LANGUAGE_TAGS).toEqual(backendTags);
  });

  it("review options match backend SELECTABLE_LANGUAGES", () => {
    const backend = parseBackendTuple(src, "SELECTABLE_LANGUAGES");
    expect(REVIEW_LANGUAGE_OPTIONS.map((o) => o.value)).toEqual(backend);
  });

  it("priced languages match backend PRICED_LANGUAGES", () => {
    const backend = parseBackendTuple(src, "PRICED_LANGUAGES");
    expect([...PRICED_LANGUAGES].sort()).toEqual([...backend].sort());
  });

  it("every selectable language has a tag and a name", () => {
    const backend = parseBackendTable(src);
    for (const opt of REVIEW_LANGUAGE_OPTIONS) {
      expect(backend[opt.value], `missing backend entry for ${opt.value}`).toBeDefined();
    }
  });
});
