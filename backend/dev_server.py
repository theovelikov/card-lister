"""Dev server: `uvicorn --reload` that also brings a dead worker back.

Run from backend/ (start.sh does): `python dev_server.py`.

uvicorn's reloader only starts a new worker when a file changes. If the worker
exits for any other reason, the reloader keeps port 8000 open with nobody
behind it, so every request hangs until someone edits a file. That is how the
Orders tab sat on "Refreshing" for a day (2026-10-12).
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import uvicorn
from uvicorn.supervisors.watchfilesreload import WatchFilesReload

logger = logging.getLogger("uvicorn.error")

# A worker that dies this soon after starting is failing to boot (a bad edit),
# and starting it again would only loop. Wait for the next file change instead.
MIN_UPTIME_SECONDS = 60


class RespawningReload(WatchFilesReload):
    """WatchFilesReload that restarts a worker that exited on its own."""

    def startup(self) -> None:
        super().startup()
        self._worker_started = self._worker_last_alive = time.monotonic()

    def restart(self) -> None:
        super().restart()
        self._worker_started = self._worker_last_alive = time.monotonic()

    def should_restart(self) -> list[Path] | None:
        # Returns every few seconds even with no file change (watch timeout).
        changes = super().should_restart()
        if changes:
            return changes
        if self.process.is_alive():
            self._worker_last_alive = time.monotonic()
        elif self._worker_last_alive - self._worker_started >= MIN_UPTIME_SECONDS:
            logger.warning(
                "Worker exited on its own (exit code %s). Starting a new one...",
                self.process.exitcode,
            )
            self.restart()
        return changes


def main() -> None:
    config = uvicorn.Config(
        "app.main:app",
        port=8000,
        reload=True,
        reload_dirs=["app"],
        # Without it a reload waits forever for in-flight requests (e.g. a 90s
        # identify) and the server accepts nothing until they drain.
        timeout_graceful_shutdown=5,
    )
    server = uvicorn.Server(config)
    sock = config.bind_socket()
    RespawningReload(config, target=server.run, sockets=[sock]).run()


if __name__ == "__main__":
    main()
