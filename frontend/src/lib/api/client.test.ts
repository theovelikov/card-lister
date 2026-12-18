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
    expect((error as Error).message).toBe("not allowed");
  });

  it("shows only the detail of a FastAPI error", async () => {
    const body = JSON.stringify({
      detail: "Card database not installed. Download it from Settings to identify cards.",
    });

    const error = await handleResponse(new Response(body, { status: 409 })).catch((caught: unknown) => caught);

    expect((error as Error).message).toBe("Card database not installed. Download it from Settings to identify cards.");
    expect(error).toMatchObject({ status: 409, responseBody: body });
  });

  it("joins validation messages instead of dumping the payload", () => {
    const body = JSON.stringify({ detail: [{ loc: ["body", "name"], msg: "Field required", type: "missing" }] });

    expect(new ApiError(422, body).message).toBe("Field required");
  });

  it("never shows an HTML error page or unreadable JSON", () => {
    expect(new ApiError(502, "<html><body>Bad gateway</body></html>").message).toBe("Request failed (error 502)");
    expect(new ApiError(500, JSON.stringify({ error: "boom" })).message).toBe("Request failed (error 500)");
    expect(new ApiError(500, "").message).toBe("Request failed (error 500)");
  });
});
