from __future__ import annotations

import os
import secrets
import threading
import time
from typing import Literal
from urllib.parse import urlencode

from app.config import settings, stored_ebay_keys

PINNED_BROKER_URL = ""
STATE_TTL_SECONDS = 1800
MAX_PENDING_STATES = 32

SignInMode = Literal["broker", "own_keys", "none"]

_state_lock = threading.Lock()
_pending_states: dict[str, float] = {}


def broker_url() -> str:
    override = os.environ.get("CARDLISTER_EBAY_BROKER_URL", "").strip().rstrip("/")
    return override or PINNED_BROKER_URL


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


def new_state() -> str:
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
    if not state:
        return False
    with _state_lock:
        created = _pending_states.pop(state, None)
    return created is not None and time.time() - created <= STATE_TTL_SECONDS


def login_url(port: int) -> str:
    return f"{broker_url()}/ebay/login?{urlencode({'port': port, 'state': new_state()})}"
