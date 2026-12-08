import { useEffect, useRef, useState } from "react";
import type { RefObject } from "react";
import type { Job, ShareVideo as Video } from "../api";
import { api } from "../api";
import { useI18n } from "../i18n";

type Props = {
  job: Job;
  duration: number | null;
  lengths: number[];
  player: RefObject<HTMLAudioElement | null>;
};

const DEFAULT_LENGTH = 30;

/** Pick a stretch of the finished cover and turn it into a 9:16 video to post or send. */
export function ShareVideo({ job, duration, lengths, player }: Props) {
  const { t, lang, clock, bytes, errorText } = useI18n();
  const [seconds, setSeconds] = useState(lengths.includes(DEFAULT_LENGTH) ? DEFAULT_LENGTH : lengths[0] ?? 30);
  // Start at the part people sang along with: the clearest, most recognisable stretch.
  const [start, setStart] = useState(Math.max(0, (job.song.guide?.start ?? 30) - 2));
  const [previewing, setPreviewing] = useState(false);
  const [making, setMaking] = useState(false);
  const [video, setVideo] = useState<Video | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState("");
  const previewEnd = useRef(0);

  const maxStart = duration ? Math.max(0, Math.floor(duration - seconds)) : 0;
  const clampedStart = Math.min(start, maxStart);

  // A different cover on screen: start over.
  useEffect(() => {
    setVideo(null);
    setFile(null);
    setError("");
    setStart(Math.max(0, (job.song.guide?.start ?? 30) - 2));
  }, [job.id, job.song.guide?.start]);

  // Stop the preview at the end of the chosen stretch.
  useEffect(() => {
    const audio = player.current;
    if (!audio || !previewing) return;
    const check = () => {
      if (audio.currentTime >= previewEnd.current) {
        audio.pause();
      }
    };
    const stop = () => setPreviewing(false);
    audio.addEventListener("timeupdate", check);
    audio.addEventListener("pause", stop);
    return () => {
      audio.removeEventListener("timeupdate", check);
      audio.removeEventListener("pause", stop);
    };
  }, [previewing, player]);

  function togglePreview() {
    const audio = player.current;
    if (!audio) return;
    if (previewing) {
      audio.pause();
      return;
    }
    audio.currentTime = clampedStart;
    previewEnd.current = clampedStart + seconds;
    audio.play().then(() => setPreviewing(true)).catch(() => undefined);
  }

  async function make() {
    player.current?.pause();
    setMaking(true);
    setError("");
    setVideo(null);
    setFile(null);
    try {
      const made = await api.makeVideo(job.id, clampedStart, seconds, lang);
      setVideo(made);
      // Fetch it now so the Share button can open the share sheet straight away:
      // browsers only allow that right after a tap.
      if (typeof navigator.canShare === "function") {
        const response = await fetch(made.video_url, { credentials: "same-origin" });
        if (response.ok) {
          const shared = new File([await response.blob()], `${job.song.id}-my-cover.mp4`, { type: "video/mp4" });
          if (navigator.canShare({ files: [shared] })) setFile(shared);
        }
      }
    } catch (failure) {
      setError(errorText(failure));
    } finally {
      setMaking(false);
    }
  }

  async function share() {
    if (!file) return;
    try {
      await navigator.share({ files: [file], text: `${t("shareText", { title: job.song.title })} ${location.origin}` });
    } catch {
      // Closing the share sheet is not an error.
    }
  }

  if (!duration || duration < 10) return null;

  return (
    <section className="share" aria-labelledby="share-title">
      <h4 id="share-title">{t("shareTitle")}</h4>
      <p className="hint">{t("shareHint")}</p>

      {video ? (
        <div className="share-result">
          <video src={video.video_url} controls playsInline preload="metadata" />
          <div className="share-buttons">
            {file && (
              <button type="button" className="pill-button primary" onClick={share}>{t("share")} ↗</button>
            )}
            <a className="pill-button" href={`${video.video_url}&download=1`} download>
              {t("downloadMp4")} · {bytes(video.bytes)}
            </a>
          </div>
          <button type="button" className="text-button" onClick={() => setVideo(null)}>{t("newClip")}</button>
        </div>
      ) : (
        <>
          <div className="chips" role="radiogroup" aria-label={t("clipLength")}>
            {lengths.filter((n) => n <= duration).map((n) => (
              <button key={n} type="button" role="radio" aria-checked={seconds === n}
                className={seconds === n ? "active" : ""} disabled={making} onClick={() => setSeconds(n)}>
                {t("secondsShort", { n })}
              </button>
            ))}
          </div>
          <label className="clip-range">
            <span>{t("clipStart", { time: clock(clampedStart) })} – {clock(clampedStart + seconds)}</span>
            <input type="range" min={0} max={maxStart} step={1} value={clampedStart} disabled={making}
              onChange={(event) => setStart(Number(event.target.value))} />
          </label>
          <div className="share-buttons">
            <button type="button" className="pill-button" disabled={making} onClick={togglePreview}>
              <span aria-hidden="true">{previewing ? "■" : "▶"}</span> {previewing ? t("stopPreview") : t("preview")}
            </button>
            <button type="button" className="pill-button primary" disabled={making} onClick={make}>
              {making ? t("makingVideo") : t("makeVideo")}
            </button>
          </div>
        </>
      )}
      {error && <p className="message error" role="alert">{error}</p>}
    </section>
  );
}
