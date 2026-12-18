"""Upload sessions and cards CRUD router.

Thin HTTP handlers that delegate all data operations to
app.db.upload_sessions_db, which abstracts SQLite vs Postgres.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.auth.dependencies import User, get_current_user
from app.db import upload_sessions_db as repo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/upload-sessions", tags=["upload-sessions"])

# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class CreateSessionRequest(BaseModel):
    id: str
    name: str
    language: str = "en"
    mode: str = "front-back"
    settings_json: dict[str, Any] | None = None
    duration_ms: int | None = None


class UpdateSessionRequest(BaseModel):
    name: str | None = None
    language: str | None = None
    mode: str | None = None
    card_count: int | None = None
    identified_count: int | None = None
    duration_ms: int | None = None
    settings_json: dict[str, Any] | None = None
    export_history_json: list[Any] | None = None
    listed_platforms: list[str] | None = None
    last_published_scheduled_time: str | None = None
    fully_published_at: str | None = None


class CardInput(BaseModel):
    id: str
    status: str = "pending"
    preview_url: str | None = None
    back_preview_url: str | None = None
    result_json: dict[str, Any] | None = None
    listing_json: dict[str, Any] | None = None
    storage_json: dict[str, Any] | None = None
    sort_order: int | None = 0


class AddCardsRequest(BaseModel):
    cards: list[CardInput]


class UpdateCardRequest(BaseModel):
    status: str | None = None
    preview_url: str | None = None
    back_preview_url: str | None = None
    result_json: dict[str, Any] | None = None
    listing_json: dict[str, Any] | None = None
    storage_json: dict[str, Any] | None = None
    sort_order: int | None = None


class BulkUpdateCardsRequest(BaseModel):
    card_ids: list[str]
    updates: UpdateCardRequest


# ---------------------------------------------------------------------------
# Session endpoints
# ---------------------------------------------------------------------------


@router.get("/")
async def list_sessions(
    offset: int = 0,
    limit: int = 20,
    user: User = Depends(get_current_user),
):
    """List upload sessions with preview cards."""
    return await repo.list_sessions(user.id, offset=offset, limit=limit)


@router.get("/{session_id}")
async def get_session(
    session_id: str,
    user: User = Depends(get_current_user),
):
    """Get a full session with all its cards."""
    session = await repo.get_session(session_id, user.id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@router.post("/", status_code=status.HTTP_201_CREATED)
async def create_session(
    body: CreateSessionRequest,
    user: User = Depends(get_current_user),
):
    """Create a new upload session."""
    return await repo.create_session(
        user.id,
        id=body.id,
        name=body.name,
        language=body.language,
        mode=body.mode,
        settings_json=body.settings_json,
        duration_ms=body.duration_ms,
    )


@router.put("/{session_id}")
async def update_session(
    session_id: str,
    body: UpdateSessionRequest,
    user: User = Depends(get_current_user),
):
    """Partially update an upload session."""
    updates = body.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")

    result = await repo.update_session(session_id, user.id, updates)
    if result is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return result


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    session_id: str,
    user: User = Depends(get_current_user),
):
    """Delete a session and cascade-delete its cards."""
    found = await repo.delete_session(session_id, user.id)
    if not found:
        raise HTTPException(status_code=404, detail="Session not found")


# ---------------------------------------------------------------------------
# Card endpoints
# ---------------------------------------------------------------------------


@router.post("/{session_id}/cards", status_code=status.HTTP_201_CREATED)
async def add_cards(
    session_id: str,
    body: AddCardsRequest,
    user: User = Depends(get_current_user),
):
    """Batch-add cards to a session."""
    card_dicts = [c.model_dump() for c in body.cards]
    try:
        cards = await repo.add_cards(session_id, user.id, card_dicts)
    except ValueError:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"cards": cards}


@router.put("/{session_id}/cards/{card_id}")
async def update_card(
    session_id: str,
    card_id: str,
    body: UpdateCardRequest,
    user: User = Depends(get_current_user),
):
    """Update a single card."""
    updates = body.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")

    result = await repo.update_card(session_id, card_id, user.id, updates)
    if result is None:
        raise HTTPException(status_code=404, detail="Card not found")
    return result


@router.put("/{session_id}/cards")
async def bulk_update_cards(
    session_id: str,
    body: BulkUpdateCardsRequest,
    user: User = Depends(get_current_user),
):
    """Bulk update multiple cards."""
    updates = body.updates.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")

    cards = await repo.bulk_update_cards(session_id, body.card_ids, user.id, updates)
    return {"cards": cards}


@router.delete(
    "/{session_id}/cards/{card_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_card(
    session_id: str,
    card_id: str,
    user: User = Depends(get_current_user),
):
    """Delete a single card."""
    found = await repo.delete_card(session_id, card_id, user.id)
    if not found:
        raise HTTPException(status_code=404, detail="Card not found")
