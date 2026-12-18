const assert = require("node:assert/strict");
const { test } = require("node:test");
const { isNewer, latestAppRelease } = require("../src/releases");

const release = (tag, extra = {}) => ({ tag_name: tag, html_url: `https://example.test/${tag}`, ...extra });

test("a newer card database release does not hide the newest app release", () => {
  const latest = latestAppRelease([release("card-db-v2"), release("v1.0.1"), release("v1.0.0"), release("card-db-v1")]);
  assert.deepEqual(latest, { tag: "v1.0.1", url: "https://example.test/v1.0.1" });
});

test("drafts and prereleases are skipped and versions compare numerically", () => {
  const latest = latestAppRelease([
    release("v1.2.0", { prerelease: true }),
    release("v1.3.0", { draft: true }),
    release("v1.0.9"),
    release("v1.0.10"),
  ]);
  assert.equal(latest.tag, "v1.0.10");
});

test("no app release at all yields nothing", () => {
  assert.equal(latestAppRelease([release("card-db-v1")]), null);
  assert.equal(latestAppRelease({ message: "rate limited" }), null);
});

test("isNewer compares semantic versions", () => {
  assert.equal(isNewer("v1.0.2", "1.0.1"), true);
  assert.equal(isNewer("v1.0.1", "1.0.1"), false);
  assert.equal(isNewer("card-db-v9", "1.0.1"), false);
});
