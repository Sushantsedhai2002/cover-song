import { useEffect, useRef } from "react";
import type { Job } from "../api";
import { ACTIVE } from "../api";

const STAGE_TEXT: Record<string, string> = {
  preparing: "Getting your voice ready…",
  separating: "Separating the vocals from the music…",
  converting: "Singing the song in your voice…",
  mixing: "Mixing your track…",
  uploading: "Finishing up…",
};

const BADGE: Record<string, string> = {
  queued: "In the queue",
  dispatched: "Starting",
  processing: "Creating",
  completed: "Ready to play",
  failed: "Needs another try",
  expired: "Expired",
};

function describe(job: Job): string {
  switch (job.status) {
    case "queued":
      return job.queue_position && job.queue_position > 1
        ? `You're number ${job.queue_position} in line. You can leave this page open or come back later.`
        : "You're next in line.";
    case "dispatched":
      return "Warming up the studio. The first cover after a quiet spell takes a little longer.";
    case "processing":
      return (job.stage && STAGE_TEXT[job.stage]) || "Creating your cover. This usually takes a few minutes.";
    case "completed":
      return "Your voice. A fresh take. Press play.";
    case "failed":
      return job.error || "Something went wrong. Please try again.";
    case "expired":
      return "This cover was deleted after the storage period. Make a new one anytime.";
  }
}

function expiry(job: Job) {
  if (!job.expires_at) return null;
  const hours = Math.max(1, Math.round((job.expires_at * 1000 - Date.now()) / 3_600_000));
  return hours >= 48 ? `${Math.round(hours / 24)} days` : `${hours} hours`;
}

export function ResultCard({ job, onDelete }: { job: Job | null; onDelete: (job: Job) => void }) {
  const player = useRef<HTMLAudioElement>(null);
  const audioUrl = job?.status === "completed" ? job.audio_url : null;

  useEffect(() => {
    if (!audioUrl) player.current?.pause();
  }, [audioUrl]);

  return (
    <section className="card result-card" aria-labelledby="result-title">
      <div className="section-heading">
        <h2 id="result-title">Your cover</h2>
        <span className={`status-badge ${job?.status ?? ""}`}>{job ? BADGE[job.status] : "Ready when you are"}</span>
      </div>
      <div className={`album-art${job && ACTIVE.has(job.status) ? " spinning" : ""}`} aria-hidden="true">
        <div className="record-disc"><div className="record-center">c.</div></div>
        <span className="album-caption">COVER STUDIO / VOL. 01</span>
      </div>
      <h3>{job ? job.song.title : "Make something that sounds like you."}</h3>
      {job?.song.artist && <p className="artist">Originally by {job.song.artist}</p>}
      <p className={`hint result-description${job?.status === "failed" ? " error" : ""}`} role="status" aria-live="polite">
        {job ? describe(job) : "Your finished cover will appear here."}
      </p>
      {job && ACTIVE.has(job.status) && <div className="processing"><span /></div>}
      {audioUrl && (
        <div className="result">
          <audio ref={player} controls preload="metadata" src={audioUrl} />
          <a className="download" href={`${audioUrl}?download=1`} download>Download MP3 ↓</a>
          <p className="footnote">Available for {expiry(job!)}, then deleted automatically.</p>
        </div>
      )}
      {job && !ACTIVE.has(job.status) && (
        <button className="text-button danger" type="button" onClick={() => onDelete(job)}>Delete this cover</button>
      )}
    </section>
  );
}
