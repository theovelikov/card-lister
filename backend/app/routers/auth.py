"""eBay OAuth authentication endpoints."""

from __future__ import annotations

import asyncio
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from app.config import DESKTOP, save_ebay_mode, settings
from app.services import ebay_broker
from app.services.ebay_account import (
    clear_policies,
    get_policies,
    refresh_policies,
)
from app.services.ebay_auth import (
    disconnect,
    exchange_code_for_tokens,
    exchange_code_via_broker,
    get_auth_status,
    get_authorization_url,
    save_manual_tokens,
)


class SetModeRequest(BaseModel):
    use_sandbox: bool


class SetTokensRequest(BaseModel):
    access_token: str


class ExchangeCodeRequest(BaseModel):
    code: str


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
    return {"auth_url": get_authorization_url()}


@router.get("/ebay/callback")
async def ebay_callback(request: Request, code: str = Query(..., description="Authorization code from eBay")):
    """Handle the eBay OAuth callback, exchange code for tokens."""
    try:
        await exchange_code_for_tokens(code)
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return RedirectResponse(url=f"{_frontend_url(request)}/settings?ebay_connected=true")


@router.get("/ebay/broker-callback")
async def ebay_broker_callback(request: Request, state: str = "", code: str = "", error: str = ""):
    settings_url = f"{_frontend_url(request)}/settings/ebay"
    if not ebay_broker.consume_state(state):
        message = "That eBay sign-in link expired or didn't come from Card Lister. Please try again."
        return RedirectResponse(url=f"{settings_url}?{urlencode({'ebay_error': message})}", status_code=302)
    if error or not code:
        message = "eBay sign-in was cancelled."
        return RedirectResponse(url=f"{settings_url}?{urlencode({'ebay_error': message})}", status_code=302)
    try:
        await exchange_code_via_broker(code)
    except RuntimeError as exc:
        return RedirectResponse(url=f"{settings_url}?{urlencode({'ebay_error': str(exc)})}", status_code=302)
    return RedirectResponse(url=f"{settings_url}?ebay_connected=true", status_code=302)


@router.post("/ebay/exchange-code")
async def ebay_exchange_code(body: ExchangeCodeRequest):
    """Exchange a manually-entered authorization code for tokens."""
    code = body.code.strip()
    if not code:
        raise HTTPException(status_code=400, detail="Authorization code is required")
    try:
        if await asyncio.to_thread(ebay_broker.sign_in_mode) == "broker":
            if not ebay_broker.consume_latest_state():
                raise HTTPException(
                    status_code=400,
                    detail="Start the eBay sign-in from Card Lister first, then paste the code eBay shows you.",
                )
            await exchange_code_via_broker(code)
        else:
            await exchange_code_for_tokens(code)
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return get_auth_status()


@router.get("/ebay/status")
def ebay_status():
    """Return the current eBay connection status."""
    return get_auth_status()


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
