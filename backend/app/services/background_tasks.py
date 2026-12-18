"""Lifecycle ownership for long-running application tasks."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

logger = logging.getLogger(__name__)


async def event_loop_watchdog(interval_seconds: float = 0.5, warn_after_seconds: float = 0.5) -> None:
    """Log whenever synchronous work prevents the request loop from running."""
    loop = asyncio.get_running_loop()
    expected = loop.time() + interval_seconds
    while True:
        await asyncio.sleep(interval_seconds)
        now = loop.time()
        lag = now - expected
        if lag >= warn_after_seconds:
            logger.warning("Event loop stalled for %.3fs", lag)
        expected = now + interval_seconds


class BackgroundTaskSupervisor:
    """Start named tasks and deterministically await them during shutdown."""

    def __init__(self) -> None:
        self._tasks: list[asyncio.Task[Any]] = []

    def start(self, name: str, coroutine: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        task = asyncio.create_task(coroutine, name=name)
        task.add_done_callback(self._log_failure)
        self._tasks.append(task)
        return task

    async def shutdown(self) -> None:
        """Cancel unfinished tasks and wait until every task has settled."""
        for task in self._tasks:
            if not task.done():
                task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    @staticmethod
    def _log_failure(task: asyncio.Task[Any]) -> None:
        if task.cancelled():
            return
        try:
            error = task.exception()
        except asyncio.CancelledError:
            return
        if error is not None:
            logger.error("Background task %s stopped unexpectedly", task.get_name(), exc_info=error)
