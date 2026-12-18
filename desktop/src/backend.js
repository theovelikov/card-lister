const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const { execFile, execFileSync, spawn } = require("node:child_process");
const { app } = require("electron");

const PREFERRED_PORT = 47615;
const HEALTH_TIMEOUT_MS = 180000;
const isWindows = process.platform === "win32";
const repoRoot = path.resolve(__dirname, "..", "..");

function listenOn(port) {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.once("error", reject);
    server.listen({ host: "127.0.0.1", port }, () => {
      const { port: bound } = server.address();
      server.close(() => resolve(bound));
    });
  });
}

async function pickPort() {
  try {
    return await listenOn(PREFERRED_PORT);
  } catch {
    return listenOn(0);
  }
}

function backendCommand() {
  if (app.isPackaged) {
    const exe = isWindows ? "cardlister-backend.exe" : "cardlister-backend";
    const cwd = path.join(process.resourcesPath, "backend");
    return { command: path.join(cwd, exe), args: [], cwd };
  }
  const venvPython = isWindows
    ? path.join(repoRoot, "backend", ".venv", "Scripts", "python.exe")
    : path.join(repoRoot, "backend", ".venv", "bin", "python");
  const python = process.env.CARDLISTER_PYTHON || venvPython;
  const cwd = path.join(repoRoot, "backend");
  return { command: python, args: [path.join(cwd, "desktop_entry.py")], cwd };
}

function resourceDir(name) {
  if (app.isPackaged) return path.join(process.resourcesPath, name);
  if (name === "frontend") return path.join(repoRoot, "frontend", "dist");
  return path.join(__dirname, "..", "build", name);
}

function tesseractEnv(log) {
  const root = resourceDir("tesseract");
  const command = path.join(root, "bin", isWindows ? "tesseract.exe" : "tesseract");
  const tessdata = path.join(root, "tessdata");
  if (!fs.existsSync(command)) return {};
  const env = { ...process.env, TESSDATA_PREFIX: tessdata };
  try {
    const out = execFileSync(command, ["--version"], { env, timeout: 15000, windowsHide: true });
    log.line(`bundled tesseract ok: ${String(out).split("\n")[0]}`);
    return { TESSERACT_CMD: command, TESSDATA_PREFIX: tessdata };
  } catch (err) {
    log.line(`bundled tesseract unusable, falling back to PATH: ${err.message}`);
    return {};
  }
}

function searchPath() {
  const extra = process.platform === "darwin" ? ["/opt/homebrew/bin", "/usr/local/bin"] : [];
  return [process.env.PATH || "", ...extra].filter(Boolean).join(path.delimiter);
}

async function startBackend({ dataDir, log, sessionToken }) {
  const port = await pickPort();
  const { command, args, cwd } = backendCommand();
  const env = {
    ...process.env,
    PATH: searchPath(),
    PYTHONUNBUFFERED: "1",
    CARDLISTER_DESKTOP: "1",
    CARDLISTER_DATA_DIR: dataDir,
    CARDLISTER_PORT: String(port),
    CARDLISTER_VERSION: app.getVersion(),
    CARDLISTER_EXIT_WITH_PARENT: "1",
    CARDLISTER_SESSION_TOKEN: sessionToken,
    ...tesseractEnv(log),
  };
  const frontendDir = resourceDir("frontend");
  if (fs.existsSync(path.join(frontendDir, "index.html"))) env.CARDLISTER_FRONTEND_DIR = frontendDir;
  log.line(`starting backend: ${command} ${args.join(" ")} port=${port} data=${dataDir}`);
  const child = spawn(command, args, {
    cwd,
    env,
    stdio: ["pipe", "pipe", "pipe"],
    windowsHide: true,
  });
  child.stdout.on("data", (chunk) => log.write(chunk));
  child.stderr.on("data", (chunk) => log.write(chunk));
  child.stdin.on("error", () => {});
  child.exited = new Promise((resolve) => {
    child.once("exit", (code, signal) => {
      log.line(`backend exited code=${code} signal=${signal}`);
      resolve({ code, signal });
    });
    child.once("error", (err) => {
      log.line(`backend failed to spawn: ${err.message}`);
      resolve({ code: null, signal: null, error: err });
    });
  });
  return { child, url: `http://127.0.0.1:${port}` };
}

async function waitForHealth(url, child) {
  const deadline = Date.now() + HEALTH_TIMEOUT_MS;
  let exit = null;
  child?.exited.then((result) => {
    exit = result;
  });
  while (Date.now() < deadline) {
    if (exit) {
      const reason = exit.error ? exit.error.message : `exit code ${exit.code ?? exit.signal}`;
      throw new Error(`The Card Lister engine stopped while starting (${reason}).`);
    }
    try {
      const res = await fetch(`${url}/api/health`, { signal: AbortSignal.timeout(2000) });
      if (res.ok) return;
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  throw new Error("The Card Lister engine did not start within 3 minutes.");
}

function stopBackend(child) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return Promise.resolve();
  if (isWindows) {
    execFile("taskkill", ["/pid", String(child.pid), "/T", "/F"], { windowsHide: true }, () => {});
  } else {
    child.kill("SIGTERM");
    setTimeout(() => {
      if (child.exitCode === null && child.signalCode === null) child.kill("SIGKILL");
    }, 8000).unref();
  }
  return child.exited;
}

module.exports = { startBackend, waitForHealth, stopBackend };
