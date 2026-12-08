export type LyricLine = { t: number; text: string };

/** A short part of the song to listen to and sing along with (see tools/make_guides.py). */
export type Guide = { start: number; seconds: number; lines: LyricLine[] };

export type Song = { id: string; title: string; artist: string; guide: Guide | null };

export type JobStatus = "queued" | "dispatched" | "processing" | "completed" | "failed" | "expired";
export type Stage = "preparing" | "separating" | "converting" | "mixing" | "uploading";

export type Job = {
  id: string;
  song: Song;
  status: JobStatus;
  stage: Stage | null;
  error: string | null;
  error_code: string | null;
  created_at: number;
  finished_at: number | null;
  audio_url: string | null;
  audio_bytes: number | null;
  expires_at: number | null;
  queue_position: number | null;
  eta_seconds: number | null;
};

export type StudioConfig = {
  turnstile_site_key: string | null;
  turnstile_action: string;
  max_upload_bytes: number;
  min_reference_seconds: number;
  max_reference_seconds: number;
  result_retention_hours: number;
  share_lengths: number[];
};

export type ShareVideo = { video_url: string; bytes: number; start: number; seconds: number };

export const ACTIVE: ReadonlySet<JobStatus> = new Set(["queued", "dispatched", "processing"]);

/** `code` and `params` let the UI show the error in the visitor's language (see i18n.tsx). */
export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string,
              readonly params?: Record<string, string | number>) {
    super(message);
  }
}

// Every state-changing request carries this header. Browsers cannot send it cross-site
// without a CORS preflight, which the backend never approves.
const APP_HEADER = { "X-Cover-Studio": "1" };

type ErrorBody = { error?: string; code?: string; params?: Record<string, string | number> };

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, { ...init, credentials: "same-origin", cache: "no-store" });
  } catch {
    throw new ApiError("We couldn't reach the studio. Check your connection and try again.", 0, "network");
  }
  if (response.status === 204) return undefined as T;
  let data: unknown = null;
  try {
    data = await response.json();
  } catch {
    // Non-JSON error page from a proxy.
  }
  if (!response.ok) {
    const body = (data as ErrorBody | null) ?? {};
    throw new ApiError(body.error || `The studio returned an error (${response.status}). Please try again.`,
      response.status, body.code ?? (response.status >= 500 ? "server_error" : undefined), body.params);
  }
  return data as T;
}

export const guideUrl = (songId: string, kind: "vocal" | "karaoke") =>
  `/api/songs/${encodeURIComponent(songId)}/guide/${kind}`;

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
  makeVideo: (id: string, start: number, seconds: number, lang: string) =>
    request<ShareVideo>(`/api/jobs/${encodeURIComponent(id)}/video`, {
      method: "POST",
      body: JSON.stringify({ start, seconds, lang }),
      headers: { ...APP_HEADER, "Content-Type": "application/json" },
    }),
};
