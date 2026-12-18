"""PSA grade estimate from per-side measurements.

``estimate_grade`` turns centering ratios, per-location wear scores and surface
reads into P(PSA 10), a 10/9/8/<=7 distribution and a human-readable limiting
factor. Every component is a pass probability; P(10) is their product. Low
confidence never reads as "clean": each observed pass probability is shrunk
toward an unseen prior by (1 - confidence), so a blurry photo can't earn a
high P(10) just because nothing was visible.

All knobs live on ``GraderThresholds``. They are priors, not a calibration —
recalibrate once real submission outcomes are recorded.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from app.models.grader import (
    Centering,
    GradeBucket,
    GradeEstimate,
    Lines,
    Side,
    SideAnalysis,
    Slab,
    Subgrade,
    WearLocation,
)

Level = Literal["10", "9", "8"]
WearKind = Literal["corner", "edge"]

LOCATION_NAMES = {
    "tl": "top-left",
    "tr": "top-right",
    "br": "bottom-right",
    "bl": "bottom-left",
    "top": "top",
    "right": "right",
    "bottom": "bottom",
    "left": "left",
}


@dataclass(frozen=True)
class GraderThresholds:
    """Every tunable constant of the grade model."""

    # PSA centering limits (post-2025): the heavy side may be at most this %
    # for the grade. Back limits are far looser than front limits.
    front_limit_10: float = 55.0
    front_limit_9: float = 60.0
    front_limit_8: float = 65.0
    front_limit_7: float = 70.0
    back_limit_10: float = 75.0
    back_limit_9: float = 90.0
    back_limit_8: float = 90.0
    back_limit_7: float = 90.0

    # Centering uncertainty: our line placement is good to ~2 px, which in
    # ratio points is (2 / border px) * 50, inflated by 1/confidence; the
    # human grader's own eyeballing adds ~1 point. Confidence is floored so
    # a failed detection gives a wide-but-finite sigma.
    centering_line_px: float = 2.0
    centering_sigma_grader: float = 1.0
    min_centering_confidence: float = 0.1

    # Wear logistic: p_pass = 1 / (1 + exp(k * (score - mid))). Scores are
    # 0..1 severities from wear.py; a 10 tolerates almost nothing (mid 0.35),
    # a 9 a minor flaw, an 8 visible wear.
    wear_logistic_k: float = 12.0
    corner_mid_10: float = 0.35
    corner_mid_9: float = 0.6
    corner_mid_8: float = 0.8
    edge_mid_10: float = 0.35
    edge_mid_9: float = 0.6
    edge_mid_8: float = 0.8

    # What a location we can't really see passes at, per level. Shrinkage is
    # p = conf * p_obs + (1 - conf) * prior, so low resolution pulls every
    # location toward these instead of toward "clean".
    unseen_prior_10: float = 0.9
    unseen_prior_9: float = 0.97
    unseen_prior_8: float = 0.99

    # Back surface (reference-diff line marks): same logistic on its score.
    surface_mid_10: float = 0.3
    surface_mid_9: float = 0.6
    surface_mid_8: float = 0.8

    # Front surface (scratches, print lines, dents) isn't judged from photos;
    # this is the share of otherwise-clean raw cards whose front surface
    # holds up at each level.
    front_surface_prior_10: float = 0.85
    front_surface_prior_9: float = 0.95
    front_surface_prior_8: float = 0.98

    # A side with no photo: applied once each to centering, wear and surface.
    missing_back_prior: float = 0.95
    missing_back_prior_lower: float = 0.99
    missing_front_prior: float = 0.5

    unread_wear_prior: float = 0.95
    unread_wear_prior_lower: float = 0.99

    # Share of PSA 9s that come back 10 on a resubmission, before our read.
    regrade_base_rate: float = 0.25

    # Below this px/mm hairline whitening (~0.1 mm) is invisible; noted.
    low_res_px_per_mm: float = 12.0


DEFAULT_THRESHOLDS = GraderThresholds()


def _phi(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _logistic(score: float, mid: float, k: float) -> float:
    return 1.0 / (1.0 + math.exp(k * (score - mid)))


def _unseen_prior(level: Level, th: GraderThresholds) -> float:
    return {"10": th.unseen_prior_10, "9": th.unseen_prior_9, "8": th.unseen_prior_8}[level]


def location_pass_prob(
    kind: WearKind, score: float, confidence: float, th: GraderThresholds = DEFAULT_THRESHOLDS, level: Level = "10"
) -> float:
    """P(a corner/edge meets ``level``), shrunk toward the unseen prior by (1 - confidence)."""
    mids = {
        "corner": {"10": th.corner_mid_10, "9": th.corner_mid_9, "8": th.corner_mid_8},
        "edge": {"10": th.edge_mid_10, "9": th.edge_mid_9, "8": th.edge_mid_8},
    }
    p_obs = _logistic(score, mids[kind][level], th.wear_logistic_k)
    return confidence * p_obs + (1.0 - confidence) * _unseen_prior(level, th)


def surface_pass_prob(
    score: float, confidence: float, th: GraderThresholds = DEFAULT_THRESHOLDS, level: Level = "10"
) -> float:
    """P(an assessable (back) surface meets ``level``)."""
    mid = {"10": th.surface_mid_10, "9": th.surface_mid_9, "8": th.surface_mid_8}[level]
    p_obs = _logistic(score, mid, th.wear_logistic_k)
    return confidence * p_obs + (1.0 - confidence) * _unseen_prior(level, th)


def _borders(lines: Lines) -> tuple[float, float]:
    """Mean border width in px along x (left/right) and y (top/bottom)."""
    o, i = lines.outer, lines.inner
    return 0.5 * ((i.left - o.left) + (o.right - i.right)), 0.5 * ((i.top - o.top) + (o.bottom - i.bottom))


def _worst_axis(c: Centering) -> Literal["lr", "tb"]:
    return "lr" if max(c.lr) >= max(c.tb) else "tb"


def _centering_sigma(side: SideAnalysis, th: GraderThresholds) -> float:
    border_x, border_y = _borders(side.lines)
    border = border_x if _worst_axis(side.centering) == "lr" else border_y
    conf = max(side.centering.confidence, th.min_centering_confidence)
    sigma_line = (th.centering_line_px / max(border, 1.0)) * 50.0 / conf
    return math.hypot(sigma_line, th.centering_sigma_grader)


def _limit(side: Side, grade: int, th: GraderThresholds) -> float:
    """PSA max heavy-side % for ``grade`` (10/9/8/7) on ``side``."""
    limits = {
        "front": {10: th.front_limit_10, 9: th.front_limit_9, 8: th.front_limit_8, 7: th.front_limit_7},
        "back": {10: th.back_limit_10, 9: th.back_limit_9, 8: th.back_limit_8, 7: th.back_limit_7},
    }
    return limits[side][grade]


def centering_pass_prob(side: SideAnalysis, level: Level, th: GraderThresholds = DEFAULT_THRESHOLDS) -> float:
    """P(this side's true centering is within the PSA limit for ``level``)."""
    return _phi((_limit(side.side, int(level), th) - side.centering.worst) / _centering_sigma(side, th))


# Centering verdict bands on P(within the PSA limit): graders judge by eye,
# so a measurement within line error of the limit is a coin flip, not a cap.
CENTERING_CLEAR = 0.8
CENTERING_MARGINAL = 0.2


def centering_cap(
    front: SideAnalysis | None, back: SideAnalysis | None, th: GraderThresholds = DEFAULT_THRESHOLDS
) -> float:
    """Highest PSA grade centering supports, in half grades.

    A whole grade (10, 9, 8, 7, else 6) when both sides clearly pass its limit;
    ``grade - 0.5`` when the worse side is a coin flip for it (e.g. 44/56 with
    ±3.7 points of line error reads 9.5: "borderline for a 10")."""
    sides = [s for s in (front, back) if s is not None]
    for grade in (10, 9, 8, 7):
        p = min((centering_pass_prob(s, str(grade), th) for s in sides), default=1.0)  # type: ignore[arg-type]
        if p >= CENTERING_CLEAR:
            return float(grade)
        if p >= CENTERING_MARGINAL:
            return grade - 0.5
    return 6.0


@dataclass(frozen=True)
class _Component:
    label: str  # human phrasing when this component limits the grade
    p10: float
    p9: float
    p8: float


def _ratio_text(pair: tuple[float, float]) -> str:
    return f"{round(pair[0])}/{round(pair[1])}"


def _side_components(side: SideAnalysis, th: GraderThresholds) -> list[_Component]:
    name = side.side.capitalize()
    c = side.centering
    axis = _worst_axis(c)
    lim = _limit(side.side, 10, th)
    axis_label = "L/R" if axis == "lr" else "T/B"
    comps = [
        _Component(
            f"{name} {axis_label} {_ratio_text(c.lr if axis == 'lr' else c.tb)} "
            f"(PSA 10 needs ≤{lim:.0f}/{100 - lim:.0f})",
            *(centering_pass_prob(side, lvl, th) for lvl in ("10", "9", "8")),
        )
    ]
    unread = [kind for kind, locs in (("corners", side.corners), ("edges", side.edges)) if _unread(locs)]
    if unread:
        comps.append(
            _Component(
                f"{name} {' and '.join(unread)} not read",
                th.unread_wear_prior,
                th.unread_wear_prior_lower,
                th.unread_wear_prior_lower,
            )
        )
    for kind, locs in (("corner", side.corners), ("edge", side.edges)):
        if _unread(locs):
            continue
        for loc in locs:
            where = f"{name} {LOCATION_NAMES[loc.location]} {kind}"
            if loc.score >= 0.1:
                label = f"{where} whitening"
            elif loc.confidence < 0.5:
                label = f"{where} not resolvable at this resolution"
            else:
                label = where
            comps.append(
                _Component(
                    label, *(location_pass_prob(kind, loc.score, loc.confidence, th, lvl) for lvl in ("10", "9", "8"))
                )
            )
    s = side.surface
    if s.assessable and s.score is not None:
        conf = _mean_confidence([*side.corners, *side.edges])
        comps.append(
            _Component(
                f"{name} surface marks",
                *(surface_pass_prob(s.score, conf, th, lvl) for lvl in ("10", "9", "8")),
            )
        )
    else:
        comps.append(
            _Component(
                f"{name} surface can't be verified from photos",
                th.front_surface_prior_10,
                th.front_surface_prior_9,
                th.front_surface_prior_8,
            )
        )
    return comps


def _unread(locs: list[WearLocation]) -> bool:
    return bool(locs) and all(loc.confidence == 0 for loc in locs)


def _mean_confidence(locs: Iterable[WearLocation]) -> float:
    confs = [loc.confidence for loc in locs]
    return sum(confs) / len(confs) if confs else 0.0


def _subgrades(side: SideAnalysis, th: GraderThresholds) -> list[Subgrade]:
    c = side.centering
    out = [
        Subgrade(
            criterion="centering",
            side=side.side,
            pass_prob=round(centering_pass_prob(side, "10", th), 4),
            confidence=c.confidence,
            detail=f"L/R {_ratio_text(c.lr)} · T/B {_ratio_text(c.tb)}",
        )
    ]
    for criterion, kind, locs in (("corners", "corner", side.corners), ("edges", "edge", side.edges)):
        passes = [(location_pass_prob(kind, loc.score, loc.confidence, th), loc) for loc in locs]
        if not passes:
            continue
        if _unread(locs):
            out.append(
                Subgrade(
                    criterion=criterion,
                    side=side.side,
                    pass_prob=None,
                    confidence=0.0,
                    detail="not read (card edge not located)",
                )
            )
            continue
        p_min, worst = min(passes, key=lambda pl: pl[0])
        detail = "nothing detected"
        if worst.score >= 0.1:
            detail = f"worst: {LOCATION_NAMES[worst.location]} (score {worst.score:.2f})"
        out.append(
            Subgrade(
                criterion=criterion,
                side=side.side,
                pass_prob=round(p_min, 4),
                confidence=round(_mean_confidence(locs), 3),
                detail=detail,
            )
        )
    s = side.surface
    out.append(
        Subgrade(
            criterion="surface",
            side=side.side,
            pass_prob=round(s.pass_prob, 4) if s.assessable and s.pass_prob is not None else None,
            confidence=round(_mean_confidence([*side.corners, *side.edges]), 3) if s.assessable else 0.0,
            detail=s.note,
        )
    )
    return out


# Auto-detected centering below this confidence gets a "verify the lines" note.
LOW_CENTERING_CONFIDENCE = 0.5


def estimate_grade(
    front: SideAnalysis | None,
    back: SideAnalysis | None,
    slab: Slab | None,
    th: GraderThresholds = DEFAULT_THRESHOLDS,
) -> GradeEstimate:
    """Combine both sides into a PSA grade estimate; see the module docstring."""
    comps: list[_Component] = []
    notes: list[str] = []
    subgrades: list[Subgrade] = []
    for side in (front, back):
        if side is not None:
            comps.extend(_side_components(side, th))
            subgrades.extend(_subgrades(side, th))
            if side.px_per_mm < th.low_res_px_per_mm:
                notes.append(
                    f"{side.side.capitalize()} photo is {side.px_per_mm:.1f} px/mm — hairline whitening "
                    "isn't visible at that resolution, so wear is treated as unverified, not clean"
                )
            if side.centering.confidence < LOW_CENTERING_CONFIDENCE:
                notes.append(
                    f"{side.side.capitalize()} centering is low-confidence "
                    f"({side.centering.confidence:.2f}) — verify the lines"
                )
            if "card_not_located_in_slab" in side.flags:
                notes.append(
                    f"{side.side.capitalize()}: the card's edges weren't clearly found inside the slab — "
                    "check the crop before trusting centering"
                )
            if "card_not_detected" in side.flags:
                notes.append(f"{side.side.capitalize()}: card outline not found — whole photo used as the card")
            if "photo_blurry" in side.flags:
                notes.append(f"{side.side.capitalize()} photo looks out of focus — fine whitening may be missed")
            if "card_cut_off" in side.flags:
                notes.append(
                    f"{side.side.capitalize()}: part of the card is outside the photo — retake it fully in frame"
                )
    if back is None:
        notes.append("No back photo — back centering, wear and surface use a prior")
        missing = th.missing_back_prior
        lower = th.missing_back_prior_lower
        comps.extend(_Component("No back photo", missing, lower, lower) for _ in range(3))
    if front is None:
        notes.append("No front photo — the front can't be graded")
        p = th.missing_front_prior
        comps.append(_Component("No front photo", p, p, p))

    p10 = math.prod(c.p10 for c in comps)
    s9 = math.prod(c.p9 for c in comps)
    s8 = math.prod(c.p8 for c in comps)

    regrade = slab is not None and (slab.company or "").upper() == "PSA" and (slab.grade or "").strip() in {"9", "9.0"}
    if regrade:
        # A PSA 9 already failed a 10 once: by definition a grader saw at least
        # one flaw. The flaw we can't see in photos is most often surface
        # (print lines, light scratches, dents under the slab plastic), so a
        # clean read only lifts the card from "a 9" to "one of the 9s that
        # might cross on a resubmission" — scale by the base crossover rate.
        p10 *= th.regrade_base_rate
        notes.append("Regrade probability is an uncalibrated prior until actual regrade outcomes are recorded")

    p9 = (1.0 - p10) * s9
    p8 = (1.0 - p10) * (1.0 - s9) * s8
    raw: dict[GradeBucket, float] = {"10": p10, "9": p9, "8": p8, "<=7": max(0.0, 1.0 - p10 - p9 - p8)}
    total = sum(raw.values())
    distribution: dict[GradeBucket, float] = {k: round(v / total, 4) for k, v in raw.items()}
    distribution["<=7"] = round(max(0.0, 1.0 - distribution["10"] - distribution["9"] - distribution["8"]), 4)
    likely: GradeBucket = max(distribution, key=lambda k: distribution[k])

    limiting = min(comps, key=lambda c: c.p10).label if comps else "Nothing to grade"
    return GradeEstimate(
        p10=round(p10, 4),
        distribution=distribution,
        likely_grade=likely,
        centering_cap=centering_cap(front, back, th),
        limiting_factor=limiting,
        subgrades=subgrades,
        regrade_mode=regrade,
        notes=notes,
    )
