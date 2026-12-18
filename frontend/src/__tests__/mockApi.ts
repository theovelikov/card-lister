import type { AppInfo } from "@/types";

export type RouteHandler = (init: RequestInit | undefined) => Response | Promise<Response>;

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

export function makeAppInfo(overrides: Partial<AppInfo> = {}): AppInfo {
  return {
    version: "1.0.0",
    desktop: true,
    dev_mode: false,
    data_dir: "/Users/me/Documents/Card Lister",
    restore_error: null,
    card_db: { installed: true, card_count: 42000, version: "card-db-v1", size_bytes: 250_000_000 },
    tesseract: { available: true, version: "5.3.4", path: "/usr/bin/tesseract" },
    ebay: { configured: false, connected: false, broker_available: false, mode: "none" },
    ...overrides,
  };
}

export function mockApi(routes: Record<string, RouteHandler>) {
  const fetchMock = vi.fn(async (input: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const path = input.split("?")[0];
    const handler = routes[`${method} ${path}`];
    if (handler) return handler(init);
    return jsonResponse({ detail: "Not Found" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}
