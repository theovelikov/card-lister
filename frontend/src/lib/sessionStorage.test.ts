import {
  makeCard,
  makeIdentificationResponse,
  makeIdentificationResult,
  makeListingItem,
} from "@/__tests__/fixtures/cards";
import {
  deleteSession,
  deserializeCards,
  getActiveSessionId,
  getSession,
  getSessionSummariesPage,
  saveSession,
  serializeCards,
  setActiveSessionId,
} from "@/lib/sessionStorage";
import { getVariantMarketPrice } from "@/pages/reviewUtils";
import type { CardEntry, PersistedCard, Session, SessionSummary } from "@/types";
import { DEFAULT_SETTINGS, getAvailableFinishes } from "@/types";
import { IDBFactory } from "fake-indexeddb";

// ---------------------------------------------------------------------------
// In-memory mock for the session-store API
// ---------------------------------------------------------------------------
let sessionStore: Map<string, { session: Session; summary: SessionSummary }>;

function mockFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  const method = init?.method?.toUpperCase() ?? "GET";

  // List: GET /api/session-store/?offset=N&limit=N
  const listMatch = url.match(/\/session-store\/\?(.+)$/);
  if (listMatch && method === "GET") {
    const params = new URLSearchParams(listMatch[1]);
    const offset = Number(params.get("offset") ?? 0);
    const limit = Number(params.get("limit") ?? 50);
    const all = [...sessionStore.values()].map((v) => v.summary).sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
    const slice = all.slice(offset, offset + limit);
    return Promise.resolve(
      new Response(JSON.stringify({ summaries: slice, has_more: offset + limit < all.length }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );
  }

  // Single-item routes: /api/session-store/{id}
  const itemMatch = url.match(/\/session-store\/([^/?]+)$/);
  if (itemMatch) {
    const id = itemMatch[1];

    if (method === "PUT") {
      const body = JSON.parse(init?.body as string);
      sessionStore.set(id, body);
      return Promise.resolve(new Response(null, { status: 204 }));
    }

    if (method === "GET") {
      const entry = sessionStore.get(id);
      if (!entry) return Promise.resolve(new Response(null, { status: 404 }));
      return Promise.resolve(
        new Response(JSON.stringify(entry.session), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      );
    }

    if (method === "DELETE") {
      sessionStore.delete(id);
      return Promise.resolve(new Response(null, { status: 204 }));
    }
  }

  return Promise.resolve(new Response(null, { status: 404 }));
}

function makeSession(overrides?: Partial<Session>): Session {
  return {
    id: "test-session-1",
    name: "Test Session",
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

beforeEach(() => {
  localStorage.clear();
  sessionStore = new Map();
  vi.stubGlobal("fetch", vi.fn(mockFetch));
  // Reset IndexedDB between tests
  globalThis.indexedDB = new IDBFactory();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Session persistence (IndexedDB)", () => {
  it("saveSession then getSession roundtrip", async () => {
    const session = makeSession();

    await saveSession(session);
    const retrieved = await getSession(session.id);

    expect(retrieved).toBeDefined();
    expect(retrieved!.id).toBe(session.id);
    expect(retrieved!.name).toBe(session.name);
    expect(retrieved!.createdAt).toBe(session.createdAt);
  });

  it("encodes ids with URL characters from older watcher sessions", async () => {
    const session = makeSession({ id: "watcher-w0-box-#3" });

    await saveSession(session);
    const retrieved = await getSession(session.id);

    const urls = vi
      .mocked(fetch)
      .mock.calls.map(([input]) => (input instanceof Request ? input.url : input.toString()));
    expect(urls.some((url) => url.endsWith("/session-store/watcher-w0-box-%233"))).toBe(true);
    expect(urls.some((url) => url.includes("#"))).toBe(false);
    expect(retrieved?.id).toBe("watcher-w0-box-#3");
  });

  it("getSession returns undefined for non-existent ID", async () => {
    const result = await getSession("non-existent-id");
    expect(result).toBeUndefined();
  });

  it("deleteSession removes the session", async () => {
    const session = makeSession();
    await saveSession(session);

    await deleteSession(session.id);

    const result = await getSession(session.id);
    expect(result).toBeUndefined();
  });

  it("deleteSession clears active session ID if it matches", async () => {
    const session = makeSession();
    await saveSession(session);
    setActiveSessionId(session.id);

    await deleteSession(session.id);

    expect(getActiveSessionId()).toBeNull();
  });

  it("deleteSession does not clear active session ID if it does not match", async () => {
    const session = makeSession();
    await saveSession(session);
    setActiveSessionId("other-session");

    await deleteSession(session.id);

    expect(getActiveSessionId()).toBe("other-session");
  });

  it("getSessionSummariesPage returns summaries for saved sessions", async () => {
    const session = makeSession({
      cardCount: 5,
      identifiedCount: 3,
    });
    await saveSession(session);

    const result = await getSessionSummariesPage(0, 10);
    expect(result.summaries).toHaveLength(1);
    expect(result.summaries[0].id).toBe(session.id);
    expect(result.summaries[0].name).toBe(session.name);
    expect(result.summaries[0].cardCount).toBe(5);
    expect(result.summaries[0].identifiedCount).toBe(3);
  });

  it("getSessionSummariesPage respects limit", async () => {
    const sessions = Array.from({ length: 5 }, (_, i) =>
      makeSession({
        id: `session-${i}`,
        name: `Session ${i}`,
        updatedAt: `2025-01-0${i + 1}T00:00:00.000Z`,
      })
    );

    for (const s of sessions) {
      await saveSession(s);
    }

    const result = await getSessionSummariesPage(0, 3);
    expect(result.summaries).toHaveLength(3);
    expect(result.hasMore).toBe(true);
  });

  it("getSessionSummariesPage respects offset", async () => {
    const sessions = Array.from({ length: 5 }, (_, i) =>
      makeSession({
        id: `session-${i}`,
        name: `Session ${i}`,
        updatedAt: `2025-01-0${i + 1}T00:00:00.000Z`,
      })
    );

    for (const s of sessions) {
      await saveSession(s);
    }

    const result = await getSessionSummariesPage(3, 10);
    expect(result.summaries).toHaveLength(2);
    expect(result.hasMore).toBe(false);
  });
});

describe("deserializeCards — self-heals legacy Japanese price keys", () => {
  // Sessions saved before the suffix fix stored Japanese variants under keys that
  // kept the " - Japanese" suffix snake-cased in. deserializeCards must re-key them
  // so old sessions surface Poke Ball / Master Ball Holo without a manual refresh.
  function makeLegacyJaCard() {
    return makeCard({
      id: "ja-SV11B-078",
      rarity: "Uncommon",
      tcgplayer_prices: {
        normal: { market: 0.09, low: 0.01, mid: 0.15, high: 1.5 },
        japanese: { market: 0.09, low: 0.01 },
        poke_ball_holofoil_japanese: { market: 0.25, low: 0.09 },
        master_ball_holofoil_japanese: { market: 3.44, low: 5.0 },
      },
    });
  }

  it("re-keys legacy variant keys on both listing.card and result.top_match.card", async () => {
    const persisted: PersistedCard[] = [
      {
        id: "ja-SV11B-078",
        preview: "blob://x",
        sessionId: "s1",
        status: "identified",
        result: makeIdentificationResponse({
          top_match: makeIdentificationResult({ card: makeLegacyJaCard() }),
          alternatives: [],
        }),
        listing: makeListingItem({ card: makeLegacyJaCard(), finish: "Normal" }),
      },
    ];

    const [entry] = await deserializeCards(persisted);

    for (const card of [entry.result!.top_match.card, entry.listing!.card]) {
      const keys = Object.keys(card.tcgplayer_prices ?? {});
      expect(keys).toContain("poke_ball_holofoil");
      expect(keys).toContain("master_ball_holofoil");
      expect(keys).not.toContain("poke_ball_holofoil_japanese");
      expect(keys).not.toContain("japanese");
      expect(getAvailableFinishes(card)).toEqual(expect.arrayContaining(["Poke Ball Holo", "Master Ball Holo"]));
      expect(getVariantMarketPrice(card, "Master Ball Holo")).toBe(3.44);
    }
  });
});

describe("serializeCards — cards a server ingest has not reached yet", () => {
  function entry(id: string, status: CardEntry["status"]): CardEntry {
    return {
      id,
      file: new File([], "scan.jpg"),
      preview: `/uploads/sessions/u/s/${id}.jpg`,
      sessionId: "session-1",
      status,
    };
  }

  it("keeps pending cards", async () => {
    // These are the ingest job's own placeholders. Dropping them would delete
    // scans the server is mid-way through identifying.
    const persisted = await serializeCards([entry("c1", "identified"), entry("c2", "pending")]);
    expect(persisted.map((c) => c.id)).toEqual(["c1", "c2"]);
  });

  it("still drops cards that were never handed to the server", async () => {
    const persisted = await serializeCards([entry("c1", "uploading")]);
    expect(persisted).toHaveLength(0);
  });
});

describe("serializeCards — a scan whose blob url died before the save", () => {
  function entry(id: string): CardEntry {
    return {
      id,
      file: new File([], "scan.jpg"),
      preview: `blob:http://localhost/${id}-front`,
      backPreview: `blob:http://localhost/${id}-back`,
      sessionId: "session-1",
      status: "identified",
    };
  }

  function stubDeadBlobUrls(): void {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
        if (url.startsWith("blob:")) return Promise.reject(new TypeError("Failed to fetch"));
        return mockFetch(input, init);
      })
    );
  }

  // Stands in for the full-res copy an earlier save parked under this id.
  function seedStoredImage(id: string, dataUrl: string): Promise<void> {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open("pokemon-card-lister", 10);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains("card_images")) db.createObjectStore("card_images", { keyPath: "id" });
      };
      req.onsuccess = () => {
        const db = req.result;
        const tx = db.transaction("card_images", "readwrite");
        tx.objectStore("card_images").put({ id, data: dataUrl });
        tx.oncomplete = () => {
          db.close();
          resolve();
        };
        tx.onerror = () => reject(tx.error ?? new Error("seed image write failed"));
      };
      req.onerror = () => reject(req.error ?? new Error("seed image db open failed"));
    });
  }

  // Ordered first on purpose: sessionStorage caches its IndexedDB read handle at
  // module scope while the suite hands each test a fresh IDBFactory, so only the
  // first test to read holds a handle on the live one. Later tests use ids that
  // exist in no factory, which is what they assert about anyway.
  it("recovers from the full-res copy an earlier save parked in IndexedDB", async () => {
    const stored = "data:image/jpeg;base64,c3RvcmVk";
    await seedStoredImage("c1", stored);
    await seedStoredImage("c1_back", stored);
    stubDeadBlobUrls();

    const [persisted] = await serializeCards([entry("c1")]);

    expect(persisted.preview).toBe(stored);
    expect(persisted.backPreview).toBe(stored);
  });

  // A revoked url reads as a network error. Persisting "" for it would wipe the
  // card's only pointer to the scan, so the old value has to survive instead.
  it("keeps the existing value rather than blanking it", async () => {
    stubDeadBlobUrls();

    const [persisted] = await serializeCards([entry("c2")]);

    expect(persisted.preview).toBe("blob:http://localhost/c2-front");
    expect(persisted.backPreview).toBe("blob:http://localhost/c2-back");
  });
});
