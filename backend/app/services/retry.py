"""Shared retry helpers for HTTP calls against flaky upstream APIs.

Call sites keep their domain logic (response parsing, error mapping); these
helpers only own the attempt/backoff loop. Backoff is linear — attempt N
sleeps ``base_delay * N`` — matching the pre-existing behavior of every
migrated call site.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

import httpx

logger = logging.getLogger(__name__)

DEFAULT_ATTEMPTS = 3
DEFAULT_BASE_DELAY = 1.0


def _server_error(status_code: int) -> bool:
    return status_code >= 500


async def request_with_retries(
    send: Callable[[], Awaitable[httpx.Response]],
    *,
    attempts: int = DEFAULT_ATTEMPTS,
    base_delay: float = DEFAULT_BASE_DELAY,
    retry_status: Callable[[int], bool] = _server_error,
    retry_response: Callable[[httpx.Response], bool] | None = None,
    retry_exceptions: tuple[type[Exception], ...] = (httpx.HTTPError,),
    label: str = "request",
) -> httpx.Response:
    """Send an async HTTP request, retrying on retryable statuses/exceptions.

    Returns the last response (even if its status is still retryable after the
    final attempt) so callers apply their own error mapping. Re-raises the last
    exception if every attempt raised. ``retry_response`` (full-response
    predicate, e.g. to inspect error bodies) takes precedence over
    ``retry_status`` when provided.
    """
    last_exc: Exception | None = None
    resp: httpx.Response | None = None
    for attempt in range(attempts):
        if attempt > 0:
            await asyncio.sleep(base_delay * attempt)
        try:
            resp = await send()
        except retry_exceptions as exc:
            last_exc = exc
            logger.warning("%s failed (attempt %d/%d): %s", label, attempt + 1, attempts, exc)
            continue
        should_retry = retry_response(resp) if retry_response is not None else retry_status(resp.status_code)
        if should_retry and attempt < attempts - 1:
            logger.warning("%s returned HTTP %s, retrying (%d/%d)", label, resp.status_code, attempt + 1, attempts)
            continue
        return resp
    if resp is not None:
        return resp
    raise last_exc  # type: ignore[misc]  # every attempt raised, last_exc is set


async def acall_with_retries(
    fn: Callable[[], Awaitable],
    *,
    attempts: int = DEFAULT_ATTEMPTS,
    base_delay: float = DEFAULT_BASE_DELAY,
    retry_exceptions: tuple[type[Exception], ...] = (Exception,),
    label: str = "request",
):
    """Async exception-only retry for calls that don't expose an HTTP response."""
    last_exc: Exception | None = None
    for attempt in range(attempts):
        if attempt > 0:
            await asyncio.sleep(base_delay * attempt)
        try:
            return await fn()
        except retry_exceptions as exc:
            last_exc = exc
            logger.warning("%s failed (attempt %d/%d): %s", label, attempt + 1, attempts, exc)
    raise last_exc  # type: ignore[misc]


def call_with_retries(
    fn: Callable[[], object],
    *,
    attempts: int = DEFAULT_ATTEMPTS,
    base_delay: float = DEFAULT_BASE_DELAY,
    retry_exceptions: tuple[type[Exception], ...] = (Exception,),
    label: str = "request",
):
    """Sync twin of request_with_retries for exception-only retry loops."""
    last_exc: Exception | None = None
    for attempt in range(attempts):
        if attempt > 0:
            time.sleep(base_delay * attempt)
        try:
            return fn()
        except retry_exceptions as exc:
            last_exc = exc
            logger.warning("%s failed (attempt %d/%d): %s", label, attempt + 1, attempts, exc)
    raise last_exc  # type: ignore[misc]
