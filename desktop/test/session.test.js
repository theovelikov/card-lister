const assert = require("node:assert/strict");
const { test } = require("node:test");
const { SESSION_COOKIE, installSessionCookie, newSessionToken, sessionCookie } = require("../src/session");

test("each launch gets a fresh unguessable token", () => {
  const tokens = new Set(Array.from({ length: 50 }, newSessionToken));
  assert.equal(tokens.size, 50);
  for (const token of tokens) assert.match(token, /^[A-Za-z0-9_-]{43}$/);
});

test("the cookie is scripts-proof, same-site only and dies with the app", () => {
  const cookie = sessionCookie("http://127.0.0.1:47615", "tok");
  assert.equal(cookie.name, SESSION_COOKIE);
  assert.equal(cookie.name, "cardlister_session");
  assert.equal(cookie.url, "http://127.0.0.1:47615");
  assert.equal(cookie.httpOnly, true);
  assert.equal(cookie.sameSite, "strict");
  assert.equal("expirationDate" in cookie, false);
});

test("the cookie is installed in the given session's cookie jar", async () => {
  const jar = [];
  await installSessionCookie({ set: async (details) => jar.push(details) }, "http://127.0.0.1:5000", "abc");
  assert.deepEqual(jar, [sessionCookie("http://127.0.0.1:5000", "abc")]);
});
