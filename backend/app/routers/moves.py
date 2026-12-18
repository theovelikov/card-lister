"""Cross-channel move endpoints (eBay <-> TCGplayer).

CSVs are returned as strings in the JSON body (matching the existing
correction_csv/removal_csv convention in the TCGplayer router); the frontend
Blob-downloads them.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services.channel_move import (
    cancel_move,
    confirm_move,
    initiate_tcg_to_ebay,
    list_open_moves,
    move_ebay_to_tcg,
)

router = APIRouter(prefix="/api/moves", tags=["moves"])


class MoveToTcgplayerRequest(BaseModel):
    location_ids: list[int]
    language: str = "en"


class MoveToEbayInitiateRequest(BaseModel):
    location_ids: list[int]
    images: dict[str, list[str]] = {}
    language: str = "en"


@router.get("")
def list_moves():
    """List moves awaiting confirmation (Pending Moves panel)."""
    moves = list_open_moves()
    return {"moves": moves, "total": len(moves)}


@router.post("/move-to-tcgplayer")
async def move_to_tcgplayer(body: MoveToTcgplayerRequest):
    """Move selected eBay inventory rows to TCGplayer (immediate)."""
    if not body.location_ids:
        raise HTTPException(400, "No location_ids provided")
    return await move_ebay_to_tcg(body.location_ids, body.language)


@router.post("/move-to-ebay/initiate")
def move_to_ebay_initiate(body: MoveToEbayInitiateRequest):
    """Stage a TCGplayer -> eBay move (returns removal CSV; does not publish)."""
    if not body.location_ids:
        raise HTTPException(400, "No location_ids provided")
    return initiate_tcg_to_ebay(body.location_ids, body.images, body.language)


@router.post("/{move_id}/confirm")
async def confirm(move_id: int):
    """Confirm a staged TCGplayer -> eBay move: publish to eBay, delete TCG rows."""
    result = await confirm_move(move_id)
    if result.get("status") == "error" and result.get("error") == "move_not_found":
        raise HTTPException(404, "Move not found")
    return result


@router.post("/{move_id}/cancel")
def cancel(move_id: int):
    """Cancel a staged TCGplayer -> eBay move: revert pending rows to available."""
    result = cancel_move(move_id)
    if result.get("status") == "error" and result.get("error") == "move_not_found":
        raise HTTPException(404, "Move not found")
    return result
