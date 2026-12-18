const { app, dialog, net, shell } = require("electron");
const { readConfig, writeConfig } = require("./config");

const LATEST_RELEASE_API = "https://api.github.com/repos/theovelikov/card-lister/releases/latest";
const DAY_MS = 24 * 60 * 60 * 1000;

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

async function fetchLatestRelease() {
  const res = await net.fetch(LATEST_RELEASE_API, {
    headers: { Accept: "application/vnd.github+json", "User-Agent": "CardLister-Desktop" },
  });
  if (!res.ok) throw new Error(`GitHub answered ${res.status}`);
  const body = await res.json();
  return { tag: body.tag_name, url: body.html_url };
}

function messageBox(window, options) {
  return window ? dialog.showMessageBox(window, options) : dialog.showMessageBox(options);
}

async function checkForUpdates({ manual, window }) {
  let latest;
  try {
    latest = await fetchLatestRelease();
  } catch (err) {
    if (manual) {
      messageBox(window, {
        type: "warning",
        message: "Couldn't check for updates",
        detail: `${err.message}. Check your internet connection and try again.`,
      });
    }
    return;
  }
  writeConfig({ lastUpdateCheck: Date.now() });
  const current = app.getVersion();
  if (isNewer(latest.tag, current)) {
    const { response } = await messageBox(window, {
      type: "info",
      message: `Card Lister ${latest.tag.replace(/^v/, "")} is available`,
      detail: `You have version ${current}. Download the new installer from the release page; your data stays where it is.`,
      buttons: ["Download", "Later"],
      defaultId: 0,
      cancelId: 1,
    });
    if (response === 0) shell.openExternal(latest.url);
  } else if (manual) {
    messageBox(window, { type: "info", message: "You're up to date", detail: `Card Lister ${current} is the latest version.` });
  }
}

function scheduleUpdateChecks(getWindow) {
  const checkIfDue = () => {
    if (Date.now() - (readConfig().lastUpdateCheck || 0) >= DAY_MS) {
      checkForUpdates({ manual: false, window: getWindow() });
    }
  };
  checkIfDue();
  setInterval(checkIfDue, DAY_MS / 4).unref();
}

module.exports = { checkForUpdates, scheduleUpdateChecks, isNewer };
