const fs = require("node:fs");
const path = require("node:path");
const { app, BrowserWindow, Menu, dialog, session, shell } = require("electron");
const { readConfig, writeConfig } = require("./config");
const { dataFolderFor } = require("./dataFolder");
const { RotatingLog } = require("./log");
const { startBackend, waitForHealth, stopBackend } = require("./backend");
const { installSessionCookie, newSessionToken } = require("./session");
const { checkForUpdates, scheduleUpdateChecks } = require("./updates");

let log;
let backend = null;
let mainWindow = null;
let loadingWindow = null;
let appUrl = null;
let quitting = false;
let backendStopped = false;

const logsDir = () => path.join(app.getPath("userData"), "logs");
const defaultDataDir = () => path.join(app.getPath("documents"), "Card Lister");
const currentDataDir = () => readConfig().dataDir;

function isAppUrl(url) {
  return Boolean(appUrl) && (url === appUrl || url.startsWith(`${appUrl}/`));
}

function openExternal(url) {
  if (/^(https?|mailto):/i.test(url)) shell.openExternal(url);
}

async function chooseFolder(title, defaultPath) {
  const result = await dialog.showOpenDialog({
    title,
    defaultPath,
    buttonLabel: "Use this folder",
    properties: ["openDirectory", "createDirectory", "promptToCreate"],
  });
  return result.canceled ? null : result.filePaths[0];
}

async function resolveDataDir() {
  const saved = currentDataDir();
  if (saved) {
    try {
      fs.mkdirSync(saved, { recursive: true });
      return saved;
    } catch (err) {
      log.line(`saved data folder unusable (${err.message}), asking again`);
    }
  }
  const fallback = defaultDataDir();
  for (;;) {
    const { response } = await dialog.showMessageBox({
      type: "question",
      message: "Where should Card Lister keep your data?",
      detail: `Your cards, scans, listings and settings are stored in one folder. The default is:\n\n${fallback}\n\nYou can change this later from the File menu.`,
      buttons: ["Use this folder", "Choose another folder…", "Quit"],
      defaultId: 0,
      cancelId: 2,
    });
    if (response === 2) return null;
    const picked = response === 0 ? fallback : await chooseFolder("Choose a folder for Card Lister data", fallback);
    const chosen = picked && picked !== fallback ? dataFolderFor(picked) : picked;
    if (chosen) {
      fs.mkdirSync(chosen, { recursive: true });
      writeConfig({ dataDir: chosen });
      return chosen;
    }
  }
}

async function changeDataDir() {
  const current = currentDataDir();
  const picked = await chooseFolder("Choose a new folder for Card Lister data", current || defaultDataDir());
  const chosen = picked && dataFolderFor(picked);
  if (!chosen || chosen === current) return;
  const { response } = await dialog.showMessageBox(mainWindow, {
    type: "question",
    message: "Restart Card Lister with this folder?",
    detail: `Card Lister will restart and use:\n${chosen}\n\nNothing is moved. Your current data stays in:\n${current}`,
    buttons: ["Restart", "Cancel"],
    defaultId: 0,
    cancelId: 1,
  });
  if (response !== 0) return;
  writeConfig({ dataDir: chosen });
  app.relaunch();
  app.quit();
}

function openDataDir() {
  const dir = currentDataDir();
  if (dir) shell.openPath(dir);
}

function openLogs() {
  shell.openPath(logsDir());
}

function buildMenu() {
  const isMac = process.platform === "darwin";
  const fileMenu = {
    label: "File",
    submenu: [
      { label: "Open Data Folder", click: openDataDir },
      { label: "Change Data Folder…", click: changeDataDir },
      { label: "View Logs", click: openLogs },
      { label: "Check for Updates…", click: () => checkForUpdates({ manual: true, window: mainWindow }) },
      { type: "separator" },
      isMac ? { role: "close" } : { role: "quit" },
    ],
  };
  const template = [
    ...(isMac ? [{ role: "appMenu" }] : []),
    fileMenu,
    { role: "editMenu" },
    { role: "viewMenu" },
    { role: "windowMenu" },
  ];
  return Menu.buildFromTemplate(template);
}

