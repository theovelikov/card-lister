import { getAccessToken } from "@/lib/authToken";

export const API_BASE = import.meta.env.VITE_API_BASE || "/api";

export class ApiError extends Error {
  readonly status: number;
  readonly responseBody: string;

  constructor(status: number, responseBody: string) {
    super(`API error ${status}${responseBody ? `: ${responseBody}` : ""}`);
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
