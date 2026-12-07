import { useEffect, useRef, useState } from "react";
import type { Take } from "../useRecorder";
import { useRecorder } from "../useRecorder";

type Props = {
  take: Take | null;
  minSeconds: number;
  maxSeconds: number;
  maxBytes: number;
  disabled: boolean;
  onTake: (take: Take | null) => void;
  onMessage: (text: string, error?: boolean) => void;
};

function clock(seconds: number) {
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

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

export function VoiceStep({ take, minSeconds, maxSeconds, maxBytes, disabled, onTake, onMessage }: Props) {
  const recorder = useRecorder(
    maxSeconds,
    (recorded) => {
      if (recorded.seconds !== null && recorded.seconds < minSeconds) {
        onMessage(`That take was ${recorded.seconds.toFixed(1)} seconds. Sing for at least ${minSeconds} seconds.`, true);
        return;
      }
      onTake(recorded);
      onMessage("Nice take. Listen back, then create your cover.");
    },
    (message) => onMessage(message, true),
  );
  const [url, setUrl] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const recording = recorder.state === "recording";

  useEffect(() => {
    if (!take) {
      setUrl(null);
      return;
    }
    const objectUrl = URL.createObjectURL(take.blob);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [take]);

  async function chooseFile(file: File | undefined) {
    if (!file) return;
    if (file.size === 0 || file.size > maxBytes) {
      onMessage(`Choose an audio file smaller than ${Math.floor(maxBytes / 1024 / 1024)} MB.`, true);
      return;
    }
    const seconds = await probeDuration(file);
    if (seconds !== null && seconds < minSeconds) {
      onMessage(`That file is ${seconds.toFixed(1)} seconds. Use at least ${minSeconds} seconds of singing.`, true);
      return;
    }
    onTake({ blob: file, seconds, name: file.name });
    onMessage(seconds !== null && seconds > maxSeconds ? `We'll use the first ${maxSeconds} seconds.` : "");
  }

  const remaining = maxSeconds - recorder.elapsed;
  return (
    <>
      <p className="hint recording-tip">
        <strong>Sing, don't speak.</strong> Any song works: 10–20 seconds in your comfortable range, in a quiet room.
      </p>
      <div className={`record-panel${recording ? " recording" : ""}`}>
        <div className="waveform" aria-hidden="true">
          {Array.from({ length: 15 }, (_, i) => <i key={i} />)}
        </div>
        <p className="timer" aria-live="off">{recording ? clock(recorder.elapsed) : clock(0)}</p>
        <div className="meter" aria-hidden="true">
          <span style={{ width: `${Math.min(100, (recorder.elapsed / maxSeconds) * 100)}%` }} />
          <i style={{ left: `${(minSeconds / maxSeconds) * 100}%` }} />
        </div>
        <p className="hint">
          {recording
            ? recorder.elapsed < minSeconds
              ? `Keep going… at least ${minSeconds} seconds.`
              : `Sounding good. Stop anytime (${Math.ceil(remaining)} s left).`
            : take
              ? "Listen back, or record another take."
              : `Up to ${maxSeconds} seconds. Headphones off, phone close to your mouth.`}
        </p>
        <button
          className="record-button"
          type="button"
          disabled={disabled || recorder.state === "starting"}
          onClick={recording ? recorder.stop : recorder.start}
        >
          <span className="record-dot" />
          {recording ? "Stop recording" : take ? "Record again" : "Start recording"}
        </button>
      </div>
      <div className="upload-row">
        <span>Already have a recording?</span>
        <button type="button" className="text-button" disabled={disabled || recording} onClick={() => fileInput.current?.click()}>
          Upload an audio file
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
            <span className="sample-name">{take.name}{take.seconds ? ` · ${take.seconds.toFixed(0)} s` : ""}</span>
            <button className="text-button" type="button" disabled={disabled} onClick={() => onTake(null)}>Remove</button>
          </div>
          <audio controls preload="metadata" src={url} />
        </div>
      )}
    </>
  );
}
