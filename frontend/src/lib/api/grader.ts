import { getAccessToken } from "@/lib/authToken";
import type {
  AnalysisResult,
  Candidate,
  CandidatePatch,
  RegradeScanParams,
  RegradeScanStatus,
  UpdateLinesBody,
} from "@/types/grader";
import { API_BASE, ApiError, authFetch, handleResponse } from "./client";

const GRADER = `${API_BASE}/grader`;

const jsonInit = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export interface AnalyzePhotosInput {
  front: File;
  back?: File | null;
  /** Only for cards already in a slab ("PSA" | "BGS" | "CGC"). */
  slabCompany?: string | null;
  slabGrade?: string | null;
  /**
   * Shot with the phone camera: the server rejects an unusable photo (card not
   * found, blurry, glare) with a 422 whose message starts "Front photo:" or
   * "Back photo:", instead of grading it.
   */
  camera?: boolean;
  /** Upload progress, 0..1; reaches 1 when the server starts analysing. */
  onUploadProgress?: (fraction: number) => void;
}

/** Grade uploaded photos. Files go up at full resolution — wear needs every pixel. */
export async function analyzePhotos({
  front,
  back,
  slabCompany,
  slabGrade,
  camera,
  onUploadProgress,
}: AnalyzePhotosInput) {
  const form = new FormData();
  form.append("front", front);
  if (back) form.append("back", back);
  if (slabCompany) form.append("slab_company", slabCompany);
  if (slabGrade) form.append("slab_grade", slabGrade);
  if (camera) form.append("camera", "true");
  if (onUploadProgress) return postFormWithProgress<AnalysisResult>(`${GRADER}/analyze`, form, onUploadProgress);
  const resp = await authFetch(`${GRADER}/analyze`, { method: "POST", body: form });
  return handleResponse<AnalysisResult>(resp);
}

/**
 * POST a form via XHR — fetch can't report upload progress — with the same
 * auth header and error contract (ApiError) as authFetch + handleResponse.
 */
function postFormWithProgress<T>(url: string, form: FormData, onProgress: (fraction: number) => void): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    const token = getAccessToken();
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total);
    };
    xhr.upload.onload = () => onProgress(1);
    xhr.onload = () => {
      if (xhr.status < 200 || xhr.status >= 300) {
        reject(new ApiError(xhr.status, xhr.responseText));
        return;
      }
      try {
        resolve(JSON.parse(xhr.responseText));
      } catch {
        reject(new ApiError(xhr.status, "Unreadable response from the server"));
      }
    };
    xhr.onerror = () => reject(new Error("Upload failed — check the connection and try again"));
    xhr.send(form);
  });
}

/** Grade the photos of an eBay listing. */
export async function analyzeEbay(url: string) {
  const resp = await authFetch(`${GRADER}/analyze-ebay`, jsonInit("POST", { url }));
  return handleResponse<AnalysisResult>(resp);
}

export async function getAnalysis(id: string) {
  const resp = await authFetch(`${GRADER}/analyses/${encodeURIComponent(id)}`);
  return handleResponse<AnalysisResult>(resp);
}

/** Override one side's centering lines (or reset them); returns the re-graded analysis. */
export async function updateLines(id: string, body: UpdateLinesBody) {
  const resp = await authFetch(`${GRADER}/analyses/${encodeURIComponent(id)}/lines`, jsonInit("POST", body));
  return handleResponse<AnalysisResult>(resp);
}

/** Start a background PSA 9 regrade scan. Rejects with ApiError 409 if one is running. */
export async function startRegradeScan(params: RegradeScanParams) {
  const resp = await authFetch(`${GRADER}/regrade-scan`, jsonInit("POST", params));
  return handleResponse<{ job_id: string }>(resp);
}

export async function getRegradeScanStatus() {
  const resp = await authFetch(`${GRADER}/regrade-scan/status`);
  return handleResponse<RegradeScanStatus>(resp);
}

/** Every candidate (the finder sorts and filters them client-side). */
export async function listRegradeCandidates({ includeDismissed }: { includeDismissed: boolean }) {
  const params = new URLSearchParams({ include_dismissed: String(includeDismissed) });
  const resp = await authFetch(`${GRADER}/regrade-candidates?${params}`);
  return handleResponse<{ candidates: Candidate[] }>(resp);
}

export async function updateRegradeCandidate(itemId: string, patch: CandidatePatch) {
  const resp = await authFetch(`${GRADER}/regrade-candidates/${encodeURIComponent(itemId)}`, jsonInit("PATCH", patch));
  return handleResponse<Candidate>(resp);
}
