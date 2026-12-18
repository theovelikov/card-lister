const RELEASES_API = "https://api.github.com/repos/theovelikov/card-lister/releases?per_page=50";

function parseVersion(text) {
  const match = /^v?(\d+)\.(\d+)\.(\d+)/.exec(String(text || "").trim());
  return match ? match.slice(1, 4).map(Number) : null;
}

function isNewer(candidate, current) {
  const a = parseVersion(candidate);
  const b = parseVersion(current);
  if (!a || !b) return false;
  for (let i = 0; i < 3; i += 1) {
    if (a[i] !== b[i]) return a[i] > b[i];
  }
  return false;
}

function isAppRelease(release) {
  return Boolean(release && !release.draft && !release.prerelease && /^v\d+\.\d+\.\d+/.test(release.tag_name || ""));
}

function latestAppRelease(releases) {
  let latest = null;
  for (const release of Array.isArray(releases) ? releases : []) {
    if (!isAppRelease(release)) continue;
    if (!latest || isNewer(release.tag_name, latest.tag_name)) latest = release;
  }
  return latest && { tag: latest.tag_name, url: latest.html_url };
}

module.exports = { RELEASES_API, isNewer, latestAppRelease };
