"""Persisted UI settings endpoints.

Stores EbayExportSettings in the local SQLite database so they
survive browser cache clears, incognito sessions, etc.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.db.inventory_db import (
    get_ebay_export_settings,
    save_ebay_export_settings,
)


class SaveSettingsRequest(BaseModel):
    settings: dict[str, Any]


router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("/ebay-export")
def get_settings():
    """Return persisted eBay export settings, or empty if none saved yet."""
    data = get_ebay_export_settings()
    if data is None:
        return {"settings": None}
    return {"settings": data}


@router.put("/ebay-export")
def save_settings(body: SaveSettingsRequest):
    """Persist eBay export settings to the database."""
    save_ebay_export_settings(body.settings)
    return {"status": "saved"}


class SellerTimezoneRequest(BaseModel):
    timezone: str


@router.get("/seller-timezone")
def get_seller_timezone():
    """Timezone all day-of-week sales analytics are bucketed in."""
    from app.services.performance_insights import seller_tz

    return {"timezone": str(seller_tz())}


@router.put("/seller-timezone")
def save_seller_timezone(body: SellerTimezoneRequest):
    from zoneinfo import ZoneInfo

    from app.db.settings_db import save_setting
    from app.services.performance_insights import SELLER_TZ_KEY

    try:
        ZoneInfo(body.timezone)
    except (KeyError, ValueError):
        raise HTTPException(status_code=400, detail=f"Unknown timezone: {body.timezone}")
    save_setting(SELLER_TZ_KEY, body.timezone)
    return {"status": "saved", "timezone": body.timezone}


class EstimatorSettingsRequest(BaseModel):
    condition_enabled: bool
    finish_enabled: bool


@router.get("/estimators")
def get_estimator_settings():
    """Current on/off state of the suggest-only scan estimators."""
    from app.services import condition_estimation, finish_estimation

    return {
        "condition_enabled": condition_estimation.estimation_enabled(),
        "finish_enabled": finish_estimation.estimation_enabled(),
    }


@router.put("/estimators")
def save_estimator_settings(body: EstimatorSettingsRequest):
    """Persist the estimator toggles (read by the watcher per batch)."""
    import json

    from app.db.settings_db import save_setting

    save_setting("condition_estimation", json.dumps({"enabled": body.condition_enabled}))
    save_setting("finish_estimation", json.dumps({"enabled": body.finish_enabled}))
    return {"status": "saved"}


@router.get("/estimators/models")
async def get_estimator_models():
    """Learned-model status for the retrain-from-my-grades UI: what each model
    was last trained on, any in-flight retrain job, and the labeled sessions
    available to train from."""
    import asyncio

    from app.services import estimator_training

    def _gather() -> dict:
        sessions = estimator_training.discover_labeled_sessions()
        return {
            "models": estimator_training.model_status(),
            "jobs": estimator_training.job_status(),
            "sessions": [
                {
                    "id": s.session_id,
                    "n_cards": s.n_cards,
                    "n_condition": s.n_condition,
                    "n_worn": s.n_worn,
                    "n_finish": s.n_finish,
                }
                for s in sessions
            ],
        }

    return await asyncio.to_thread(_gather)


@router.get("/estimators/retrain/status")
def retrain_status():
    """In-flight retrain job state only (status/progress/stage). Cheap — no
    session discovery — so the UI can poll it every second for a live
    percentage, including from surfaces outside the training modal."""
    from app.services import estimator_training

    return {"jobs": estimator_training.job_status()}


class RetrainRequest(BaseModel):
    model: str  # "condition" | "finish"
    session_ids: list[str] | None = None  # None = all labeled sessions


@router.post("/estimators/retrain")
def retrain_estimator(body: RetrainRequest):
    """Start a background retrain of a learned model from the user's grades.
    Returns immediately; the UI polls /estimators/models for the job result."""
    from app.services import estimator_training

    if body.model not in ("condition", "finish"):
        raise HTTPException(status_code=400, detail=f"unknown model: {body.model}")
    return estimator_training.start_retrain(body.model, body.session_ids)
