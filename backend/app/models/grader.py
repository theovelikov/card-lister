"""Virtual PSA grader API models.

Mirrors the grader API contract shared with the frontend field-for-field
(snake_case JSON). All geometry is in rectified-image pixels: the card is
perspective-warped to a portrait image whose edges coincide with the card cut.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Side = Literal["front", "back"]
CornerName = Literal["tl", "tr", "br", "bl"]
EdgeName = Literal["top", "right", "bottom", "left"]
LocationName = Literal["tl", "tr", "br", "bl", "top", "right", "bottom", "left"]
GradeBucket = Literal["10", "9", "8", "<=7"]
Criterion = Literal["centering", "corners", "edges", "surface"]


class Box(BaseModel):
    """Axis-aligned box; left/right are x, top/bottom are y."""

    left: float
    top: float
    right: float
    bottom: float


class Rect(BaseModel):
    x: float
    y: float
    w: float
    h: float


class Lines(BaseModel):
    """Centering lines: the card cut (outer) and the printed border's inner edge."""

    outer: Box
    inner: Box


class Centering(BaseModel):
    lr: tuple[float, float]
    tb: tuple[float, float]
    worst: float
    confidence: float
    skew_deg: float


class WearLocation(BaseModel):
    location: LocationName
    score: float
    pass_prob: float
    confidence: float
    defect_boxes: list[Rect] = Field(default_factory=list)
    note: str | None = None


class Surface(BaseModel):
    assessable: bool
    score: float | None
    pass_prob: float | None
    note: str
    defect_boxes: list[Rect] = Field(default_factory=list)


class SideAnalysis(BaseModel):
    side: Side
    image_url: str
    source_url: str | None
    width: int
    height: int
    px_per_mm: float
    slabbed: bool
    lines: Lines
    auto_lines: Lines
    centering: Centering
    corners: list[WearLocation]
    edges: list[WearLocation]
    surface: Surface
    flags: list[str] = Field(default_factory=list)


class Subgrade(BaseModel):
    criterion: Criterion
    side: Side
    pass_prob: float | None
    confidence: float
    detail: str


class GradeEstimate(BaseModel):
    p10: float
    distribution: dict[GradeBucket, float]
    likely_grade: GradeBucket
    centering_cap: float  # half grades: 9.5 = borderline for a 10 (see grade.centering_cap)
    limiting_factor: str
    subgrades: list[Subgrade]
    regrade_mode: bool
    notes: list[str] = Field(default_factory=list)


class Slab(BaseModel):
    slabbed: bool = False
    company: str | None = None
    grade: str | None = None


class AnalysisResult(BaseModel):
    id: str
    created_at: str
    source: Literal["upload", "ebay"]
    item_id: str | None = None
    listing_url: str | None = None
    title: str | None = None
    cert_number: str | None = None  # the slab's PSA cert, when the listing gives one
    photo_source: Literal["ebay", "psa"] | None = None  # eBay listing photos or PSA's own cert scans
    slab: Slab
    front: SideAnalysis | None
    back: SideAnalysis | None
    grade: GradeEstimate


class LinesUpdate(BaseModel):
    """Body of ``POST /api/grader/analyses/{id}/lines``: move lines, or reset to auto."""

    side: Side
    outer: Box | None = None
    inner: Box | None = None
    reset: bool = False


CandidateStatus = Literal["new", "dismissed", "bought"]


class AnalyzeEbayRequest(BaseModel):
    """Body of ``POST /api/grader/analyze-ebay``: a listing URL or bare item id."""

    url: str


class Comps(BaseModel):
    """Active-listing comp values per PSA grade (None when too few comps)."""

    v10: float | None = None
    v9: float | None = None
    v8: float | None = None
    v10_count: int = 0
    v9_count: int = 0
    v8_count: int = 0
    v10_search_url: str
    v9_search_url: str


class WorstWear(BaseModel):
    side: Side
    location: str
    pass_prob: float


class Candidate(BaseModel):
    """A scanned PSA 9 listing, ranked by expected regrade profit (``ev``)."""

    item_id: str
    analysis_id: str | None
    title: str
    listing_url: str
    image_url: str | None
    price: float
    shipping: float
    total_cost: float
    company: str | None
    grade: str | None
    front_centering: Centering | None
    back_centering: Centering | None
    worst_wear: WorstWear | None
    p10: float | None
    comps: Comps | None
    ev: float | None
    dead_reason: str | None
    status: CandidateStatus
    actual_grade: str | None
    analyzed_at: str
    scan_id: str | None  # the scan whose search last matched this listing


class CandidateList(BaseModel):
    candidates: list[Candidate]


class CandidatePatch(BaseModel):
    """``PATCH /regrade-candidates/{item_id}``: an absent field is left alone; ``actual_grade: null`` clears it."""

    status: CandidateStatus | None = None
    actual_grade: str | None = None


class RegradeScanRequest(BaseModel):
    query: str = "pokemon psa 9"
    min_price: float = Field(20, ge=0)
    max_price: float = Field(500, gt=0)
    max_listings: int = Field(200, ge=1, le=1000)
    rescan: bool = False
    regrade_cost: float = Field(40, ge=0)


class RegradeScanStarted(BaseModel):
    job_id: str


class RegradeScanStatus(BaseModel):
    """The current scan, or the latest one when none ran since the backend started."""

    running: bool = False
    job_id: str | None = None
    query: str | None = None
    total: int = 0
    done: int = 0
    failed: int = 0
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None
