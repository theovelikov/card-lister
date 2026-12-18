const { execFile } = require("node:child_process");

const STOP_GRACE_MS = 12000;

function forceKill(child) {
  if (process.platform === "win32") {
    execFile("taskkill", ["/pid", String(child.pid), "/T", "/F"], { windowsHide: true }, () => {});
  } else {
    child.kill("SIGKILL");
  }
}

function isRunning(child) {
  return child.exitCode === null && child.signalCode === null;
}

function stopBackend(child, { graceMs = STOP_GRACE_MS, kill = forceKill, platform = process.platform } = {}) {
  if (!child || !isRunning(child)) return Promise.resolve();
  if (platform === "win32") {
    child.stdin.end();
  } else {
    child.kill("SIGTERM");
  }
  const timer = setTimeout(() => {
    if (isRunning(child)) kill(child);
  }, graceMs);
  return child.exited.finally(() => clearTimeout(timer));
}

module.exports = { stopBackend };
