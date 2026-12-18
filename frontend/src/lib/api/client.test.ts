import { setAccessTokenProvider } from "@/lib/authToken";
import { ApiError, authFetch, handleResponse } from "./client";

beforeEach(() => {
  setAccessTokenProvider(() => null);
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 204 }));
});

afterEach(() => {
  setAccessTokenProvider(() => null);
  vi.restoreAllMocks();
});

describe("authFetch", () => {
  it("adds the current access token without discarding caller headers", async () => {
    setAccessTokenProvider(() => "token-123");

    await authFetch("/api/example", { headers: { "Content-Type": "application/json" } });

    const [, options] = vi.mocked(globalThis.fetch).mock.calls[0];
    const headers = new Headers(options?.headers);
    expect(headers.get("Authorization")).toBe("Bearer token-123");
    expect(headers.get("Content-Type")).toBe("application/json");
  });

  it("does not add an authorization header without a token", async () => {
    await authFetch("/api/example");

    const [, options] = vi.mocked(globalThis.fetch).mock.calls[0];
    expect(new Headers(options?.headers).has("Authorization")).toBe(false);
  });
});

describe("handleResponse", () => {
  it("throws a structured error with status and response body", async () => {
    const response = new Response("not allowed", { status: 403 });

    const error = await handleResponse(response).catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 403, responseBody: "not allowed" });
    expect((error as Error).message).toBe("API error 403: not allowed");
  });
});
