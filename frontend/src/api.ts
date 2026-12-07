export type Song = { id: string; title: string; artist: string };

export type JobStatus = "queued" | "dispatched" | "processing" | "completed" | "failed" | "expired";
export type Stage = "preparing" | "separating" | "converting" | "mixing" | "uploading";

export type Job = {
  id: string;
  song: Song;
  status: JobStatus;
  stage: Stage | null;
  error: string | null;
  created_at: number;
  finished_at: number | null;
  audio_url: string | null;
  expires_at: number | null;
  queue_position: number | null;
};

export type StudioConfig = {
  turnstile_site_key: string | null;
  turnstile_action: string;
  max_upload_bytes: number;
  min_reference_seconds: number;
  max_reference_seconds: number;
  result_retention_hours: number;
};

export const ACTIVE: ReadonlySet<JobStatus> = new Set(["queued", "dispatched", "processing"]);

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

// Every state-changing request carries this header. Browsers cannot send it cross-site
// without a CORS preflight, which the backend never approves.
const APP_HEADER = { "X-Cover-Studio": "1" };

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, { ...init, credentials: "same-origin", cache: "no-store" });
  } catch {
    throw new ApiError("We couldn't reach the studio. Check your connection and try again.", 0);
  }
  if (response.status === 204) return undefined as T;
  let data: unknown = null;
  try {
    data = await response.json();
  } catch {
    // Non-JSON error page from a proxy.
  }
  if (!response.ok) {
    const message = (data as { error?: string } | null)?.error;
    throw new ApiError(message || `The studio returned an error (${response.status}). Please try again.`, response.status);
  }
  return data as T;
}

export const api = {
  config: () => request<StudioConfig>("/api/config"),
  songs: () => request<{ songs: Song[] }>("/api/songs").then((r) => r.songs),
  jobs: () => request<{ jobs: Job[] }>("/api/jobs").then((r) => r.jobs),
  job: (id: string) => request<Job>(`/api/jobs/${encodeURIComponent(id)}`),
  remove: (id: string) =>
    request<void>(`/api/jobs/${encodeURIComponent(id)}`, { method: "DELETE", headers: APP_HEADER }),
  create: (songId: string, audio: Blob, turnstileToken: string | null) =>
    request<Job>(`/api/jobs?song_id=${encodeURIComponent(songId)}`, {
      method: "POST",
      body: audio,
      headers: {
        ...APP_HEADER,
        "Content-Type": audio.type || "application/octet-stream",
        "X-Voice-Consent": "own-voice",
        ...(turnstileToken ? { "X-Turnstile-Token": turnstileToken } : {}),
      },
    }),
};
