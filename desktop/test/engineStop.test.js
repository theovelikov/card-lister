const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { test } = require("node:test");
const { stopBackend } = require("../src/engineStop");

function fakeChild({ exitOn }) {
  const child = new EventEmitter();
  child.pid = 4242;
  child.exitCode = null;
  child.signalCode = null;
  child.signals = [];
  child.stdinEnded = false;
  let finish;
  child.exited = new Promise((resolve) => {
    finish = resolve;
  });
  const exit = (code, signal) => {
    child.exitCode = code;
    child.signalCode = signal;
    finish({ code, signal });
  };
  child.exit = exit;
  child.stdin = {
    end: () => {
      child.stdinEnded = true;
      if (exitOn === "stdin") setImmediate(() => exit(0, null));
    },
  };
  child.kill = (signal) => {
    child.signals.push(signal);
    if (exitOn === signal) setImmediate(() => exit(null, signal));
  };
  return child;
}

test("on Windows the engine is asked to stop through stdin and is not force-killed", async () => {
  const child = fakeChild({ exitOn: "stdin" });
  const killed = [];
  await stopBackend(child, { platform: "win32", graceMs: 1000, kill: (c) => killed.push(c.pid) });
  assert.equal(child.stdinEnded, true);
  assert.deepEqual(child.signals, []);
  assert.deepEqual(killed, []);
});

test("an engine that ignores the stop request is force-killed after the grace period", async () => {
  const child = fakeChild({ exitOn: null });
  const killed = [];
  const stopped = stopBackend(child, {
    platform: "win32",
    graceMs: 20,
    kill: (c) => {
      killed.push(c.pid);
      c.exit(1, null);
    },
  });
  await stopped;
  assert.deepEqual(killed, [4242]);
});

test("on Mac and Linux the engine gets SIGTERM first", async () => {
  const child = fakeChild({ exitOn: "SIGTERM" });
  const killed = [];
  await stopBackend(child, { platform: "darwin", graceMs: 1000, kill: (c) => killed.push(c.pid) });
  assert.deepEqual(child.signals, ["SIGTERM"]);
  assert.equal(child.stdinEnded, false);
  assert.deepEqual(killed, []);
});

test("an engine that already exited is left alone", async () => {
  const child = fakeChild({ exitOn: null });
  child.exitCode = 0;
  await stopBackend(child, { platform: "win32", kill: () => assert.fail("must not kill") });
  assert.equal(child.stdinEnded, false);
});
