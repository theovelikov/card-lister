"""eBay OAuth authentication endpoints."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from urllib.parse import unquote, urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from app.config import DESKTOP, save_ebay_mode, settings
from app.services import ebay_broker
from app.services.ebay_account import (
    clear_policies,
    create_default_location,
    get_policies,
    refresh_policies,
)
from app.services.ebay_auth import (
    EbaySignInRequired,
    check_auth_status,
    disconnect,
    exchange_code_for_tokens,
    exchange_code_via_broker,
    get_auth_status,
    get_authorization_url,
    sandbox_allowed,
    save_manual_tokens,
)
from app.services.listing_location import ListingSetupError


class SetModeRequest(BaseModel):
    use_sandbox: bool


class SetTokensRequest(BaseModel):
    access_token: str


class DefaultLocationRequest(BaseModel):
    item_location: str = ""
    item_postal_code: str = ""


class ExchangeCodeRequest(BaseModel):
    code: str
    state: str = ""


router = APIRouter(prefix="/api/auth", tags=["auth"])


def _local_port(request: Request) -> int:
    server = request.scope.get("server")
    if server and server[1]:
        return int(server[1])
    return request.url.port or 80


def _frontend_url(request: Request) -> str:
    if DESKTOP:
        return str(request.base_url).rstrip("/")
    if settings.cors_origins:
        return settings.cors_origins[0]
    return "http://localhost:5173"


SANDBOX_UNAVAILABLE = "eBay's Sandbox test site is only available in Developer mode."
STATE_ERROR = "That eBay sign-in link expired or didn't come from Card Lister. Please try again."
PASTE_STATE_ERROR = (
    "Start the eBay sign-in from Card Lister, approve it on eBay, then paste the whole address your browser shows "
    "afterwards (it contains code= and state=)."
)


def _pasted_code_and_state(text: str, state: str) -> tuple[str, str]:
    if "code=" not in text:
        return text, state
    params: dict[str, str] = {}
    for pair in text.split("?", 1)[-1].split("&"):
        key, _, value = pair.partition("=")
        params.setdefault(key.strip(), value.strip())
    return params.get("code", ""), unquote(params.get("state", "")) or state


@router.get("/ebay/login")
def ebay_login(request: Request):
    """Return the eBay OAuth authorization URL."""
    if ebay_broker.sign_in_mode() == "broker":
        return {"auth_url": ebay_broker.login_url(_local_port(request))}
    if not settings.active_client_id or not settings.active_ru_name:
        raise HTTPException(
            status_code=400,
            detail="eBay client_id and ru_name must be configured",
        )
    return {"auth_url": get_authorization_url(ebay_broker.new_state())}


async def _finish_sign_in(
    request: Request, state: str, code: str, error: str, exchange: Callable[[str], Awaitable[object]]
) -> RedirectResponse:
    settings_url = f"{_frontend_url(request)}/settings/ebay"
    if not ebay_broker.consume_state(state):
        return RedirectResponse(url=f"{settings_url}?{urlencode({'ebay_error': STATE_ERROR})}", status_code=302)
    if error or not code:
        message = "eBay sign-in was cancelled."
        return RedirectResponse(url=f"{settings_url}?{urlencode({'ebay_error': message})}", status_code=302)
    try:
        await exchange(code)
    except RuntimeError as exc:
        return RedirectResponse(url=f"{settings_url}?{urlencode({'ebay_error': str(exc)})}", status_code=302)
    return RedirectResponse(url=f"{settings_url}?ebay_connected=true", status_code=302)


@router.get("/ebay/callback")
async def ebay_callback(request: Request, state: str = "", code: str = "", error: str = ""):
    """Handle the eBay OAuth callback, exchange code for tokens."""
    return await _finish_sign_in(request, state, code, error, exchange_code_for_tokens)


@router.get("/ebay/broker-callback")
async def ebay_broker_callback(request: Request, state: str = "", code: str = "", error: str = ""):
    return await _finish_sign_in(request, state, code, error, exchange_code_via_broker)


@router.post("/ebay/exchange-code")
async def ebay_exchange_code(body: ExchangeCodeRequest):
    """Exchange a manually-entered authorization code for tokens."""
    code, state = _pasted_code_and_state(body.code.strip(), body.state.strip())
    if not code:
        raise HTTPException(status_code=400, detail="Authorization code is required")
    if not ebay_broker.consume_state(state):
        raise HTTPException(status_code=400, detail=PASTE_STATE_ERROR)
    try:
        if await asyncio.to_thread(ebay_broker.sign_in_mode) == "broker":
            await exchange_code_via_broker(code)
        else:
            await exchange_code_for_tokens(code)
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return get_auth_status()


@router.get("/ebay/status")
async def ebay_status():
    """Return the current eBay connection status."""
    return await check_auth_status()


@router.post("/ebay/disconnect")
def ebay_disconnect():
    """Disconnect the eBay account by removing stored tokens."""
    disconnect()
    clear_policies()
    return {"status": "disconnected"}


@router.post("/ebay/set-tokens")
def ebay_set_tokens(body: SetTokensRequest):
    """Save tokens obtained manually from the eBay Developer Portal."""
    if not body.access_token.strip():
        raise HTTPException(status_code=400, detail="Access token is required")
    save_manual_tokens(access_token=body.access_token.strip())
    return get_auth_status()


@router.post("/ebay/set-mode")
def ebay_set_mode(body: SetModeRequest):
    """Switch between eBay sandbox and production environments."""
    if body.use_sandbox and not sandbox_allowed():
        raise HTTPException(status_code=400, detail=SANDBOX_UNAVAILABLE)
    settings.ebay_use_sandbox = body.use_sandbox
    save_ebay_mode(body.use_sandbox)
    return get_auth_status()


@router.get("/ebay/policies")
async def ebay_policies():
    """Return cached business policies, or empty if none fetched yet."""
    status = get_auth_status()
    if not status["connected"]:
        raise HTTPException(status_code=401, detail="Not connected to eBay")

    cached = await get_policies()
    if cached is None:
        try:
            cached = await refresh_policies()
        except RuntimeError as e:
            raise HTTPException(status_code=502, detail=str(e))

    return cached


@router.post("/ebay/policies/refresh")
async def ebay_policies_refresh():
    """Re-fetch business policies from eBay and persist them."""
    status = get_auth_status()
    if not status["connected"]:
        raise HTTPException(status_code=401, detail="Not connected to eBay")

    try:
        data = await refresh_policies()
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))

    return data


@router.post("/ebay/locations/default")
async def ebay_create_default_location(body: DefaultLocationRequest):
    try:
        return await create_default_location(body.item_location, body.item_postal_code)
    except ListingSetupError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except EbaySignInRequired:
        raise
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))
