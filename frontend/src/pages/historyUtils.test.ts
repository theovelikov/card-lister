import { buildCombinedSession } from "@/pages/historyUtils";
import type { PersistedCard, Session, UploadSession } from "@/types";
import { DEFAULT_SETTINGS } from "@/types";

function makePersistedCard(overrides?: Partial<PersistedCard>): PersistedCard {
  return {
    id: `card-${Math.random().toString(36).slice(2, 8)}`,
    preview: "data:image/jpeg;base64,mock",
    sessionId: "session-1",
    status: "identified",
    ...overrides,
  };
}

function makeUploadSession(overrides?: Partial<UploadSession>): UploadSession {
  return {
    id: "upload-1",
    name: "Upload 1",
    createdAt: "2025-01-01T00:00:00.000Z",
    cardIds: [],
    mode: "front-only",
    ...overrides,
  };
}

function makeSession(overrides?: Partial<Session>): Session {
  return {
    id: "session-1",
    name: "Session 1",
    createdAt: "2025-01-01T00:00:00.000Z",
    updatedAt: "2025-01-01T00:00:00.000Z",
    cardCount: 0,
    identifiedCount: 0,
    cards: [],
    sessions: [],
    settings: { ...DEFAULT_SETTINGS },
    ...overrides,
  };
}

const NOW = "2025-06-01T12:00:00.000Z";

