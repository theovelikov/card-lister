from __future__ import annotations

import contextlib
import json
import os
import secrets
import threading
import time
from typing import Literal
from urllib.parse import urlencode

import httpx

from app.config import DATA_DIR, settings, stored_ebay_keys
from app.infrastructure.atomic_file import atomic_write_text

SITE_CONFIG_URL = "https://theovelikov.github.io/card-lister/config.json"
CONFIG_CACHE_PATH = DATA_DIR / "site_config.json"
CONFIG_MAX_AGE_SECONDS = 86400
CONFIG_TIMEOUT_SECONDS = 5.0
STATE_TTL_SECONDS = 1800
MAX_PENDING_STATES = 32

SignInMode = Literal["broker", "own_keys", "none"]

_config_lock = threading.Lock()
_state_lock = threading.Lock()
_pending_states: dict[str, float] = {}


def _https_url(value: object) -> str:
    if not isinstance(value, str):
        return ""
    url = value.strip().rstrip("/")
    return url if url.startswith("https://") else ""


def _read_cache() -> dict:
    try:
        data = json.loads(CONFIG_CACHE_PATH.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _fetch_site_config() -> str | None:
    try:
        resp = httpx.get(SITE_CONFIG_URL, timeout=CONFIG_TIMEOUT_SECONDS, follow_redirects=True)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return _https_url(data.get("ebay_broker_url"))


def broker_url() -> str:
    override = os.environ.get("CARDLISTER_EBAY_BROKER_URL", "").strip().rstrip("/")
    if override:
        return override
    with _config_lock:
        cached = _read_cache()
        cached_url = _https_url(cached.get("ebay_broker_url"))
        fetched_at = cached.get("fetched_at")
        if isinstance(fetched_at, (int, float)) and 0 <= time.time() - fetched_at < CONFIG_MAX_AGE_SECONDS:
            return cached_url
        fetched = _fetch_site_config()
        url = cached_url if fetched is None else fetched
        with contextlib.suppress(OSError):
            atomic_write_text(CONFIG_CACHE_PATH, json.dumps({"fetched_at": time.time(), "ebay_broker_url": url}))
        return url


def own_keys_configured() -> bool:
    stored = stored_ebay_keys()
    production = (
        (settings.ebay_client_id or stored.get("client_id"))
        and (settings.ebay_client_secret or stored.get("client_secret"))
        and (settings.ebay_ru_name or stored.get("ru_name"))
    )
    active = settings.active_client_id and settings.active_client_secret and settings.active_ru_name
    return bool(production or active)


def sign_in_mode() -> SignInMode:
    if own_keys_configured():
        return "own_keys"
    if broker_url():
        return "broker"
    return "none"


def _new_state() -> str:
    now = time.time()
    with _state_lock:
        for key, created in list(_pending_states.items()):
            if now - created > STATE_TTL_SECONDS:
                del _pending_states[key]
        while len(_pending_states) >= MAX_PENDING_STATES:
            del _pending_states[min(_pending_states, key=_pending_states.__getitem__)]
        state = secrets.token_urlsafe(24)
        _pending_states[state] = now
    return state


def consume_state(state: str) -> bool:
    with _state_lock:
        created = _pending_states.pop(state, None)
    return created is not None and time.time() - created <= STATE_TTL_SECONDS


def consume_latest_state() -> bool:
    now = time.time()
    with _state_lock:
        live = {key: created for key, created in _pending_states.items() if now - created <= STATE_TTL_SECONDS}
        if not live:
            _pending_states.clear()
            return False
        del _pending_states[max(live, key=live.__getitem__)]
    return True


def login_url(port: int) -> str:
    return f"{broker_url()}/ebay/login?{urlencode({'port': port, 'state': _new_state()})}"
