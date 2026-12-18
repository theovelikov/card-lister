"""Virtual PSA grader.

``analyze_images`` takes a front photo (and optionally a back), raw or slabbed,
and returns an ``AnalysisResult``: each side is rectified (``rectify``), its
centering lines measured (``centering``), corners/edges/surface read
(``wear``), and the whole combined into a PSA grade estimate (``grade``).
Rectified images are written to ``UPLOAD_ROOT/<analysis_id>/<side>.jpg`` and
served through the app's ``/uploads`` static mount.

``analyze_images(..., capture=...)`` marks phone camera shots: those pass a
quality gate (``quality``) and an unusable one raises ``PhotoRejected`` with
reshoot advice instead of being graded.

``recompute`` re-derives centering from (user-adjusted) lines and re-runs the
grade; wear is not recomputed because it doesn't depend on the inner lines.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from app.config import DATA_DIR
from app.models.grader import AnalysisResult, Side, SideAnalysis, Slab
from app.services.grader.centering import centering_from_lines, is_blue_back, measure_centering
from app.services.grader.grade import estimate_grade
from app.services.grader.quality import PhotoRejected, check_capture, is_blurry, sharpness
from app.services.grader.rectify import rectify as rectify_card
from app.services.grader.wear import analyze_wear

__all__ = ["UPLOAD_ROOT", "PhotoRejected", "analyze_images", "auto_centering_confidence", "recompute"]

# Resolved at call time so tests can point it at a tmp dir.
UPLOAD_ROOT: Path = DATA_DIR / "uploads" / "grader"
# Rectify flags meaning the crop's edge isn't the card's cut: wear isn't read there.
CUT_NOT_LOCATED_FLAGS = frozenset({"card_not_detected", "card_fills_frame", "card_not_located_in_slab"})


def _image_path(analysis_id: str, side: Side) -> Path:
    return UPLOAD_ROOT / analysis_id / f"{side}.jpg"


def _analyze_side(
    image: Image.Image,
    side: Side,
    *,
    slab_hint: bool,
    analysis_id: str,
    source_url: str | None,
    flags: list[str],
    capture: Side | None = None,
) -> SideAnalysis:
    """Rectify, measure and wear-read one side. ``capture`` (the camera slot this
    photo was shot as) turns on the quality gate: raises ``PhotoRejected``."""
    rect = rectify_card(image, slab_hint=slab_hint)
    card = rect.image
    sharp = sharpness(card, rect.px_per_mm)
    if capture is not None and (problem := check_capture(rect, sharp)):
        raise PhotoRejected(capture, problem)
    lines, confidence, skew = measure_centering(card, blue_back=side == "back" and is_blue_back(card))
    confidence = min(confidence, rect.confidence)
    corners, edges, surface, wear_flags = analyze_wear(
        card,
        side,
        lines,
        rect.px_per_mm,
        rect.slabbed,
        border_confidence=confidence,
        cut_located=not CUT_NOT_LOCATED_FLAGS.intersection(rect.flags),
    )

    path = _image_path(analysis_id, side)
    path.parent.mkdir(parents=True, exist_ok=True)
    # 4:4:4 chroma: 4:2:0 subsampling smears coloured edges, which is exactly
    # where edge/corner whitening shows.
    params = [cv2.IMWRITE_JPEG_QUALITY, 95, cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444]
    ok, encoded = cv2.imencode(".jpg", card, params)
    if not ok:
        raise OSError(f"could not write {path}")
    path.write_bytes(encoded.tobytes())

    h, w = card.shape[:2]
    return SideAnalysis(
        side=side,
        image_url=f"/uploads/grader/{analysis_id}/{side}.jpg",
        source_url=source_url,
        width=w,
        height=h,
        px_per_mm=round(rect.px_per_mm, 3),
        slabbed=rect.slabbed,
        lines=lines,
        auto_lines=lines,
        centering=centering_from_lines(lines, confidence=confidence, skew_deg=skew),
        corners=corners,
        edges=edges,
        surface=surface,
        flags=[*flags, *rect.flags, *wear_flags, *(["photo_blurry"] if is_blurry(sharp) else [])],
    )


def analyze_images(
    front: Image.Image,
    back: Image.Image | None,
    *,
    slab: Slab | None,
    analysis_id: str,
    source_urls: tuple[str | None, str | None] = (None, None),
    capture: bool = False,
) -> AnalysisResult:
    """Grade a card from its photos. CPU-heavy: call from a worker thread.

    If the "front" is recognisably a card back and the "back" isn't, the two
    are swapped (a lone back photo is graded as the back, with no front).
    The result's ``source`` is "upload"; callers analysing eBay listings set
    ``source``/``item_id``/``listing_url``/``title`` on the returned model.
    ``capture`` (phone camera shots) gates each photo: ``PhotoRejected`` names
    the slot it was shot as, even after a front/back swap.
    """
    from app.services.identification.card_back import is_card_back

    slab = slab or Slab()
    front_img: Image.Image | None = front
    back_img = back
    front_url, back_url = source_urls
    swapped: list[str] = []
    if is_card_back(front) and (back is None or not is_card_back(back)):
        front_img, back_img = back, front
        front_url, back_url = back_url, front_url
        swapped = ["front_back_swapped"]

    sides: dict[Side, SideAnalysis | None] = {"front": None, "back": None}
    shot_as: dict[Side, Side] = {"front": "back", "back": "front"} if swapped else {"front": "front", "back": "back"}
    for side, img, url in (("front", front_img, front_url), ("back", back_img, back_url)):
        if img is not None:
            sides[side] = _analyze_side(
                img,
                side,
                slab_hint=slab.slabbed,
                analysis_id=analysis_id,
                source_url=url,
                flags=swapped,
                capture=shot_as[side] if capture else None,
            )

    detected_slab = any(s is not None and s.slabbed for s in sides.values())
    slab_out = slab.model_copy(update={"slabbed": slab.slabbed or detected_slab})
    return AnalysisResult(
        id=analysis_id,
        created_at=datetime.now(UTC).isoformat(),
        source="upload",
        slab=slab_out,
        front=sides["front"],
        back=sides["back"],
        grade=estimate_grade(sides["front"], sides["back"], slab_out),
    )


def auto_centering_confidence(analysis_id: str, side: Side) -> float | None:
    """Re-measure the auto-detection confidence from the saved rectified image.

    The contract has no slot for it once a user edit sets confidence to 1.0,
    so a reset to auto lines recovers it from the image instead."""
    path = _image_path(analysis_id, side)
    try:
        data = np.fromfile(path, dtype=np.uint8)
    except OSError:
        return None
    card = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
    if card is None:
        return None
    _lines, confidence, _skew = measure_centering(card, blue_back=side == "back" and is_blue_back(card))
    return confidence


def recompute(result: AnalysisResult, *, auto_confidence: dict[Side, float] | None = None) -> AnalysisResult:
    """Re-derive centering from each side's current lines and re-run the grade.

    A side whose lines differ from its auto lines gets confidence 1.0 (a human
    set them). A side on its auto lines keeps its current confidence, or takes
    ``auto_confidence[side]`` when given (after a reset).
    """
    updated: dict[Side, SideAnalysis | None] = {}
    for name, side in (("front", result.front), ("back", result.back)):
        if side is None:
            updated[name] = None
            continue
        if side.lines != side.auto_lines:
            confidence = 1.0
        elif auto_confidence and name in auto_confidence:
            confidence = auto_confidence[name]
        else:
            confidence = side.centering.confidence
        centering = centering_from_lines(side.lines, confidence=confidence, skew_deg=side.centering.skew_deg)
        updated[name] = side.model_copy(update={"centering": centering})
    grade = estimate_grade(updated["front"], updated["back"], result.slab)
    return result.model_copy(update={"front": updated["front"], "back": updated["back"], "grade": grade})
