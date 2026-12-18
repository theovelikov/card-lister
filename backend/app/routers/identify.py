"""Card identification API endpoints."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from PIL import Image

from app.models.card import BatchIdentificationResponse, Card, IdentificationResponse, IdentificationResult
from app.services.card_db_install import require_card_db
from app.services.identification import CardIdentifier

router = APIRouter(prefix="/api/identify", tags=["identification"])

_identify_pool = ThreadPoolExecutor(max_workers=6)


def _decode_oriented(contents: bytes) -> tuple[Image.Image, int]:
    from app.services.orientation import orient_scan

    return orient_scan(Image.open(BytesIO(contents)))


def _decode_rgb(contents: bytes) -> Image.Image:
    image, _ = _decode_oriented(contents)
    return image


def _convert_sync(contents: bytes, enhance: bool) -> bytes:
    image = _decode_rgb(contents)
    if enhance:
        from app.services.preprocessing import normalize_scan

        image = normalize_scan(image)
    buf = BytesIO()
    image.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def _identify_sync(
    image: Image.Image,
    use_ocr: bool,
    max_results: int,
    set_ids: list[str] | None,
    language: str = "en",
    verify_set: bool = True,
    game: str = "pokemon",
) -> IdentificationResponse:
    identifier = CardIdentifier.get_instance()
    return identifier.identify(
        image,
        use_ocr_fallback=use_ocr,
        max_results=max_results,
        set_ids=set_ids,
        language=language,
        verify_set=verify_set,
        game=game,
    )


@router.post("/", response_model=IdentificationResponse, dependencies=[Depends(require_card_db)])
async def identify_card(
    file: UploadFile = File(...),
    back_file: UploadFile | None = File(None),
    use_ocr: bool = Query(True, description="Enable OCR fallback for disambiguation"),
    max_results: int = Query(5, ge=1, le=20, description="Max alternative results"),
    set_ids: list[str] | None = Query(None, description="Restrict identification to these set IDs"),
    language: str = Query("en", description="Card language to search: 'en', 'ja', or 'ch'"),
    verify_set: bool = Query(True, description="Verify set number via OCR (slower but catches reprints)"),
    game: str = Query("pokemon", description="Game to identify: 'pokemon' or 'mtg'"),
):
    """Identify a single Pokemon or Magic card from an uploaded scan image."""
    is_image = file.content_type and file.content_type.startswith("image/")
    is_heic = file.filename and file.filename.lower().endswith((".heic", ".heif"))
    if not (is_image or is_heic):
        raise HTTPException(400, "File must be an image (JPEG, PNG, HEIC, etc.)")

    try:
        contents = await file.read()
        # HEIC/large-image decode is CPU work — keep it off the event loop.
        image, ingest_correction = await asyncio.to_thread(_decode_oriented, contents)
    except (OSError, ValueError, TypeError):
        raise HTTPException(400, "Could not read image file")

    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(
        _identify_pool,
        _identify_sync,
        image,
        use_ocr,
        max_results,
        set_ids or None,
        language,
        verify_set,
        game,
    )
    if game == "mtg" and back_file is not None:
        try:
            back_contents = await back_file.read()
            back_image, _ = await asyncio.to_thread(_decode_oriented, back_contents)
            back_result = await loop.run_in_executor(
                _identify_pool,
                _identify_sync,
                back_image,
                use_ocr,
                max_results,
                set_ids or None,
                language,
                verify_set,
                game,
            )
            from app.services.mtg_token_pairs import resolve_scanned_token_pair

            result.top_match.card = resolve_scanned_token_pair(result.top_match.card, back_result.top_match.card)
        except (OSError, ValueError, TypeError):
            # A bad/missing back must not discard a valid front identification.
            pass
    result.orientation_correction = (ingest_correction + result.orientation_correction) % 360

    return result


@router.post("/convert")
async def convert_image(file: UploadFile = File(...), enhance: bool = Query(True)):
    """Convert any image (including HEIC) to JPEG with optional auto-enhancement."""
    try:
        contents = await file.read()
        # Decode + enhance + re-encode is CPU work — keep it off the event
        # loop so a batch of conversions can't stall every other request.
        data = await asyncio.to_thread(_convert_sync, contents, enhance)
    except (OSError, ValueError, TypeError):
        raise HTTPException(400, "Could not read image file")
    return Response(content=data, media_type="image/jpeg")


def _error_response(message: str) -> IdentificationResponse:
    return IdentificationResponse(
        top_match=IdentificationResult(
            card=Card(id="error", name=message, number="", set_id="", set_name=""),
            confidence=0.0,
            phash_distance=999,
            method="none",
        ),
        needs_review=True,
    )


@router.post("/batch", response_model=BatchIdentificationResponse, dependencies=[Depends(require_card_db)])
async def identify_cards_batch(
    files: list[UploadFile] = File(...),
    use_ocr: bool = Query(True),
    max_results: int = Query(3, ge=1, le=10),
    set_ids: list[str] | None = Query(None, description="Restrict identification to these set IDs"),
    language: str = Query("en", description="Card language to search: 'en', 'ja', or 'ch'"),
    verify_set: bool = Query(True, description="Verify set number via OCR (slower but catches reprints)"),
    game: str = Query("pokemon", description="Game to identify: 'pokemon' or 'mtg'"),
):
    """Identify multiple Pokemon or Magic cards from uploaded scan images."""
    if len(files) > 100:
        raise HTTPException(400, "Maximum 100 images per batch")

    resolved_set_ids = set_ids or None
    loop = asyncio.get_running_loop()

    async def process_one(file: UploadFile) -> IdentificationResponse:
        is_image = file.content_type and file.content_type.startswith("image/")
        is_heic = file.filename and file.filename.lower().endswith((".heic", ".heif"))
        if not (is_image or is_heic):
            return _error_response(f"Invalid file: {file.filename}")
        try:
            contents = await file.read()
            image, ingest_correction = await asyncio.to_thread(_decode_oriented, contents)
            result = await loop.run_in_executor(
                _identify_pool,
                _identify_sync,
                image,
                use_ocr,
                max_results,
                resolved_set_ids,
                language,
                verify_set,
                game,
            )
            result.orientation_correction = (ingest_correction + result.orientation_correction) % 360
            return result
        except Exception as e:  # Route-level error boundary: surface all failures as results
            return _error_response(f"Error: {e!s}")

    results = await asyncio.gather(*(process_one(f) for f in files))

    return BatchIdentificationResponse(results=list(results))
