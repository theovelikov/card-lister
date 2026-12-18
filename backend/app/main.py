"""Pokemon Card Identifier and eBay Lister - FastAPI Application."""

import importlib
import importlib.util
import logging
import os

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")

from pillow_heif import register_heif_opener

register_heif_opener()
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import config as app_config
from app.config import (
    APP_VERSION,
    DATA_DIR,
    FRONTEND_DIR,
    allowed_cors_origins,
    load_persisted_settings,
    settings,
    write_data_dir_marker,
)
from app.db import user_db
from app.db.database import backfill_set_release_dates, card_count, init_db
from app.infrastructure import desktop_guard
from app.infrastructure.origin_guard import MUTATING_METHODS, is_trusted_origin
from app.routers import (
    app_info,
    auth,
    billing,
    card_images,
    cards,
    channels,
    export,
    grader,
    identify,
    inventory,
    moves,
    notifications,
    pricing,
    session_store,
    tcgplayer,
    upload_sessions,
    user_auth,
    verify_review,
    watcher,
)
from app.routers import settings as settings_router
from app.services import dev_mode
from app.services.background_tasks import BackgroundTaskSupervisor, event_loop_watchdog
from app.services.backup import restored_name_on_this_os
from app.services.ebay_auth import EbaySignInRequired, leave_unusable_sandbox
from app.services.ebay_export import CARDS_WITHOUT_PHOTOS_HEADER

restock = importlib.import_module("app.routers.restock") if importlib.util.find_spec("app.routers.restock") else None

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    background_tasks = BackgroundTaskSupervisor()
    background_tasks.start("event-loop-watchdog", event_loop_watchdog())
    load_persisted_settings()
    write_data_dir_marker()
    dev_mode.migrate()
    leave_unusable_sandbox()
    init_db()
    from app.db.inventory_db import init_inventory_db

    init_inventory_db()
    from app.db.tcgplayer_db import init_tcgplayer_db

    init_tcgplayer_db()
    # Rebuild the unified cross-channel listing registry from the per-platform
    # tables so the oversell guard has an accurate map on boot (self-heals any
    # drift from a missed write). Best-effort — never block startup.
    try:
        from app.services.listing_registry import rebuild_listings_projection

        rebuild_listings_projection()
    except Exception as e:
        logger.warning(f"Listing registry rebuild on startup skipped: {e}")
    count = card_count()
    logger.info(f"Database initialized with {count} cards")

    # Load watcher/identification settings before building hash index
    # so that persisted excluded_set_ids take effect on first boot.
    if settings.local_dev:
        from app.routers.watcher import load_persisted_watcher_settings

        load_persisted_watcher_settings()

    if count > 0:
        try:
            n = backfill_set_release_dates()
            if n:
                logger.info(f"Backfilled release dates for {n} cards")
        except Exception as e:
            logger.warning(f"Set release-date backfill skipped: {e}")

    # Initialise Postgres pool for multi-tenant / SaaS data
    if not settings.local_dev:
        await user_db.init_pool()
        await user_db.init_tables()

    from app.services.scan_startup import warm_identifier_and_start

    background_tasks.start("identifier-warmup", warm_identifier_and_start(count > 0))

    # Guarantee the Performance dashboard recomputes at least daily even when
    # the account is idle (syncs already refresh it on activity). No scheduler
    # lib needed — a gated asyncio ticker on the app's event loop.
    from app.services.portfolio_analytics import daily_rebuild_loop

    background_tasks.start("portfolio-daily-rebuild", daily_rebuild_loop())

    # Automatically re-index stale eBay listings to restore search ranking.
    # Gated by the (default-off) auto_refresh_enabled setting, so this is a
    # no-op until the user opts in — same ticker pattern as the dashboard.
    from app.services.ebay_listing_refresher import auto_refresh_loop

    background_tasks.start("ebay-listing-refresh", auto_refresh_loop())

    from app.services.store_closing import store_closing_loop

    background_tasks.start("store-closing", store_closing_loop())

    # Keep the daily traffic metrics fresh so the Performance trends + freshness
    # banner reflect reality (sync_metrics otherwise only runs on the manual
    # "Refresh analytics" button). Gated by metrics_auto_sync_enabled (default
    # on); same ticker pattern as the dashboard rebuild.
    from app.services.metrics_sync import metrics_sync_loop

    background_tasks.start("metrics-sync", metrics_sync_loop())

    # Cross-channel oversell backstop: periodically reconcile the unified listing
    # registry from the per-platform tables and alarm on any card left sold on
    # one marketplace but still listed on another (a stuck takedown). Same gated
    # ticker pattern as the others.
    from app.services.oversell_guard import oversell_audit_loop

    background_tasks.start("oversell-audit", oversell_audit_loop())

    # Automatically apply audited price gaps (raise underpriced / lower
    # overpriced listings) once a day. Gated by the (default-off)
    # auto_update_enabled setting — same ticker pattern as the re-indexer.
    from app.services.price_audit.auto_update import auto_price_update_loop

    background_tasks.start("price-auto-update", auto_price_update_loop())

    # Daily inventory↔eBay integrity reconcile (the Repair modal's flow, run
    # unattended): relink orphaned rows, fix live-verified qty drift, surface
    # what it did in the events feed. Default on; integrity_audit_settings
    # {"enabled": false} disables.
    from app.services.integrity_audit import integrity_audit_loop

    background_tasks.start("inventory-integrity-audit", integrity_audit_loop())

    # Keep the month's eBay listing-credit spend under the store's free-listing
    # allotment: end listings shortly before they auto-renew when the cycle is
    # projected to overrun, then bring them back once a cycle has headroom.
    # Ticks every 3h (renewals fire hourly, so the usual 6h cadence is too
    # coarse); both halves are gated by default-off settings.
    from app.services.listing_credits.guard_job import credit_guard_loop

    background_tasks.start("listing-credit-guard", credit_guard_loop())

    # Losslessly recompress + de-duplicate new scans once they've settled
    # (same pixels, paths and mtimes; just less disk). Ticks every 3h.
    from app.services.scan_shrink import scan_shrink_loop

    background_tasks.start("scan-shrink", scan_shrink_loop())

    try:
        yield
    finally:
        # Cleanup must finish even when request handling causes lifespan exit
        # with an exception.
        from app.services.session_ingest import request_shutdown

        # Ingest jobs stop at their next slice; the session stays "identifying"
        # and is picked up again by resume_interrupted_jobs on the next boot.
        request_shutdown()
        from app.services.grader import psa_web, regrade_scan

        await regrade_scan.shutdown()
        await psa_web.shutdown()
        await background_tasks.shutdown()
        if settings.local_dev:
            try:
                from app.services.scan_watcher import stop_all_watchers

                stop_all_watchers()
            except Exception:
                pass
        if not settings.local_dev:
            await user_db.close_pool()


