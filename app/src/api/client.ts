import type {
  ExploreRequest,
  ExploreResponse,
  HealthStatus,
} from "@/domain/types";

const BASE_URL = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

/** A refusal or failure of the API, already worded for the reader. */
export class ApiError extends Error {}

async function apiFetch(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${BASE_URL}${path}`, init);
  } catch (error) {
    if (init?.signal?.aborted) throw error;
    throw new ApiError("The CDN Explorer server cannot be reached.");
  }
  if (!response.ok) throw new ApiError(await describeFailure(response));
  return response;
}

async function describeFailure(response: Response): Promise<string> {
  const body: unknown = await response.json().catch(() => null);
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (response.status === 422) return "This address is not valid. It must start with http:// or https://.";
  if (response.status === 502) return "The remote site did not answer correctly.";
  if (response.status < 500 && typeof detail === "string") return detail;
  return `The server failed to answer (error ${response.status}).`;
}

export async function fetchHealth(): Promise<HealthStatus> {
  const response = await fetch(`${BASE_URL}/health`);
  if (!response.ok) {
    throw new Error(`Health check failed (${response.status})`);
  }
  return response.json() as Promise<HealthStatus>;
}

export async function exploreUrl(
  req: ExploreRequest,
): Promise<ExploreResponse> {
  const response = await apiFetch("/api/explore", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
  return response.json() as Promise<ExploreResponse>;
}

/** Fetch one file completely, so that a failure is known before anything is saved. */
export async function fetchFile(fileUrl: string, signal: AbortSignal): Promise<Blob> {
  const response = await apiFetch(`/api/download?url=${encodeURIComponent(fileUrl)}`, { signal });
  return response.blob();
}
