"""PSA's cert scans read off psacard.com cert pages.

The PSA Public API is closed to us (403, approved customers only), but the
public page ``https://www.psacard.com/cert/{cert}/psa`` lists the same scans.
The site sits behind Cloudflare: plain HTTP gets a 403, and headless Chrome is
turned away only for the ``HeadlessChrome`` token in its user agent. With the
normal Chrome user agent (client-hint brands and ``navigator.webdriver`` already
match a real Chrome) it clears the challenge by itself and keeps the
``cf_clearance`` cookie in its profile. So lookups drive a headless Chrome on a
persistent profile over raw CDP (Playwright's ``connect_over_cdp`` breaks on
this Chrome). It keeps one tab parked on psacard.com/cert, and each lookup is an
in-page same-origin fetch of the cert page, one at a time and 8-12 s apart.
Chrome is launched on the first lookup (or attached to, when one already answers
on the debugging port, as after a dev reload); a failure to launch, attach or
clear the challenge pauses lookups for ten minutes.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import plistlib
import random
import re
import time
from pathlib import Path
from typing import Any

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import WebSocketException

from app.config import settings

logger = logging.getLogger(__name__)

CHROME_BIN = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
PROFILE_DIR = Path.home() / ".chrome-psa"
CDP_PORT = 9230
CERT_HOME = "https://www.psacard.com/cert"
MIN_INTERVAL_S = 8.0
JITTER_S = 4.0
LAUNCH_TIMEOUT_S = 20.0
CHALLENGE_TIMEOUT_S = 45.0
CDP_TIMEOUT_S = 30.0
COOLDOWN_S = 600.0
_ORIGINAL_PATH_RE = re.compile(r'\\?"originalPath\\?":\\?"(https://[^"\\]+)')
_CHALLENGE_MARKERS = ("Just a moment", "challenge-platform")


class CdpError(Exception):
    """A CDP command answered with an error, or its page script threw."""


class _BrowserUnavailable(Exception):
    """Chrome could not be launched or attached to, or its tab kept failing the challenge."""


_BROWSER_ERRORS = (OSError, TimeoutError, httpx.HTTPError, WebSocketException, CdpError, _BrowserUnavailable)


class _Cdp:
    """One CDP websocket to a page target: send a command, await its reply, skip events."""

    def __init__(self, ws: ClientConnection) -> None:
        self.ws = ws
        self._next_id = 0

    async def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._next_id += 1
        msg_id = self._next_id
        await self.ws.send(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
        async with asyncio.timeout(CDP_TIMEOUT_S):
            while (reply := json.loads(await self.ws.recv())).get("id") != msg_id:
                pass
        if "error" in reply:
            raise CdpError(f"{method}: {reply['error']}")
        return reply.get("result", {})

    async def evaluate(self, expression: str) -> Any:
        """The value of a page expression, awaiting it when it is a promise."""
        result = await self.call(
            "Runtime.evaluate", {"expression": expression, "awaitPromise": True, "returnByValue": True}
        )
        if "exceptionDetails" in result:
            raise CdpError(f"page script failed: {result['exceptionDetails'].get('text')}")
        return result.get("result", {}).get("value")


_lock = asyncio.Lock()
_cdp: _Cdp | None = None
# The Chrome this process launched (None when attached to one left running).
_chrome: asyncio.subprocess.Process | None = None
_last_done: float = 0.0
_cooldown_until: float = 0.0


def parse_cert_page(status: int, html: str) -> list[str] | None:
    """Full-resolution scan URLs from a cert page, front first; ``[]`` when PSA has none.

    Scans come from the page's embedded ``originalPath`` values, in page order
    (front, then back). A 404 (unknown cert) or a cert page with no scans is
    ``[]``. None for anything else: a refusal, a Cloudflare challenge, a page
    that isn't a cert page."""
    if status == 404:
        return []
    if status != 200:
        return None
    urls = list(dict.fromkeys(_ORIGINAL_PATH_RE.findall(html)))
    if urls:
        return urls
    return [] if "Item Grade" in html else None


def available() -> bool:
    """Can a cert page be read right now (enabled, Chrome installed, not cooling down)?"""
    return lookups_enabled() and CHROME_BIN.exists() and time.monotonic() >= _cooldown_until


def lookups_enabled() -> bool:
    if settings.psa_web_lookups is not None:
        return settings.psa_web_lookups
    from app.services.dev_mode import is_enabled

    return is_enabled()


async def cert_image_urls(cert: str) -> list[str] | None:
    """PSA's scan URLs for ``cert`` off its psacard.com cert page; ``[]`` when PSA has none.

    None when unknown right now: lookups off or cooling down, Chrome unreachable,
    a challenge that won't clear, or an unexpected page."""
    global _last_done
    if not cert.isdigit() or not available():
        return None
    async with _lock:
        if not available():
            return None
        await _pace()
        try:
            return await _lookup(cert)
        except _BROWSER_ERRORS as exc:
            logger.warning("psacard.com cert %s lookup failed: %s", cert, exc or type(exc).__name__)
            await _disconnect()
            return None
        finally:
            _last_done = time.monotonic()


async def shutdown() -> None:
    """Drop the CDP connection but leave Chrome running: a dev reload re-attaches
    to it (already past Cloudflare) instead of relaunching it.
    Chrome still exits with the server on Ctrl-C (same process group)."""
    await _disconnect()


async def _pace() -> None:
    """Wait until 8-12 s after the previous lookup ended (a fixed interval is itself a bot tell)."""
    wait = _last_done + MIN_INTERVAL_S + random.uniform(0, JITTER_S) - time.monotonic()
    if wait > 0:
        await asyncio.sleep(wait)