app = FastAPI(
    title=settings.app_name,
    version=APP_VERSION,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        CARDS_WITHOUT_PHOTOS_HEADER,
        "X-Tcgplayer-Skipped",
        "X-Tcgplayer-Skipped-Count",
        "X-Tcgplayer-Skipped-Indexes",
    ],
)

# Large JSON payloads (performance dashboard ~2.7MB, inventory list, price
# audit) compress ~10x — without this they cross the wire raw.
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)

# Hosts that reach the server directly: laptop dev, the Vite proxy (which
# rewrites Host via changeOrigin), the Chrome extension (127.0.0.1:8000), and
# TestClient.
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "testserver"})


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    desktop_guard.apply_security_headers(request.url.path, response)
    return response


@app.middleware("http")
async def cross_site_write_guard(request, call_next):
    if settings.local_dev and request.method in MUTATING_METHODS:
        origin = request.headers.get("origin")
        own_origin = f"{request.url.scheme}://{request.url.netloc}"
        if origin is not None and not is_trusted_origin(
            origin, own_origin, allowed_cors_origins(), settings.tailnet_host, desktop=app_config.DESKTOP
        ):
            logger.warning("Rejected cross-site %s %s from origin %r", request.method, request.url.path, origin)
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def desktop_session_guard(request, call_next):
    refused = desktop_guard.check(request, desktop=app_config.DESKTOP, token=app_config.SESSION_TOKEN)
    if refused is not None:
        desktop_guard.apply_security_headers(request.url.path, refused)
        return refused
    return await call_next(request)


# Added last, so it wraps everything else and runs first: a request for an
# unexpected Host is rejected before gzip, CORS, or any route sees it.
@app.middleware("http")
async def tailnet_guard(request, call_next):
    """Restrict which Host values may reach this app, and who may use them.

    The API is effectively unauthenticated (``local_dev`` hands every caller a
    developer user) and can write marketplace credentials, so the only thing
    keeping it private is that it binds loopback. Tailscale phone access pokes
    a hole in that, and this guard bounds the hole:

    - a wrong Host on the loopback port is refused, which is what a DNS
      rebinding attempt from a browser looks like;
    - the tailnet Host is only honoured with the identity headers Tailscale
      Serve injects. Serve overwrites any client-supplied ``Tailscale-*``
      header (verified against 1.98.9), and Funnel injects none at all — so
      turning on Funnel by mistake locks the app out instead of publishing it.
    """
    hostname = (request.url.hostname or "").lower()

    if hostname in _LOOPBACK_HOSTS:
        return await call_next(request)

    tailnet_host = settings.tailnet_host.strip().lower()
    if tailnet_host and hostname == tailnet_host:
        login = request.headers.get("tailscale-user-login", "").strip().lower()
        allowed = {entry.strip().lower() for entry in settings.tailnet_allowed_logins}
        if login and (not allowed or login in allowed):
            return await call_next(request)
        logger.warning("Rejected tailnet request for %s: login=%r not permitted", request.url.path, login)
        return JSONResponse({"detail": "Forbidden"}, status_code=403)

    logger.warning("Rejected request for %s: host %r not allowed", request.url.path, hostname)
    return JSONResponse({"detail": "Forbidden"}, status_code=403)


