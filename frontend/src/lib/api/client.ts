import { getAccessToken } from "@/lib/authToken";

export const API_BASE = import.meta.env.VITE_API_BASE || "/api";

const MAX_PLAIN_BODY = 200;

function detailText(detail: unknown): string | null {
  if (typeof detail === "string") return detail || null;
  if (Array.isArray(detail)) {
    const messages = detail.flatMap((item: unknown) =>
      item && typeof item === "object" && "msg" in item && typeof item.msg === "string" ? [item.msg] : []
    );
    return messages.length > 0 ? messages.join("; ") : null;
  }
  if (detail && typeof detail === "object" && "message" in detail && typeof detail.message === "string") {
    return detail.message || null;
  }
  return null;
}

export function readableApiError(status: number, responseBody: string): string {
  try {
    const body: unknown = JSON.parse(responseBody);
    if (body && typeof body === "object" && "detail" in body) {
      const text = detailText(body.detail);
      if (text) return text;
    }
  } catch {}
  const text = responseBody.trim();
  if (text && text.length <= MAX_PLAIN_BODY && !text.startsWith("<") && !text.startsWith("{")) return text;
  return `Request failed (error ${status})`;
}

export class ApiError extends Error {
  readonly status: number;
  readonly responseBody: string;

  constructor(status: number, responseBody: string) {
    super(readableApiError(status, responseBody));
    this.name = "ApiError";
    this.status = status;
    this.responseBody = responseBody;
  }
}

export async function authFetch(url: string, options?: RequestInit): Promise<Response> {
  const token = getAccessToken();
  const headers = new Headers(options?.headers);
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  return fetch(url, { ...options, headers });
}

export async function handleResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const text = await response.text();
    throw new ApiError(response.status, text);
  }
  return response.json();
}