async def _lookup(cert: str) -> list[str] | None:
    """Fetch and parse one cert page; a challenge re-opens the cert home and retries once."""
    try:
        cdp = await _ensure_page()
    except _BROWSER_ERRORS as exc:
        _start_cooldown(f"could not open psacard.com in Chrome: {exc or type(exc).__name__}")
        await _disconnect()
        return None
    status, html = await _fetch(cdp, cert)
    urls = parse_cert_page(status, html)
    if urls is None and _looks_challenged(status, html):
        if not await _open_cert_home(cdp):
            _start_cooldown("the Cloudflare challenge did not clear")
            await _disconnect()
            return None
        status, html = await _fetch(cdp, cert)
        urls = parse_cert_page(status, html)
    if urls is None:
        logger.warning("psacard.com cert %s: unexpected page (%s) %s", cert, status, html[:200])
    return urls


async def _fetch(cdp: _Cdp, cert: str) -> tuple[int, str]:
    value = await cdp.evaluate(f"fetch('/cert/{cert}/psa').then(async r => [r.status, await r.text()])")
    if not (isinstance(value, list) and len(value) == 2):
        raise CdpError(f"unexpected fetch result {str(value)[:120]}")
    return int(value[0]), str(value[1])


def _looks_challenged(status: int, html: str) -> bool:
    return status in (403, 429, 503) or any(m in html for m in _CHALLENGE_MARKERS)


def _start_cooldown(reason: str) -> None:
    global _cooldown_until
    _cooldown_until = time.monotonic() + COOLDOWN_S
    logger.warning("psacard.com lookups paused for %.0f s: %s", COOLDOWN_S, reason)


async def _ensure_page() -> _Cdp:
    """The CDP session on Chrome's one tab, parked on psacard.com: attach to a Chrome
    already on the debugging port, else launch one."""
    global _cdp
    if _cdp is not None:
        return _cdp
    if not await _port_up():
        await _launch()
    target = await _page_target()
    cdp = _Cdp(await connect(target["webSocketDebuggerUrl"], max_size=50_000_000))
    _cdp = cdp
    if not str(target.get("url", "")).startswith("https://www.psacard.com/") and not await _open_cert_home(cdp):
        raise _BrowserUnavailable("the Cloudflare challenge did not clear")
    return cdp


async def _port_up() -> bool:
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            return (await client.get(f"http://127.0.0.1:{CDP_PORT}/json/version")).status_code == 200
    except httpx.HTTPError:
        return False


async def _launch() -> None:
    """Start a headless Chrome on the PSA profile and wait for its debugging port."""
    global _chrome
    logger.info("Launching Chrome for psacard.com cert lookups (profile %s, port %d)", PROFILE_DIR, CDP_PORT)
    _chrome = await asyncio.create_subprocess_exec(
        str(CHROME_BIN),
        "--headless=new",
        f"--user-agent={_desktop_user_agent()}",
        f"--user-data-dir={PROFILE_DIR}",
        f"--remote-debugging-port={CDP_PORT}",
        "--no-first-run",
        "--no-default-browser-check",
        "--window-size=1280,900",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    deadline = time.monotonic() + LAUNCH_TIMEOUT_S
    while not await _port_up():
        if _chrome.returncode is not None or time.monotonic() > deadline:
            raise _BrowserUnavailable(f"Chrome did not open port {CDP_PORT}")
        await asyncio.sleep(0.25)


async def _page_target() -> dict[str, Any]:
    """Chrome's page target, preferring one already on psacard.com."""
    deadline = time.monotonic() + LAUNCH_TIMEOUT_S
    async with httpx.AsyncClient(timeout=5.0) as client:
        while True:
            targets = (await client.get(f"http://127.0.0.1:{CDP_PORT}/json")).json()
            pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
            if pages:
                on_psa = [t for t in pages if str(t.get("url", "")).startswith("https://www.psacard.com/")]
                return (on_psa or pages)[0]
            if time.monotonic() > deadline:
                raise _BrowserUnavailable("Chrome has no page target")
            await asyncio.sleep(0.25)


def _desktop_user_agent() -> str:
    """The user agent a headed Chrome of the installed version sends, read off the
    app's Info.plist so it keeps matching the client hints after Chrome auto-updates."""
    with (CHROME_BIN.parents[1] / "Info.plist").open("rb") as f:
        major = plistlib.load(f)["CFBundleShortVersionString"].split(".")[0]
    return (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    )


async def _open_cert_home(cdp: _Cdp) -> bool:
    """Navigate the tab to the cert home and wait (up to 45 s) for Cloudflare to let it through."""
    await cdp.call("Page.navigate", {"url": CERT_HOME})
    deadline = time.monotonic() + CHALLENGE_TIMEOUT_S
    while time.monotonic() < deadline:
        await asyncio.sleep(1.0)
        try:
            href, title, ready = await cdp.evaluate("[location.href, document.title, document.readyState]")
        except (CdpError, TypeError, ValueError):
            continue
        if str(href).startswith(CERT_HOME) and ready == "complete" and "Just a moment" not in str(title):
            return True
    return False


async def _disconnect() -> None:
    """Drop the CDP session so the next lookup re-attaches (or relaunches a dead Chrome)."""
    global _cdp, _chrome
    cdp, _cdp = _cdp, None
    if cdp is not None:
        with contextlib.suppress(OSError, WebSocketException):
            await cdp.ws.close()
    if _chrome is not None and _chrome.returncode is not None:
        _chrome = None
