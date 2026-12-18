const { app, dialog, net, shell } = require("electron");
const { readConfig, writeConfig } = require("./config");
const { RELEASES_API, isNewer, latestAppRelease } = require("./releases");

const DAY_MS = 24 * 60 * 60 * 1000;

async function fetchLatestRelease() {
  const res = await net.fetch(RELEASES_API, {
    headers: { Accept: "application/vnd.github+json", "User-Agent": "CardLister-Desktop" },
  });
  if (!res.ok) throw new Error(`GitHub answered ${res.status}`);
  const latest = latestAppRelease(await res.json());
  if (!latest) throw new Error("GitHub listed no Card Lister releases");
  return latest;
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
