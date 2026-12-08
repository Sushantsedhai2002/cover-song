import { useCallback, useEffect, useRef, useState } from "react";
import type { LyricLine, Song } from "../api";
import { guideUrl } from "../api";
import { useI18n } from "../i18n";
import type { Take } from "../useRecorder";
import { useRecorder } from "../useRecorder";

type Props = {
  song: Song | null;
  take: Take | null;
  minSeconds: number;
  maxSeconds: number;
  maxBytes: number;
  disabled: boolean;
  onTake: (take: Take | null) => void;
  onMessage: (text: string, error?: boolean) => void;
};

type Mode = "guided" | "free";

// Seconds of "get ready" between starting the microphone and the music.
const COUNTDOWN = 3;
// Extra recording after the guide ends, for a held last note or a late start.
const TAIL_WITH_MUSIC = 1;
const TAIL_WITHOUT_MUSIC = 2.5;

/** Duration from metadata; null when the browser can't tell (e.g. some WebM files). */
function probeDuration(blob: Blob): Promise<number | null> {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(blob);
    const audio = new Audio();
    const done = (value: number | null) => {
      URL.revokeObjectURL(url);
      resolve(value);
    };
    audio.preload = "metadata";
    audio.onloadedmetadata = () => done(Number.isFinite(audio.duration) ? audio.duration : null);
    audio.onerror = () => done(null);
    audio.src = url;
  });
}

function currentLine(lines: LyricLine[], time: number | null): number {
  if (time === null) return -1;
  let index = -1;
  lines.forEach((line, i) => {
    if (line.t <= time) index = i;
  });
  return index;
}

