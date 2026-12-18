import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import worker, { AUTHORIZE_URL, MAX_BODY_BYTES, SCOPES, TOKEN_URL, decodeState } from "../src/index.js";

const ENV = { EBAY_CLIENT_ID: "Card-Lister-PRD-1", EBAY_CLIENT_SECRET: "PRD-secret", EBAY_RU_NAME: "Card_Lister-RuName" };
const BASE = "https://broker.example.workers.dev";
const STATE = "abcDEF123_-abcDEF123";

let calls;
let upstream;
const realFetch = globalThis.fetch;

beforeEach(() => {
  calls = [];
  upstream = () => new Response(JSON.stringify({ access_token: "AT", expires_in: 7200 }), { status: 200 });
  globalThis.fetch = async (url, init) => {
    calls.push({ url: String(url), init });
    return upstream();
  };
});

afterEach(() => {
  globalThis.fetch = realFetch;
});

function get(path, env = ENV) {
  return worker.fetch(new Request(`${BASE}${path}`), env);
}

function post(path, body, headers = { "content-type": "application/json" }) {
  const payload = typeof body === "string" ? body : JSON.stringify(body);
  return worker.fetch(new Request(`${BASE}${path}`, { method: "POST", headers, body: payload }), ENV);
}

function packedState(port, state) {
  return Buffer.from(JSON.stringify({ port, state })).toString("base64url");
}

describe("GET /ebay/login", () => {
  it("redirects to eBay consent with the RuName, scopes and packed state", async () => {
    const res = await get(`/ebay/login?port=47615&state=${STATE}`);
    assert.equal(res.status, 302);
    const location = new URL(res.headers.get("location"));
    assert.equal(`${location.origin}${location.pathname}`, AUTHORIZE_URL);
    assert.equal(location.searchParams.get("client_id"), ENV.EBAY_CLIENT_ID);
    assert.equal(location.searchParams.get("redirect_uri"), ENV.EBAY_RU_NAME);
    assert.equal(location.searchParams.get("response_type"), "code");
    assert.equal(location.searchParams.get("scope"), SCOPES.join(" "));
    assert.ok(!res.headers.get("location").includes("+"));
    assert.deepEqual(decodeState(location.searchParams.get("state")), { port: 47615, state: STATE });
    assert.equal(calls.length, 0);
  });

  it("does not ask for shipping-label access, which new developer keys lack", async () => {
    const res = await get(`/ebay/login?port=47615&state=${STATE}`);
    const scope = new URL(res.headers.get("location")).searchParams.get("scope");
    assert.ok(!scope.includes("sell.logistics"));
    assert.ok(scope.includes("sell.inventory"));
  });

  for (const query of ["port=80&state=" + STATE, "port=70000&state=" + STATE, "port=abc&state=" + STATE, "state=" + STATE]) {
    it(`rejects a bad port (${query})`, async () => {
      const res = await get(`/ebay/login?${query}`);
      assert.equal(res.status, 400);
      assert.equal((await res.json()).error, "invalid_request");
    });
  }

  it("rejects a missing or hostile state", async () => {
    assert.equal((await get("/ebay/login?port=47615")).status, 400);
    assert.equal((await get("/ebay/login?port=47615&state=%3Cscript%3E12345")).status, 400);
  });

  it("refuses to run without its secrets", async () => {
    const res = await get(`/ebay/login?port=47615&state=${STATE}`, {});
    assert.equal(res.status, 503);
  });
});

describe("GET /ebay/callback", () => {
  it("sends the code back to the app on localhost with the original state", async () => {
    const code = "v^1.1#i^1#r^1#p^3#I^3#f^0#t^Ul4x";
    const res = await get(`/ebay/callback?code=${encodeURIComponent(code)}&state=${packedState(51234, STATE)}&expires_in=299`);
    assert.equal(res.status, 302);
    const location = new URL(res.headers.get("location"));
    assert.equal(location.origin, "http://127.0.0.1:51234");
    assert.equal(location.pathname, "/api/auth/ebay/broker-callback");
    assert.equal(location.searchParams.get("code"), code);
    assert.equal(location.searchParams.get("state"), STATE);
  });

  it("reports a declined consent to the app", async () => {
    const res = await get(`/ebay/callback?declined=1&state=${packedState(47615, STATE)}`);
    const location = new URL(res.headers.get("location"));
    assert.equal(location.searchParams.get("error"), "access_denied");
    assert.equal(location.searchParams.get("state"), STATE);
    assert.equal(location.searchParams.has("code"), false);
  });

  it("never shows the code when the state did not come from the app", async () => {
    for (const query of [`code=${encodeURIComponent("v^1.1#secret")}`, `code=${encodeURIComponent("v^1.1#secret")}&state=${packedState(22, STATE)}`, `code=x&state=garbage`]) {
      const res = await get(`/ebay/callback?${query}`);
      assert.equal(res.status, 200);
      const html = await res.text();
      assert.match(html, /Start from Card Lister/);
      assert.doesNotMatch(html, /secret|textarea|paste/i);
    }
  });

  it("shows a friendly page when a declined consent has no usable state", async () => {
    const res = await get(`/ebay/callback?declined=1&state=${packedState(22, STATE)}`);
    assert.equal(res.status, 200);
    assert.match(await res.text(), /not connected to eBay/);
  });
});

