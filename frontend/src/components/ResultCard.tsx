import { useEffect, useRef, useState } from "react";
import type { Job } from "../api";
import { ACTIVE } from "../api";
import type { MessageKey } from "../i18n";
import { useI18n } from "../i18n";
import { ShareVideo } from "./ShareVideo";

type Props = { job: Job | null; shareLengths: number[]; onDelete: (job: Job) => void };

export function ResultCard({ job, shareLengths, onDelete }: Props) {
  const { t, bytes, errorText } = useI18n();
  const player = useRef<HTMLAudioElement>(null);
  const [duration, setDuration] = useState<number | null>(null);
  const audioUrl = job?.status === "completed" ? job.audio_url : null;

  useEffect(() => {
    setDuration(null);
    if (!audioUrl) player.current?.pause();
  }, [audioUrl]);

  function describe(current: Job): string {
    switch (current.status) {
      case "queued":
        return current.queue_position && current.queue_position > 1
          ? t("queuePosition", { n: current.queue_position })
          : t("queueNext");
      case "dispatched":
        return t("dispatchedText");
      case "processing":
        return current.stage ? t(`stage.${current.stage}` as MessageKey) : t("processingText");
      case "completed":
        return t("completedText");
      case "failed":
        return errorText({ code: current.error_code ?? "job_failed", message: current.error ?? undefined });
      case "expired":
        return t("expiredText");
    }
  }

  function eta(current: Job): string | null {
    if (!ACTIVE.has(current.status) || current.eta_seconds === null) return null;
    const minutes = Math.round(current.eta_seconds / 60);
    return minutes < 1 ? t("etaSoon") : t("etaMinutes", { n: minutes });
  }

  function expiry(current: Job) {
    if (!current.expires_at) return null;
    const hours = Math.max(1, Math.round((current.expires_at * 1000 - Date.now()) / 3_600_000));
    return hours >= 48 ? t("days", { n: Math.round(hours / 24) }) : t("hours", { n: hours });
  }

  const remaining = job ? eta(job) : null;

  return (
    <section className="card result-card" aria-labelledby="result-title">
      <div className="section-heading">
        <h2 id="result-title">{t("yourCover")}</h2>
        <span className={`status-badge ${job?.status ?? ""}`}>
          {job ? t(`badge.${job.status}` as MessageKey) : t("badge.idle")}
        </span>
      </div>
      <div className={`album-art${job && ACTIVE.has(job.status) ? " spinning" : ""}`} aria-hidden="true">
        <div className="record-disc"><div className="record-center">c.</div></div>
        <span className="album-caption">COVER STUDIO / VOL. 01</span>
      </div>
      <h3>{job ? job.song.title : t("emptyTitle")}</h3>
      {job?.song.artist && <p className="artist">{t("originally", { artist: job.song.artist })}</p>}
      <p className={`hint result-description${job?.status === "failed" ? " error" : ""}`} role="status" aria-live="polite">
        {job ? describe(job) : t("emptyHint")}
      </p>
      {remaining && <p className="eta">{remaining}</p>}
      {job && ACTIVE.has(job.status) && <div className="processing"><span /></div>}
      {audioUrl && job && (
        <div className="result">
          <audio ref={player} controls preload="metadata" src={audioUrl}
            onLoadedMetadata={(event) => {
              const seconds = event.currentTarget.duration;
              setDuration(Number.isFinite(seconds) ? seconds : null);
            }} />
          <a className="download" href={`${audioUrl}?download=1`} download>
            {t("downloadMp3")}{job.audio_bytes ? ` · ${bytes(job.audio_bytes)}` : ""} ↓
          </a>
          <p className="footnote">{t("availableFor", { time: expiry(job) ?? "" })}</p>
          <ShareVideo job={job} duration={duration} lengths={shareLengths} player={player} />
        </div>
      )}
      {job && !ACTIVE.has(job.status) && (
        <button className="text-button danger" type="button" onClick={() => onDelete(job)}>{t("deleteCover")}</button>
      )}
    </section>
  );
}
