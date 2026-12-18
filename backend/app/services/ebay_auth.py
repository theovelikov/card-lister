"""
eBay OAuth2 Authorization Code Grant flow for user-level API access.

Handles consent URL generation, token exchange, refresh, and persistence.
Tokens are stored as JSON files per environment (sandbox / production).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote, urlencode

import httpx

from app.config import DATA_DIR, save_ebay_mode, settings
from app.services import dev_mode, ebay_broker
from app.services.cache_store import JsonCacheFile

logger = logging.getLogger(__name__)

SANDBOX_AUTH_URL = "https://auth.sandbox.ebay.com/oauth2/authorize"
PROD_AUTH_URL = "https://auth.ebay.com/oauth2/authorize"
SANDBOX_TOKEN_URL = "https://api.sandbox.ebay.com/identity/v1/oauth2/token"
PROD_TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"

TOKEN_LIFETIME_SECONDS = 86400

SCOPES = [
    "https://api.ebay.com/oauth/api_scope",
    "https://api.ebay.com/oauth/api_scope/sell.inventory",
    "https://api.ebay.com/oauth/api_scope/sell.fulfillment",
    "https://api.ebay.com/oauth/api_scope/sell.account",
    # Performance analytics suite — added after the original four.  Existing
    # refresh tokens were minted WITHOUT these, so the user must re-run the
    # consent flow once (a plain token refresh will NOT grant new scopes).
    "https://api.ebay.com/oauth/api_scope/sell.analytics.readonly",  # traffic report
    "https://api.ebay.com/oauth/api_scope/sell.marketing",  # send offer to watchers
    "https://api.ebay.com/oauth/api_scope/sell.finances",  # fees / net proceeds
]

LOGISTICS_SCOPE = "https://api.ebay.com/oauth/api_scope/sell.logistics"

NOT_CONNECTED = "Not connected to eBay. Connect your account in Settings → eBay Account."
SIGN_IN_AGAIN = "Your eBay sign-in has expired or was revoked. Sign in to eBay again in Settings → eBay Account."


class EbaySignInRequired(RuntimeError):
    pass


def requested_scopes() -> list[str]:
    if dev_mode.is_enabled():
        return [*SCOPES, LOGISTICS_SCOPE]
    return list(SCOPES)


def sandbox_allowed() -> bool:
    return dev_mode.is_enabled() or bool(settings.ebay_sandbox_client_id)


def leave_unusable_sandbox() -> None:
    if settings.ebay_use_sandbox and not sandbox_allowed():
        settings.ebay_use_sandbox = False
        save_ebay_mode(False)


def _token_file() -> Path:
    env = "sandbox" if settings.ebay_use_sandbox else "production"
    return DATA_DIR / f"ebay_tokens_{env}.json"


@dataclass
class EbayTokens:
    access_token: str
    refresh_token: str
    expires_at: float
    username: str = ""
    token_lifetime: int = 0
    refresh_token_expires_at: float = 0
    broker: bool = False
    broker_url: str = ""
    reauth_required: bool = False

    @property
    def is_expired(self) -> bool:
        return time.time() >= self.expires_at - 60

    def to_dict(self) -> dict:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "username": self.username,
            "token_lifetime": self.token_lifetime,
            "refresh_token_expires_at": self.refresh_token_expires_at,
            "broker": self.broker,
            "broker_url": self.broker_url,
            "reauth_required": self.reauth_required,
        }

    @classmethod
    def from_dict(cls, data: dict) -> EbayTokens:
        return cls(
            access_token=data["access_token"],
            refresh_token=data["refresh_token"],
            expires_at=data["expires_at"],
            username=data.get("username", ""),
            token_lifetime=data.get("token_lifetime", 0),
            refresh_token_expires_at=data.get("refresh_token_expires_at", 0),
            broker=bool(data.get("broker", False)),
            broker_url=str(data.get("broker_url") or ""),
            reauth_required=bool(data.get("reauth_required", False)),
        )


def _auth_url_base() -> str:
    return SANDBOX_AUTH_URL if settings.ebay_use_sandbox else PROD_AUTH_URL


def _token_url() -> str:
    return SANDBOX_TOKEN_URL if settings.ebay_use_sandbox else PROD_TOKEN_URL


def _basic_auth_header() -> str:
    credentials = f"{settings.active_client_id}:{settings.active_client_secret}"
    encoded = base64.b64encode(credentials.encode()).decode()
    return f"Basic {encoded}"


def _token_cache() -> JsonCacheFile:
    return JsonCacheFile(_token_file(), indent=2)


def _save_tokens(tokens: EbayTokens) -> None:
    _token_cache().save(tokens.to_dict())


def _load_tokens() -> EbayTokens | None:
    data = _token_cache().load()
    if not isinstance(data, dict):
        return None
    try:
        tokens = EbayTokens.from_dict(data)
    except KeyError:
        return None
    if tokens.broker and (not tokens.broker_url or tokens.broker_url != ebay_broker.broker_url()):
        return None
    return tokens


def get_authorization_url(state: str) -> str:
    """Build the eBay OAuth consent URL for the user to authorize."""
    params = {
        "client_id": settings.active_client_id,
        "response_type": "code",
        "redirect_uri": settings.active_ru_name,
        "scope": " ".join(requested_scopes()),
        "state": state,
    }
    return f"{_auth_url_base()}?{urlencode(params, quote_via=quote)}"


def _error_description(resp: httpx.Response) -> str:
    try:
        return resp.json().get("error_description", resp.text)
    except Exception:
        return resp.text


async def _broker_post(url: str, path: str, payload: dict) -> httpx.Response:
    if not url:
        raise RuntimeError("The Card Lister eBay sign-in service is not available")
    try:
        async with httpx.AsyncClient() as client:
            return await client.post(f"{url}{path}", json=payload, timeout=20.0)
    except httpx.HTTPError as exc:
        raise RuntimeError("Could not reach the Card Lister eBay sign-in service") from exc


async def _own_keys_exchange(code: str) -> httpx.Response:
    async with httpx.AsyncClient() as client:
        return await client.post(
            _token_url(),
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": settings.active_ru_name,
            },
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Authorization": _basic_auth_header(),
            },
            timeout=15.0,
        )


async def _exchange(auth_code: str, via_broker: bool) -> EbayTokens:
    decoded_code = unquote(auth_code)
    issuer = ""
    if via_broker:
        issuer = await asyncio.to_thread(ebay_broker.broker_url)
        resp = await _broker_post(issuer, "/ebay/token", {"code": decoded_code})
    else:
        resp = await _own_keys_exchange(decoded_code)

    if resp.status_code != 200:
        desc = _error_description(resp)
        logger.error("eBay token exchange failed (%s): %s", resp.status_code, desc)
        raise RuntimeError(f"eBay token exchange failed: {desc}")

    data = resp.json()
    now = time.time()
    expires_in = data.get("expires_in", 7200)
    refresh_expires_in = data.get("refresh_token_expires_in", 47304000)

    tokens = EbayTokens(
        access_token=data["access_token"],
        refresh_token=data.get("refresh_token", ""),
        expires_at=now + expires_in,
        token_lifetime=expires_in,
        refresh_token_expires_at=now + refresh_expires_in,
        broker=via_broker,
        broker_url=issuer,
    )
    if via_broker and settings.ebay_use_sandbox:
        settings.ebay_use_sandbox = False
        save_ebay_mode(False)
    _save_tokens(tokens)
    return tokens


async def exchange_code_via_broker(auth_code: str) -> EbayTokens:
    return await _exchange(auth_code, via_broker=True)


async def exchange_code_for_tokens(auth_code: str) -> EbayTokens:
    """Exchange an authorization code for access + refresh tokens.

    The auth code is URL-decoded before sending because httpx will
    re-encode the form body, per eBay's documentation.
    """
    if not (settings.active_client_id and settings.active_client_secret and settings.active_ru_name):
        raise RuntimeError("eBay developer keys are not set up. Use Connect eBay to sign in instead.")
    return await _exchange(auth_code, via_broker=False)


async def _refresh_via_broker(tokens: EbayTokens) -> httpx.Response | None:
    try:
        return await _broker_post(tokens.broker_url, "/ebay/refresh", {"refresh_token": tokens.refresh_token})
    except RuntimeError as exc:
        logger.warning("eBay token refresh via broker failed: %s", exc)
        return None


async def refresh_access_token() -> EbayTokens | None:
    """Refresh the access token using the stored refresh token."""
    tokens = _load_tokens()
    if not tokens or not tokens.refresh_token:
        return None

    if tokens.broker:
        resp = await _refresh_via_broker(tokens)
        if resp is None:
            return None
        if resp.status_code != 200:
            logger.warning("eBay token refresh via broker failed (%s): %s", resp.status_code, _error_description(resp))
            _mark_rejected(tokens, resp.status_code)
            return None
        return _apply_refresh(tokens, resp.json())

    async with httpx.AsyncClient() as client:
        # Do NOT pass `scope` here. Per OAuth2 (RFC 6749 §6), omitting it reuses
        # the scopes the refresh token was originally granted. Passing the full
        # SCOPES list breaks refresh with `invalid_scope` whenever SCOPES gains
        # a scope the existing token predates (e.g. sell.analytics.readonly /
        # sell.marketing) — until the user re-consents. Omitting keeps refresh
        # working with the granted scopes now, and automatically picks up the
        # new ones after a re-consent.
        resp = await client.post(
            _token_url(),
            data={
                "grant_type": "refresh_token",
                "refresh_token": tokens.refresh_token,
            },
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Authorization": _basic_auth_header(),
            },
            timeout=15.0,
        )

    if resp.status_code != 200:
        logger.warning("eBay token refresh failed (%s): %s", resp.status_code, resp.text)
        _mark_rejected(tokens, resp.status_code)
        return None

    return _apply_refresh(tokens, resp.json())


def _mark_rejected(tokens: EbayTokens, status_code: int) -> None:
    if status_code in (400, 401) and not tokens.reauth_required:
        tokens.reauth_required = True
        _save_tokens(tokens)


def _apply_refresh(tokens: EbayTokens, data: dict) -> EbayTokens:
    expires_in = data.get("expires_in", 7200)
    tokens.access_token = data["access_token"]
    tokens.expires_at = time.time() + expires_in
    tokens.token_lifetime = expires_in
    tokens.reauth_required = False
    _save_tokens(tokens)
    return tokens


async def get_user_token() -> str | None:
    """Get a valid user access token, refreshing if necessary."""
    tokens = _load_tokens()
    if not tokens:
        return None

    if tokens.is_expired:
        tokens = await refresh_access_token()
        if not tokens:
            return None

    return tokens.access_token


def sign_in_required() -> EbaySignInRequired:
    return EbaySignInRequired(SIGN_IN_AGAIN if _load_tokens() else NOT_CONNECTED)


async def require_user_token() -> str:
    token = await get_user_token()
    if token:
        return token
    raise sign_in_required()


def _needs_sign_in(tokens: EbayTokens) -> bool:
    if tokens.reauth_required:
        return True
    if not tokens.is_expired:
        return False
    refresh_expired = 0 < tokens.refresh_token_expires_at <= time.time()
    return not tokens.refresh_token or refresh_expired


async def check_auth_status() -> dict:
    tokens = await asyncio.to_thread(_load_tokens)
    if tokens and tokens.is_expired and tokens.refresh_token:
        await refresh_access_token()
    return await asyncio.to_thread(get_auth_status)


def get_auth_status() -> dict:
    """Return the current eBay auth connection status."""
    tokens = _load_tokens()
    if not tokens or not tokens.access_token:
        return {
            "connected": False,
            "sandbox": settings.ebay_use_sandbox,
        }
    if _needs_sign_in(tokens):
        return {
            "connected": False,
            "needs_sign_in": True,
            "message": SIGN_IN_AGAIN,
            "username": tokens.username or None,
            "sandbox": settings.ebay_use_sandbox,
        }

    remaining = max(0, tokens.expires_at - time.time())
    has_refresh = bool(tokens.refresh_token)

    status: dict = {
        "connected": True,
        "username": tokens.username or None,
        "expires_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(tokens.expires_at)),
        "token_lifetime": tokens.token_lifetime,
        "expires_in_seconds": int(remaining),
        "has_refresh_token": has_refresh,
        "sandbox": settings.ebay_use_sandbox,
    }

    if has_refresh and tokens.refresh_token_expires_at > 0:
        rt_remaining = max(0, tokens.refresh_token_expires_at - time.time())
        status["refresh_token_expires_at"] = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(tokens.refresh_token_expires_at)
        )
        status["refresh_token_expires_in_seconds"] = int(rt_remaining)

    return status


def save_manual_tokens(access_token: str) -> None:
    """Persist tokens obtained manually from the eBay Developer Portal."""
    tokens = EbayTokens(
        access_token=access_token,
        refresh_token="",
        expires_at=time.time() + TOKEN_LIFETIME_SECONDS,
        token_lifetime=TOKEN_LIFETIME_SECONDS,
    )
    _save_tokens(tokens)


def disconnect() -> None:
    """Remove stored eBay tokens for the current environment."""
    _token_cache().delete()
