"""Tests for application background-task lifecycle ownership."""

import asyncio

from app.services.background_tasks import BackgroundTaskSupervisor, event_loop_watchdog


async def test_failed_task_is_logged_and_does_not_block_other_cleanup(caplog):
    supervisor = BackgroundTaskSupervisor()
    cleaned_up = asyncio.Event()

    async def failing_ticker():
        raise RuntimeError("ticker failed")

    async def healthy_ticker():
        try:
            await asyncio.Event().wait()
        finally:
            cleaned_up.set()

    failed = supervisor.start("failed-ticker", failing_ticker())
    healthy = supervisor.start("healthy-ticker", healthy_ticker())
    await asyncio.sleep(0)
    await supervisor.shutdown()

    assert isinstance(failed.exception(), RuntimeError)
    assert healthy.cancelled()
    assert cleaned_up.is_set()
    assert "Background task failed-ticker stopped unexpectedly" in caplog.text


async def test_event_loop_watchdog_reports_stalls(caplog):
    task = asyncio.create_task(event_loop_watchdog(interval_seconds=0.01, warn_after_seconds=0.01))
    await asyncio.sleep(0.02)
    # Deliberately reproduce the failure mode: synchronous work on the loop.
    import time

    time.sleep(0.04)
    await asyncio.sleep(0.02)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    assert "Event loop stalled" in caplog.text
