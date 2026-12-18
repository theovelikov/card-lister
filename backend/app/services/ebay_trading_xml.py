"""
Shared eBay Trading API XML infrastructure.

Pure utilities for building requests and parsing responses —
constants, auth headers, XML helpers. No side effects.
"""

from __future__ import annotations

from xml.etree import ElementTree

import httpx

from app.config import settings
from app.services.retry import request_with_retries

TRADING_API_PROD = "https://api.ebay.com/ws/api.dll"
TRADING_API_SANDBOX = "https://api.sandbox.ebay.com/ws/api.dll"
EBAY_XML_NS = "urn:ebay:apis:eBLBaseComponents"
COMPAT_LEVEL = "1349"


def trading_url() -> str:
    return TRADING_API_SANDBOX if settings.ebay_use_sandbox else TRADING_API_PROD


def trading_headers(call_name: str, token: str) -> dict[str, str]:
    return {
        "X-EBAY-API-SITEID": "0",
        "X-EBAY-API-COMPATIBILITY-LEVEL": COMPAT_LEVEL,
        "X-EBAY-API-CALL-NAME": call_name,
        "X-EBAY-API-IAF-TOKEN": token,
        "Content-Type": "text/xml; charset=utf-8",
    }


def xml_text(el: ElementTree.Element, tag: str) -> str:
    """Get text content of a namespaced child element."""
    child = el.find(f"{{{EBAY_XML_NS}}}{tag}")
    return (child.text or "") if child is not None else ""


def xml_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def parse_ack(resp_text: str) -> tuple[bool, str]:
    """Parse a Trading API XML response. Returns (success, error_message)."""
    root = ElementTree.fromstring(resp_text)
    ack = xml_text(root, "Ack")
    if ack in ("Success", "Warning"):
        return True, ""
    err_msg = (
        root.findtext(f".//{{{EBAY_XML_NS}}}ShortMessage")
        or root.findtext(f".//{{{EBAY_XML_NS}}}LongMessage")
        or "Unknown error"
    )
    return False, err_msg


async def trading_post(
    client: httpx.AsyncClient,
    token: str,
    operation: str,
    xml_body: str,
    *,
    timeout: float = 15.0,
    attempts: int = 1,
    retry_exceptions: tuple[type[Exception], ...] = (),
) -> httpx.Response:
    """POST a Trading API request: URL, per-operation headers, optional retry.

    5xx responses are retried when ``attempts`` > 1; exceptions only retry when
    listed in ``retry_exceptions`` (default: propagate immediately). Returns the
    final response — callers own status mapping and ack parsing.
    """
    return await request_with_retries(
        lambda: client.post(
            trading_url(),
            headers=trading_headers(operation, token),
            content=xml_body,
            timeout=timeout,
        ),
        attempts=attempts,
        retry_exceptions=retry_exceptions,
        label=operation,
    )