export function VoiceStep({ song, take, minSeconds, maxSeconds, maxBytes, disabled, onTake, onMessage }: Props) {
  const { t, num, clock, errorText } = useI18n();
  const guide = song?.guide ?? null;
  const [mode, setMode] = useState<Mode>(guide ? "guided" : "free");
  const [headphones, setHeadphones] = useState(false);
  const [listening, setListening] = useState(false);
  const [countdown, setCountdown] = useState<number | null>(null);
  const [musicTime, setMusicTime] = useState<number | null>(null);
  const [withMusic, setWithMusic] = useState(false);
  const [url, setUrl] = useState<string | null>(null);
  const player = useRef<HTMLAudioElement | null>(null);
  const timers = useRef<number[]>([]);
  const takeKind = useRef<"singalong" | "recording">("recording");
  const fileInput = useRef<HTMLInputElement>(null);

  const clearGuide = useCallback(() => {
    timers.current.forEach((id) => window.clearTimeout(id));
    timers.current = [];
    player.current?.pause();
    setListening(false);
    setCountdown(null);
    setMusicTime(null);
    setWithMusic(false);
  }, []);

  const recorder = useRecorder(
    maxSeconds,
    (recorded) => {
      clearGuide();
      if (recorded.seconds !== null && recorded.seconds < minSeconds) {
        onMessage(t("takeShort", { s: Math.round(recorded.seconds * 10) / 10, min: minSeconds }), true);
        return;
      }
      onTake({ ...recorded, kind: takeKind.current });
      onMessage(t("niceTake"));
    },
    (code) => {
      clearGuide();
      onMessage(errorText({ code }), true);
    },
  );
  const recording = recorder.state === "recording";

  // One audio element plays both guide clips; its clock drives the lyric highlight.
  useEffect(() => {
    const audio = new Audio();
    audio.preload = "none";
    audio.ontimeupdate = () => setMusicTime(audio.currentTime);
    audio.onended = () => {
      setListening(false);
      setMusicTime(null);
    };
    player.current = audio;
    return () => {
      audio.pause();
      audio.removeAttribute("src");
    };
  }, []);

  // A new song: stop its music and start in the guided mode when it has a guide.
  useEffect(() => {
    clearGuide();
    setMode(guide ? "guided" : "free");
  }, [song?.id, guide, clearGuide]);

  useEffect(() => {
    if (!take) {
      setUrl(null);
      return;
    }
    const objectUrl = URL.createObjectURL(take.blob);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [take]);

  useEffect(() => () => timers.current.forEach((id) => window.clearTimeout(id)), []);

  function toggleListen() {
    const audio = player.current;
    if (!audio || !song) return;
    if (listening) {
      clearGuide();
      return;
    }
    audio.src = guideUrl(song.id, "vocal");
    audio.currentTime = 0;
    setListening(true);
    audio.play().catch(() => {
      setListening(false);
      onMessage(t("guideFailed"), true);
    });
  }

  async function startGuided() {
    const audio = player.current;
    if (!audio || !song || !guide) return;
    clearGuide();
    takeKind.current = "singalong";
    const music = headphones;
    if (music) {
      // Phones only allow playback that starts from a tap. Start it muted now (inside the tap),
      // then rewind; the real start after the countdown is then allowed.
      audio.src = guideUrl(song.id, "karaoke");
      audio.muted = true;
      try {
        await audio.play();
        audio.pause();
      } catch {
        // Retried after the countdown; an error is reported there.
      }
      audio.currentTime = 0;
      audio.muted = false;
    }
    if (!(await recorder.start())) return;
    setWithMusic(music);
    setCountdown(COUNTDOWN);
    for (let i = 1; i < COUNTDOWN; i++) {
      timers.current.push(window.setTimeout(() => setCountdown(COUNTDOWN - i), i * 1000));
    }
    timers.current.push(window.setTimeout(() => {
      setCountdown(null);
      if (music) {
        audio.play().catch(() => {
          recorder.stop();
          onMessage(t("guideFailed"), true);
        });
      }
    }, COUNTDOWN * 1000));
    const tail = music ? TAIL_WITH_MUSIC : TAIL_WITHOUT_MUSIC;
    const stopAt = Math.min(maxSeconds, COUNTDOWN + guide.seconds + tail);
    timers.current.push(window.setTimeout(() => recorder.stop(), stopAt * 1000));
  }

  function startFree() {
    clearGuide();
    takeKind.current = "recording";
    void recorder.start();
  }

  async function chooseFile(file: File | undefined) {
    if (!file) return;
    if (file.size === 0 || file.size > maxBytes) {
      onMessage(t("fileTooBig", { mb: Math.floor(maxBytes / 1024 / 1024) }), true);
      return;
    }
    const seconds = await probeDuration(file);
    if (seconds !== null && seconds < minSeconds) {
      onMessage(t("fileShort", { s: Math.round(seconds * 10) / 10, min: minSeconds }), true);
      return;
    }
    onTake({ blob: file, seconds, name: file.name });
    onMessage(seconds !== null && seconds > maxSeconds ? t("firstSeconds", { n: maxSeconds }) : "");
  }

  const guided = mode === "guided" && guide !== null;
  // Lyrics follow the music; without music they follow the recording clock after the countdown.
  const lyricTime = withMusic || listening
    ? musicTime
    : recording && guided && countdown === null ? recorder.elapsed - COUNTDOWN : null;
  const active = currentLine(guide?.lines ?? [], lyricTime);
  const remaining = maxSeconds - recorder.elapsed;

  let status: string;
  if (countdown !== null) status = t("getReady");
  else if (recording && guided) status = t("singNow");
  else if (recording) {
    status = recorder.elapsed < minSeconds ? t("keepGoing", { n: minSeconds })
      : t("soundingGood", { n: Math.ceil(remaining) });
  } else if (take) status = t("listenBack");
  else status = guided ? (headphones ? t("withMusicHint") : t("noHeadphones")) : t("upTo", { n: maxSeconds });

  return (
    <>
      {guide && (
        <div className="tabs" role="tablist" aria-label={t("step2")}>
          {(["guided", "free"] as const).map((value) => (
            <button key={value} type="button" role="tab" aria-selected={mode === value}
              className={mode === value ? "active" : ""} disabled={disabled || recording}
              onClick={() => { clearGuide(); setMode(value); }}>
              {value === "guided" ? t("tabGuided") : t("tabFree")}
            </button>
          ))}
        </div>
      )}

      {guided ? (
        <div className="guide">
          <p className="hint">{t("guidedIntro")}</p>
          {guide.lines.length > 0 && (
            <ol className="lyrics" aria-label={song?.title}>
              {guide.lines.map((line, index) => (
                <li key={`${line.t}-${index}`} className={index === active ? "now" : index < active ? "past" : ""}>
                  {line.text}
                </li>
              ))}
            </ol>
          )}
          <div className="guide-actions">
            <button type="button" className="pill-button" disabled={disabled || recording} onClick={toggleListen}>
              <span aria-hidden="true">{listening ? "■" : "▶"}</span>
              {listening ? t("stopListening") : t("listen")}
            </button>
            <label className="switch">
              <input type="checkbox" checked={headphones} disabled={disabled || recording}
                onChange={(event) => setHeadphones(event.target.checked)} />
              <span>{t("headphones")}</span>
            </label>
          </div>
        </div>
      ) : (
        <p className="hint recording-tip">{t("freeTip")}</p>
      )}

      <div className={`record-panel${recording ? " recording" : ""}${countdown !== null ? " counting" : ""}`}>
        <div className="waveform" aria-hidden="true">
          {Array.from({ length: 15 }, (_, i) => <i key={i} />)}
        </div>
        <p className="timer" aria-live="off">
          {countdown !== null ? num(countdown) : clock(recording ? recorder.elapsed : 0)}
        </p>
        <div className="meter" aria-hidden="true">
          <span style={{ width: `${Math.min(100, (recorder.elapsed / maxSeconds) * 100)}%` }} />
          <i style={{ left: `${(minSeconds / maxSeconds) * 100}%` }} />
        </div>
        <p className="hint" role="status" aria-live="polite">{status}</p>
        <button
          className="record-button"
          type="button"
          disabled={disabled || recorder.state === "starting"}
          onClick={recording ? recorder.stop : guided ? startGuided : startFree}
        >
          <span className="record-dot" />
          {recording ? t("stopRecording")
            : take ? t("recordAgain")
            : guided ? (headphones ? t("startSingAlong") : t("startSolo"))
            : t("startRecording")}
        </button>
      </div>

      <div className="upload-row">
        <span>{t("haveRecording")}</span>
        <button type="button" className="text-button" disabled={disabled || recording} onClick={() => fileInput.current?.click()}>
          {t("uploadFile")}
        </button>
        <input
          ref={fileInput}
          className="visually-hidden"
          type="file"
          accept="audio/*,.webm,.m4a,.wav,.mp3,.flac,.ogg"
          tabIndex={-1}
          onChange={(event) => {
            void chooseFile(event.target.files?.[0]);
            event.target.value = "";
          }}
        />
      </div>
      {take && url && (
        <div className="sample">
          <div className="sample-heading">
            <span className="sample-name">
              {take.kind === "singalong" ? t("singAlongTake") : take.kind ? t("yourRecording") : take.name}{take.seconds ? ` · ${t("secondsShort", { n: Math.round(take.seconds) })}` : ""}
            </span>
            <button className="text-button" type="button" disabled={disabled} onClick={() => onTake(null)}>{t("remove")}</button>
          </div>
          <audio controls preload="metadata" src={url} />
        </div>
      )}
    </>
  );
}