describe("POST /ebay/token", () => {
  it("exchanges the code with Basic auth and returns eBay's JSON as-is", async () => {
    upstream = () => new Response(JSON.stringify({ access_token: "AT", refresh_token: "RT", expires_in: 7200 }), { status: 200 });
    const res = await post("/ebay/token", { code: "v^1.1#code" });
    assert.equal(res.status, 200);
    assert.deepEqual(await res.json(), { access_token: "AT", refresh_token: "RT", expires_in: 7200 });
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, TOKEN_URL);
    const expected = Buffer.from(`${ENV.EBAY_CLIENT_ID}:${ENV.EBAY_CLIENT_SECRET}`).toString("base64");
    assert.equal(calls[0].init.headers.authorization, `Basic ${expected}`);
    const form = new URLSearchParams(calls[0].init.body);
    assert.equal(form.get("grant_type"), "authorization_code");
    assert.equal(form.get("code"), "v^1.1#code");
    assert.equal(form.get("redirect_uri"), ENV.EBAY_RU_NAME);
  });

  it("passes eBay's error status and body through", async () => {
    upstream = () => new Response(JSON.stringify({ error: "invalid_grant", error_description: "expired" }), { status: 400 });
    const res = await post("/ebay/token", { code: "stale" });
    assert.equal(res.status, 400);
    assert.deepEqual(await res.json(), { error: "invalid_grant", error_description: "expired" });
  });

  it("answers 502 when eBay is unreachable or not JSON", async () => {
    upstream = () => {
      throw new TypeError("network");
    };
    assert.equal((await post("/ebay/token", { code: "c" })).status, 502);
    upstream = () => new Response("<html>", { status: 503 });
    assert.equal((await post("/ebay/token", { code: "c" })).status, 502);
  });

  it("validates the body strictly", async () => {
    assert.equal((await post("/ebay/token", {})).status, 400);
    assert.equal((await post("/ebay/token", { code: 5 })).status, 400);
    assert.equal((await post("/ebay/token", { code: "has space" })).status, 400);
    assert.equal((await post("/ebay/token", "not json")).status, 400);
    assert.equal((await post("/ebay/token", [1])).status, 400);
    assert.equal((await post("/ebay/token", { code: "c" }, { "content-type": "text/plain" })).status, 415);
    assert.equal((await post("/ebay/token", { code: "c".repeat(MAX_BODY_BYTES) })).status, 413);
    assert.equal(calls.length, 0);
  });

  it("only answers POST", async () => {
    assert.equal((await get("/ebay/token")).status, 405);
  });
});

describe("POST /ebay/refresh", () => {
  it("runs the refresh grant without a scope by default", async () => {
    const res = await post("/ebay/refresh", { refresh_token: "v^1.1#refresh" });
    assert.equal(res.status, 200);
    assert.equal((await res.json()).access_token, "AT");
    const form = new URLSearchParams(calls[0].init.body);
    assert.equal(form.get("grant_type"), "refresh_token");
    assert.equal(form.get("refresh_token"), "v^1.1#refresh");
    assert.equal(form.has("scope"), false);
  });

  it("forwards a valid scope and rejects a foreign one", async () => {
    await post("/ebay/refresh", { refresh_token: "r", scope: SCOPES.slice(0, 2).join(" ") });
    assert.equal(new URLSearchParams(calls[0].init.body).get("scope"), SCOPES.slice(0, 2).join(" "));
    assert.equal((await post("/ebay/refresh", { refresh_token: "r", scope: "https://evil.example/x" })).status, 400);
    assert.equal((await post("/ebay/refresh", { refresh_token: "r", scope: 3 })).status, 400);
    assert.equal(calls.length, 1);
  });

  it("requires a refresh token", async () => {
    assert.equal((await post("/ebay/refresh", { code: "x" })).status, 400);
  });
});

it("answers unknown paths with a JSON 404", async () => {
  const res = await get("/");
  assert.equal(res.status, 404);
  assert.equal(res.headers.get("content-type"), "application/json");
});