function createLoadingWindow() {
  const win = new BrowserWindow({
    width: 380,
    height: 240,
    frame: false,
    resizable: false,
    show: false,
    center: true,
    backgroundColor: "#111827",
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  win.loadFile(path.join(__dirname, "loading.html"));
  win.once("ready-to-show", () => win.show());
  return win;
}

function createMainWindow(url) {
  const win = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 900,
    minHeight: 600,
    show: false,
    title: "Card Lister",
    icon: path.join(__dirname, "icon.png"),
    backgroundColor: "#111827",
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  win.webContents.setWindowOpenHandler(({ url: target }) => {
    if (isAppUrl(target)) return { action: "allow" };
    openExternal(target);
    return { action: "deny" };
  });
  win.webContents.on("will-navigate", (event, target) => {
    if (isAppUrl(target)) return;
    event.preventDefault();
    openExternal(target);
  });
  let bluetoothTimer = null;
  win.webContents.on("select-bluetooth-device", (event, devices, callback) => {
    event.preventDefault();
    if (devices.length > 0) {
      clearTimeout(bluetoothTimer);
      bluetoothTimer = null;
      callback(devices[0].deviceId);
      return;
    }
    if (!bluetoothTimer) {
      bluetoothTimer = setTimeout(() => {
        bluetoothTimer = null;
        callback("");
      }, 20000);
    }
  });
  win.once("ready-to-show", () => {
    win.show();
    if (loadingWindow && !loadingWindow.isDestroyed()) loadingWindow.close();
    loadingWindow = null;
  });
  win.on("closed", () => {
    mainWindow = null;
  });
  win.loadURL(`${url}/`);
  return win;
}

async function showFailure(message, detail, offerRestart) {
  if (loadingWindow && !loadingWindow.isDestroyed()) loadingWindow.hide();
  const buttons = offerRestart ? ["Restart", "View Logs", "Quit"] : ["View Logs", "Quit"];
  for (;;) {
    const { response } = await dialog.showMessageBox({
      type: "error",
      message,
      detail: `${detail}\n\nThe log file has the details.`,
      buttons,
      defaultId: 0,
      cancelId: buttons.length - 1,
    });
    const choice = buttons[response];
    if (choice === "View Logs") {
      openLogs();
      continue;
    }
    if (choice === "Restart") app.relaunch();
    app.quit();
    return;
  }
}

async function boot() {
  log = new RotatingLog(path.join(logsDir(), "backend.log"));
  log.line(`Card Lister ${app.getVersion()} starting on ${process.platform}-${process.arch}`);
  Menu.setApplicationMenu(buildMenu());

  const externalUrl = process.env.CARDLISTER_BACKEND_URL;
  const dataDir = externalUrl ? currentDataDir() : await resolveDataDir();
  if (!externalUrl && !dataDir) {
    app.quit();
    return;
  }

  loadingWindow = createLoadingWindow();
  try {
    if (externalUrl) {
      appUrl = externalUrl.replace(/\/+$/, "");
    } else {
      const sessionToken = newSessionToken();
      backend = await startBackend({ dataDir, log, sessionToken });
      appUrl = backend.url;
      await installSessionCookie(session.defaultSession.cookies, appUrl, sessionToken);
    }
    await waitForHealth(appUrl, backend?.child);
  } catch (err) {
    log.line(`startup failed: ${err.message}`);
    await showFailure("Card Lister couldn't start", err.message, false);
    return;
  }

  backend?.child.exited.then(({ code, signal }) => {
    if (quitting) return;
    showFailure("Card Lister stopped unexpectedly", `The engine exited (${code ?? signal}).`, true);
  });

  mainWindow = createMainWindow(appUrl);
  scheduleUpdateChecks(() => mainWindow);
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (!mainWindow) return;
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.focus();
  });

  app.on("window-all-closed", () => app.quit());

  app.on("before-quit", (event) => {
    quitting = true;
    if (!backend || backendStopped) return;
    event.preventDefault();
    if (backend.stopping) return;
    backend.stopping = stopBackend(backend.child).then(() => {
      backendStopped = true;
      app.quit();
    });
  });

  app
    .whenReady()
    .then(boot)
    .catch((err) => {
      log?.line(`boot failed: ${err.stack || err.message}`);
      return showFailure("Card Lister couldn't start", err.message, false);
    });
}