@app.exception_handler(EbaySignInRequired)
async def ebay_sign_in_required(request: Request, exc: EbaySignInRequired):
    return JSONResponse({"detail": str(exc), "reason": "ebay_sign_in_required"}, status_code=401)


app.include_router(app_info.router)
app.include_router(identify.router)
app.include_router(export.router)
app.include_router(pricing.router)
app.include_router(auth.router)
app.include_router(cards.router)

# New SaaS routers
app.include_router(user_auth.router)
app.include_router(upload_sessions.router)
app.include_router(billing.router)
app.include_router(session_store.router)
app.include_router(inventory.router)
app.include_router(tcgplayer.router)
app.include_router(moves.router)
app.include_router(notifications.router)
app.include_router(channels.router)
app.include_router(watcher.router)
app.include_router(settings_router.router)
app.include_router(card_images.router)
app.include_router(verify_review.router)
if restock is not None:
    app.include_router(restock.router, dependencies=[Depends(dev_mode.require_dev_mode)])
app.include_router(grader.router)

uploads_dir = DATA_DIR / "uploads"
uploads_dir.mkdir(parents=True, exist_ok=True)


class RevalidatingStaticFiles(StaticFiles):
    """Serve scans with must-revalidate semantics.

    Scan previews are rotated in place (same URL, new bytes), so a browser that
    reuses a heuristically-fresh copy would keep showing the old orientation.
    ETag/Last-Modified still make the revalidation a cheap 304.

    Previews are stored as JPEG under their scan's original ``.png`` name
    (see scan_image_prep), so the type is read from the bytes, not the suffix.
    """

    def lookup_path(self, path: str) -> tuple[str, os.stat_result | None]:
        try:
            found = super().lookup_path(path)
        except OSError:
            found = ("", None)
        if found[1] is not None:
            return found
        restored = restored_name_on_this_os(path)
        if restored is None or restored == path:
            return found
        return super().lookup_path(restored)

    def file_response(self, full_path, *args, **kwargs):  # type: ignore[override]
        response = super().file_response(full_path, *args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        if str(full_path).lower().endswith(".png") and "content-type" in response.headers:
            with open(full_path, "rb") as f:
                if f.read(3) == b"\xff\xd8\xff":
                    response.headers["content-type"] = "image/jpeg"
        return response


app.mount("/uploads", RevalidatingStaticFiles(directory=str(uploads_dir)), name="uploads")

# Card images are served by the card_images router (proxy + disk cache), which
# owns /card-images and reads/writes this dir.
(DATA_DIR / "card_images").mkdir(parents=True, exist_ok=True)


class SPAStaticFiles(StaticFiles):
    """Serve the built SPA, falling back to index.html for client-side routes.

    React Router owns paths like /inventory and /review/<id>, which exist only
    in the browser — there is no such file on disk. Plain StaticFiles 404s
    them, so opening or refreshing any deep link outside "/" fails. The Vite
    dev server does this fallback for us, which is why it only shows up when
    the built SPA is served directly (e.g. over Tailscale from a phone).

    Two things deliberately keep their 404 instead of getting index.html:
    unknown /api/* paths, which must stay JSON errors for clients rather than
    returning HTML with a 200; and requests that look like files (they have an
    extension), so a missing /assets/*.js surfaces as a real 404 rather than
    HTML served under a script MIME type.
    """

    async def get_response(self, path: str, scope):
        # StaticFiles signals a miss by raising, not by returning a 404.
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404:
                raise
            if path.startswith("api/") or "." in path.rsplit("/", 1)[-1]:
                raise
            return await super().get_response("index.html", scope)

    def file_response(self, full_path, *args, **kwargs):  # type: ignore[override]
        response = super().file_response(full_path, *args, **kwargs)
        # Vite content-hashes everything under assets/, so those are safe to
        # pin forever. index.html must NOT be: without an explicit header it is
        # heuristically cacheable, and a phone holding a stale index.html asks
        # for asset hashes that no longer exist after a rebuild — a white
        # screen that a reload doesn't clear.
        if "/assets/" in str(full_path).replace("\\", "/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response


# SPA static file serving — must be mounted AFTER all API routes
if FRONTEND_DIR.exists():
    app.mount("/", SPAStaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        reload=True,
        reload_dirs=["app"],
        reload_excludes=["data/*", "*.db", "*.json"],
        timeout_graceful_shutdown=5,
    )
