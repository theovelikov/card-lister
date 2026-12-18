"""dev_server.RespawningReload: a worker that dies on its own comes back,
unless it died while booting (restarting that one would just loop)."""

import pytest
from uvicorn.supervisors.basereload import BaseReload
from uvicorn.supervisors.watchfilesreload import WatchFilesReload

import dev_server
from dev_server import MIN_UPTIME_SECONDS, RespawningReload


class _Worker:
    exitcode = -15

    def __init__(self) -> None:
        self.alive = True

    def is_alive(self) -> bool:
        return self.alive


class _Clock:
    now = 0.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def reloader(monkeypatch):
    """A reloader with no real processes or file watcher: `spawned` lists every
    worker it started, `clock.now` is the time it sees."""
    spawned: list[_Worker] = []

    def spawn(self) -> None:
        self.process = _Worker()
        spawned.append(self.process)

    clock = _Clock()
    monkeypatch.setattr(BaseReload, "startup", spawn)
    monkeypatch.setattr(BaseReload, "restart", spawn)
    monkeypatch.setattr(WatchFilesReload, "should_restart", lambda self: None)
    monkeypatch.setattr(dev_server, "time", clock)

    instance = RespawningReload.__new__(RespawningReload)
    instance.spawned = spawned
    instance.clock = clock
    instance.startup()
    return instance


def test_worker_that_died_after_running_is_restarted(reloader):
    reloader.clock.now = MIN_UPTIME_SECONDS + 5
    reloader.should_restart()  # seen alive
    reloader.spawned[0].alive = False

    reloader.clock.now += 5
    reloader.should_restart()

    assert len(reloader.spawned) == 2


def test_worker_that_died_while_booting_waits_for_a_file_change(reloader):
    reloader.spawned[0].alive = False

    # Long after the boot failure, still no restart: the uptime that counts is
    # how long the worker lived, not how long ago it was started.
    for _ in range(3):
        reloader.clock.now += MIN_UPTIME_SECONDS
        reloader.should_restart()

    assert len(reloader.spawned) == 1
