"""Listing management endpoints: upload-images, get-images, revise, end."""

from __future__ import annotations

import asyncio
from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel

from app.services.dev_mode import require_dev_mode
from app.services.ebay_inventory_cache import load_cache
from app.services.ebay_trading_api import end_listing, revise_listing

router = APIRouter()


class ReviseListingRequest(BaseModel):
    title: str | None = None
    price: float | None = None
    quantity: int | None = None
    condition: str | None = None
    picture_urls: list[str] | None = None


@router.post("/listing/upload-images")
async def upload_listing_images(files: list[UploadFile] = File(...)):
    """Upload images to eBay hosting. Returns list of hosted URLs."""
    from app.services.ebay_images import upload_image

    if len(files) > 12:
        raise HTTPException(400, "Maximum 12 images per listing")

    import httpx

    sem = asyncio.Semaphore(5)

    async def _upload_one(f: UploadFile, client: httpx.AsyncClient) -> str:
        async with sem:
            data = await f.read()
            return await upload_image(data, filename=f.filename or "card.jpg", client=client)

    try:
        async with httpx.AsyncClient() as client:
            urls = list(await asyncio.gather(*[_upload_one(f, client) for f in files]))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))

    return {"urls": urls}


@router.get("/listing/{item_id}/images")
async def get_listing_images(item_id: str):
    """Fetch current images for an eBay listing."""
    from app.services.ebay_trading_api import get_item

    cached = load_cache()
    if cached:
        for item in cached.get("items", []):
            if item.get("item_id") == item_id and item.get("image_urls"):
                return {"picture_urls": item["image_urls"]}

    try:
        result = await get_item(item_id)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))

    if result.get("status") == "error":
        raise HTTPException(status_code=502, detail=result.get("error", "Unknown error"))

    return {"picture_urls": result.get("picture_urls", [])}


@router.post("/listing/{item_id}/revise")
async def revise_ebay_listing(item_id: str, body: ReviseListingRequest):
    """Edit an eBay listing's title, price, quantity, condition, and/or images."""
    if (
        body.title is None
        and body.price is None
        and body.quantity is None
        and body.condition is None
        and body.picture_urls is None
    ):
        raise HTTPException(400, "No fields to update")

    try:
        result = await revise_listing(
            item_id,
            title=body.title,
            price=body.price,
            quantity=body.quantity,
            condition=body.condition,
            picture_urls=body.picture_urls,
        )
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))

    if result["status"] == "error":
        raise HTTPException(status_code=502, detail=result.get("error", "Unknown error"))

    return result


@router.post("/listing/{item_id}/end")
async def end_ebay_listing(item_id: str, mark_ended: bool = True):
    """End (remove) an active eBay listing.

    ``mark_ended=false`` ends it on eBay but leaves the local inventory rows
    bound to the (now dead) item_id, so a later ``/relist-repair`` can migrate
    them onto the relisted item_id in one step.
    """
    try:
        result = await end_listing(item_id, mark_ended=mark_ended)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))

    if result.get("status") == "error":
        raise HTTPException(status_code=502, detail=result.get("error", "Unknown error"))

    return result


class StoreClosingRequest(BaseModel):
    close_at: datetime | None


@router.get("/store-closing", dependencies=[Depends(require_dev_mode)])
async def get_store_closing():
    from app.services.store_closing import load_state

    return await asyncio.to_thread(load_state)


@router.put("/store-closing", dependencies=[Depends(require_dev_mode)])
async def set_store_closing(body: StoreClosingRequest):
    from app.services.store_closing import load_state, save_state

    state = await asyncio.to_thread(load_state)
    if state.get("finished_at"):
        raise HTTPException(409, "The store already closed")
    if body.close_at is not None and body.close_at.tzinfo is None:
        raise HTTPException(400, "close_at needs a timezone")
    state["close_at"] = body.close_at.isoformat() if body.close_at else None
    await asyncio.to_thread(save_state, state)
    return state
