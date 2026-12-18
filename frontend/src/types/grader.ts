/**
 * Virtual grader API shapes (backend `/api/grader`). Field names mirror the
 * JSON exactly; all pixel coordinates are in the rectified side image.
 */

export type Side = "front" | "back";

/** Axis-aligned box: left/right are x, top/bottom are y. */
export interface Box {
  readonly left: number;
  readonly top: number;
  readonly right: number;
  readonly bottom: number;
}

export interface Rect {
  readonly x: number;
  readonly y: number;
  readonly w: number;
  readonly h: number;
}

/** Outer = the card's cut edge; inner = the inside edge of the printed border. */
export interface Lines {
  readonly outer: Box;
  readonly inner: Box;
}

export type RatioPair = readonly [number, number];

export interface Centering {
  /** [left%, right%] */
  readonly lr: RatioPair;
  /** [top%, bottom%] */
  readonly tb: RatioPair;
  /** Largest of the four percentages, e.g. 57.2 means 57.2/42.8. */
  readonly worst: number;
  readonly confidence: number;
  readonly skew_deg: number;
}

export type CornerLocation = "tl" | "tr" | "br" | "bl";
export type EdgeLocation = "top" | "right" | "bottom" | "left";
export type WearLocationKey = CornerLocation | EdgeLocation;

export interface WearLocation<L extends WearLocationKey = WearLocationKey> {
  readonly location: L;
  readonly score: number;
  readonly pass_prob: number;
  readonly confidence: number;
  readonly defect_boxes: readonly Rect[];
  readonly note: string | null;
}

export interface Surface {
  readonly assessable: boolean;
  readonly score: number | null;
  readonly pass_prob: number | null;
  readonly note: string;
  readonly defect_boxes: readonly Rect[];
}

export interface SideAnalysis {
  readonly side: Side;
  readonly image_url: string;
  readonly source_url: string | null;
  readonly width: number;
  readonly height: number;
  readonly px_per_mm: number;
  readonly slabbed: boolean;
  readonly lines: Lines;
  readonly auto_lines: Lines;
  readonly centering: Centering;
  readonly corners: readonly WearLocation<CornerLocation>[];
  readonly edges: readonly WearLocation<EdgeLocation>[];
  readonly surface: Surface;
  readonly flags: readonly string[];
}

export type Criterion = "centering" | "corners" | "edges" | "surface";

export interface Subgrade {
  readonly criterion: Criterion;
  readonly side: Side;
  readonly pass_prob: number | null;
  readonly confidence: number;
  readonly detail: string;
}

export type GradeBucket = "10" | "9" | "8" | "<=7";

export type PsaGrade = 10 | 9 | 8 | 7 | 6;

export interface GradeEstimate {
  readonly p10: number;
  readonly distribution: Readonly<Record<GradeBucket, number>>;
  readonly likely_grade: GradeBucket;
  /** Half grades: 9.5 = centering is a coin flip for a 10 (PSA judges by eye). */
  readonly centering_cap: number;
  readonly limiting_factor: string;
  readonly subgrades: readonly Subgrade[];
  readonly regrade_mode: boolean;
  readonly notes: readonly string[];
}

export interface Slab {
  readonly slabbed: boolean;
  readonly company: string | null;
  readonly grade: string | null;
}

export interface AnalysisResult {
  readonly id: string;
  readonly created_at: string;
  readonly source: "upload" | "ebay";
  readonly item_id: string | null;
  readonly listing_url: string | null;
  readonly title: string | null;
  /** The slab's PSA cert, when the listing gives one. */
  readonly cert_number: string | null;
  /** eBay listing photos or PSA's own cert scans (null for uploads and older analyses). */
  readonly photo_source: "ebay" | "psa" | null;
  readonly slab: Slab;
  readonly front: SideAnalysis | null;
  readonly back: SideAnalysis | null;
  readonly grade: GradeEstimate;
}

/** POST /analyses/{id}/lines — either a manual override or a reset to auto. */
export type UpdateLinesBody =
  | { readonly side: Side; readonly outer: Box; readonly inner: Box }
  | { readonly side: Side; readonly reset: true };

export interface RegradeScanParams {
  readonly query?: string;
  readonly min_price?: number;
  readonly max_price?: number;
  readonly max_listings?: number;
  readonly rescan?: boolean;
  readonly regrade_cost?: number;
}

/** The running scan, or the latest one on record (job_id null = never scanned). */
export interface RegradeScanStatus {
  readonly running: boolean;
  readonly job_id: string | null;
  readonly query: string | null;
  readonly total: number;
  readonly done: number;
  readonly failed: number;
  readonly started_at: string | null;
  readonly finished_at: string | null;
  readonly error: string | null;
}

export interface Comps {
  readonly v10: number | null;
  readonly v9: number | null;
  readonly v8: number | null;
  readonly v10_count: number;
  readonly v9_count: number;
  readonly v8_count: number;
  readonly v10_search_url: string;
  readonly v9_search_url: string;
}

export type CandidateStatus = "new" | "dismissed" | "bought";

export interface WorstWear {
  readonly side: Side;
  readonly location: string;
  readonly pass_prob: number;
}

export interface Candidate {
  readonly item_id: string;
  readonly analysis_id: string | null;
  readonly title: string;
  readonly listing_url: string;
  readonly image_url: string | null;
  readonly price: number;
  readonly shipping: number;
  readonly total_cost: number;
  readonly company: string | null;
  readonly grade: string | null;
  readonly front_centering: Centering | null;
  readonly back_centering: Centering | null;
  readonly worst_wear: WorstWear | null;
  readonly p10: number | null;
  readonly comps: Comps | null;
  readonly ev: number | null;
  readonly dead_reason: string | null;
  readonly status: CandidateStatus;
  readonly actual_grade: string | null;
  readonly analyzed_at: string;
  /** The scan whose search last matched this listing. */
  readonly scan_id: string | null;
}

export interface CandidatePatch {
  readonly status?: CandidateStatus;
  readonly actual_grade?: string | null;
}