describe("buildCombinedSession", () => {
  it("merges cards from all sessions preserving storage assignments", () => {
    const card1 = makePersistedCard({
      id: "c1",
      sessionId: "s1",
      storage: { locationLabel: "Bin-A", position: 1 },
    });
    const card2 = makePersistedCard({
      id: "c2",
      sessionId: "s2",
      storage: { locationLabel: "Bin-B", position: 3 },
    });

    const s1 = makeSession({ id: "s1", name: "S1", cards: [card1], cardCount: 1 });
    const s2 = makeSession({ id: "s2", name: "S2", cards: [card2], cardCount: 1 });

    const result = buildCombinedSession([s1, s2], NOW);

    expect(result.cards).toHaveLength(2);
    expect(result.cards[0].storage).toEqual({ locationLabel: "Bin-A", position: 1 });
    expect(result.cards[1].storage).toEqual({ locationLabel: "Bin-B", position: 3 });
  });

  it("preserves sessionId on each card unchanged", () => {
    const card1 = makePersistedCard({ id: "c1", sessionId: "original-s1" });
    const card2 = makePersistedCard({ id: "c2", sessionId: "original-s2" });

    const s1 = makeSession({ id: "s1", cards: [card1] });
    const s2 = makeSession({ id: "s2", cards: [card2] });

    const result = buildCombinedSession([s1, s2], NOW);

    expect(result.cards[0].sessionId).toBe("original-s1");
    expect(result.cards[1].sessionId).toBe("original-s2");
  });

  it("computes cardCount and identifiedCount from all cards", () => {
    const cards = [
      makePersistedCard({ status: "identified" }),
      makePersistedCard({ status: "identified" }),
      makePersistedCard({ status: "error" }),
    ];

    const s1 = makeSession({ cards: [cards[0]] });
    const s2 = makeSession({ cards: [cards[1], cards[2]] });

    const result = buildCombinedSession([s1, s2], NOW);

    expect(result.cardCount).toBe(3);
    expect(result.identifiedCount).toBe(2);
  });

  it("uses settings and language from most recently updated session", () => {
    const s1 = makeSession({
      id: "s1",
      updatedAt: "2025-01-01T00:00:00.000Z",
      settings: { ...DEFAULT_SETTINGS, default_condition: "LP" },
      language: "en",
    });
    const s2 = makeSession({
      id: "s2",
      updatedAt: "2025-03-01T00:00:00.000Z",
      settings: { ...DEFAULT_SETTINGS, default_condition: "NM" },
      language: "ja",
    });

    const result = buildCombinedSession([s1, s2], NOW);

    expect(result.settings.default_condition).toBe("NM");
    expect(result.language).toBe("ja");
  });

  it("uses earliest createdAt from source sessions", () => {
    const s1 = makeSession({ createdAt: "2025-03-01T00:00:00.000Z", updatedAt: "2025-03-01T00:00:00.000Z" });
    const s2 = makeSession({ createdAt: "2025-01-15T00:00:00.000Z", updatedAt: "2025-01-15T00:00:00.000Z" });

    const result = buildCombinedSession([s1, s2], NOW);

    expect(result.createdAt).toBe("2025-01-15T00:00:00.000Z");
  });

  it("generates combined- prefixed ID", () => {
    const s1 = makeSession();
    const s2 = makeSession({ id: "s2" });

    const result = buildCombinedSession([s1, s2], NOW);

    expect(result.id).toMatch(/^combined-\d+$/);
  });

  it("truncates combined name to 80 characters", () => {
    const sessions = Array.from({ length: 10 }, (_, i) =>
      makeSession({
        id: `s${i}`,
        name: `Very Long Session Name Number ${i}`,
      })
    );

    const result = buildCombinedSession(sessions, NOW);

    expect(result.name.length).toBeLessThanOrEqual(80);
    expect(result.name).toMatch(/^Combined: /);
  });

  it("concatenates upload sessions from all sources", () => {
    const us1 = makeUploadSession({ id: "u1", name: "Upload 1" });
    const us2 = makeUploadSession({ id: "u2", name: "Upload 2" });
    const us3 = makeUploadSession({ id: "u3", name: "Upload 3" });

    const s1 = makeSession({ sessions: [us1, us2] });
    const s2 = makeSession({ id: "s2", sessions: [us3] });

    const result = buildCombinedSession([s1, s2], NOW);

    expect(result.sessions).toHaveLength(3);
    expect(result.sessions.map((s) => s.id)).toEqual(expect.arrayContaining(["u1", "u2", "u3"]));
  });

  it("merges exportHistory from all sessions", () => {
    const s1 = makeSession({
      exportHistory: [{ platform: "ebay", method: "direct", exportedAt: "2025-01-01T00:00:00Z", cardCount: 5 }],
    });
    const s2 = makeSession({
      id: "s2",
      exportHistory: [{ platform: "tcgplayer", method: "csv", exportedAt: "2025-02-01T00:00:00Z", cardCount: 3 }],
    });

    const result = buildCombinedSession([s1, s2], NOW);

    expect(result.exportHistory).toHaveLength(2);
    expect(result.exportHistory![0].platform).toBe("ebay");
    expect(result.exportHistory![1].platform).toBe("tcgplayer");
  });

  it("handles sessions with no exportHistory", () => {
    const s1 = makeSession({ exportHistory: undefined });
    const s2 = makeSession({ id: "s2", exportHistory: undefined });

    const result = buildCombinedSession([s1, s2], NOW);

    expect(result.exportHistory).toEqual([]);
  });

  it("preserves card listing and result data untouched", () => {
    const card = makePersistedCard({
      id: "c1",
      listing: {
        card: { id: "base1-25", name: "Pikachu" } as PersistedCard["listing"] extends infer T
          ? T extends { card: infer C }
            ? C
            : never
          : never,
        condition: "NM",
        condition_id: 3000,
        finish: "Holo",
        price: 9.99,
        quantity: 1,
        image_urls: ["https://example.com/img.jpg"],
        entryIds: ["c1"],
        source_session_id: "original-session",
      } as unknown as PersistedCard["listing"],
      result: {
        top_match: { card: { name: "Pikachu" }, confidence: 98, phash_distance: 2, method: "phash" },
        alternatives: [],
        needs_review: false,
      } as unknown as PersistedCard["result"],
    });

    const s1 = makeSession({ cards: [card] });
    const s2 = makeSession({ id: "s2" });

    const result = buildCombinedSession([s1, s2], NOW);

    const combined = result.cards.find((c) => c.id === "c1")!;
    expect(combined.listing).toBe(card.listing);
    expect(combined.result).toBe(card.result);
  });
});
