"""Serve the original scanned photo for an inventory slot.

The inventory list flags slots that have a scan (``has_scan``); this endpoint
lazily serves that scan so the frontend can show what was actually scanned into
each physical slot — handy for spotting a mis-identified card and moving it.
"""

from __future__ import annotations

import asyncio
import base64

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import RedirectResponse, Response

from app.infrastructure import local_images
from app.infrastructure.desktop_guard import FRAME_POLICY
from app.services import scan_preview_index

router = APIRouter()


@router.get("/scan-locations")
async def scan_locations():
    """Return storage slots with scans without blocking the inventory list."""
    index = await asyncio.to_thread(scan_preview_index.get_index)
    return {"locations": list(index)}


def _decode_data_uri(uri: str) -> tuple[bytes, str] | None:
    """Decode a ``data:<mime>;base64,<payload>`` URI into (bytes, mime)."""
    try:
        header, payload = uri.split(",", 1)
    except ValueError:
        return None
    if ";base64" not in header:
        return None
    mime = (header[len("data:") :].split(";", 1)[0] or "image/jpeg").strip().lower()
    if not mime.startswith("image/") or mime == "image/svg+xml":
        return None
    try:
        return base64.b64decode(payload), mime
    except (ValueError, base64.binascii.Error):  # type: ignore[attr-defined]
        return None


@router.get("/scan-preview")
async def scan_preview(
    location: str = Query(..., description="Inventory storage_location, e.g. 'Box3-8-1'"),
    side: str = Query("front", pattern="^(front|back)$"),
):
    """Serve the scanned photo for a storage slot.

    ``/uploads/...`` previews redirect to the static mount; inline ``data:``
    previews are decoded and streamed. 404 when the slot has no matching scan.
    """
    preview = await asyncio.to_thread(scan_preview_index.get_preview, location, side)
    if not preview:
        raise HTTPException(status_code=404, detail="No scan for this slot")

    if preview.startswith("data:"):
        decoded = _decode_data_uri(preview)
        if decoded is None:
            raise HTTPException(status_code=404, detail="Scan preview is unreadable")
        content, mime = decoded
        return Response(
            content=content,
            media_type=mime,
            headers={
                "Cache-Control": "private, max-age=3600",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": f"sandbox; {FRAME_POLICY}",
            },
        )

    if not preview.startswith("/uploads/"):
        raise HTTPException(status_code=404, detail="No scan for this slot")
    try:
        local_images.resolve_local_image(preview)
    except local_images.UnsafeImagePath:
        raise HTTPException(status_code=404, detail="No scan for this slot") from None
    return RedirectResponse(url=preview, status_code=307)
