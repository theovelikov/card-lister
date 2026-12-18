from __future__ import annotations

import hmac
import html

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response

SESSION_COOKIE = "cardlister_session"
PROTECTED_PREFIXES = ("/api", "/uploads", "/card-images", "/verify-review", "/docs", "/redoc", "/openapi.json")
BROWSER_CALLBACKS = frozenset({"/api/auth/ebay/callback", "/api/auth/ebay/broker-callback"})
OPEN_PATHS = BROWSER_CALLBACKS | {"/api/health"}
USER_CONTENT_PREFIXES = ("/uploads",)
FRAME_POLICY = "frame-ancestors 'none'"


def _under(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == prefix or path.startswith(f"{prefix}/") for prefix in prefixes)


def is_protected(path: str) -> bool:
    return _under(path, PROTECTED_PREFIXES)


def cookie_matches(value: str | None, token: str) -> bool:
    if not value or not token:
        return False
    return hmac.compare_digest(value.encode(), token.encode())


def _is_page(request: Request) -> bool:
    last = request.url.path.rsplit("/", 1)[-1]
    return request.method in ("GET", "HEAD") and "." not in last


def _notice(request: Request) -> HTMLResponse:
    params = request.query_params
    if params.get("ebay_error"):
        message = f"eBay sign-in didn't finish: {params['ebay_error']}"
    elif params.get("ebay_connected") == "true":
        message = "eBay is connected."
    else:
        message = "Card Lister is open in its own window."
    body = (
        "<!doctype html><html><head><meta charset='utf-8'><title>Card Lister</title>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'></head>"
        "<body style='font-family:system-ui,sans-serif;max-width:32rem;margin:4rem auto;padding:0 1rem'>"
        f"<h1 style='font-size:1.25rem'>{html.escape(message)}</h1>"
        "<p>Go back to the Card Lister app to keep working. You can close this tab.</p>"
        "</body></html>"
    )
    return HTMLResponse(body, status_code=200, headers={"Cache-Control": "no-store"})


def check(request: Request, *, desktop: bool, token: str) -> Response | None:
    path = request.url.path
    protected = is_protected(path)
    if desktop and protected and path not in BROWSER_CALLBACKS:
        if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    if not token:
        return None
    if cookie_matches(request.cookies.get(SESSION_COOKIE), token):
        return None
    if protected and path not in OPEN_PATHS:
        return JSONResponse({"detail": "Open Card Lister from its app window."}, status_code=401)
    if not protected and _is_page(request):
        return _notice(request)
    return None


def apply_security_headers(path: str, response: Response) -> None:
    response.headers["X-Frame-Options"] = "DENY"
    if _under(path, USER_CONTENT_PREFIXES):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = f"sandbox; {FRAME_POLICY}"
        return
    existing = response.headers.get("Content-Security-Policy")
    if existing is None:
        response.headers["Content-Security-Policy"] = FRAME_POLICY
    elif "frame-ancestors" not in existing:
        response.headers["Content-Security-Policy"] = f"{existing}; {FRAME_POLICY}"
