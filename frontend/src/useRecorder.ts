import { useCallback, useEffect, useRef, useState } from "react";

/** name: the uploaded file's name; recordings have kind instead, labelled in the current language. */
export type Take = { blob: Blob; seconds: number | null; name: string; kind?: "singalong" | "recording" };

type State = "idle" | "starting" | "recording";

const MIME_TYPES = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus", "audio/webm"];

/** Error codes, translated by i18n.tsx as err.<code>. */
export type RecorderError = "no_recorder" | "mic_blocked" | "mic_failed" | "recording_stopped";

/** Microphone recording with a hard maximum length. */
export function useRecorder(maxSeconds: number, onTake: (take: Take) => void, onError: (code: RecorderError) => void) {
  const [state, setState] = useState<State>("idle");
  const [elapsed, setElapsed] = useState(0);
  const recorder = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const started = useRef(0);
  const callbacks = useRef({ onTake, onError });
  callbacks.current = { onTake, onError };

  const release = useCallback(() => {
    window.clearInterval(timer.current);
    stream.current?.getTracks().forEach((track) => track.stop());
    stream.current = null;
  }, []);

  const stop = useCallback(() => {
    if (recorder.current && recorder.current.state !== "inactive") recorder.current.stop();
    release();
  }, [release]);

  /** Resolves true once recording is running, false if the microphone could not be opened. */
  const start = useCallback(async (): Promise<boolean> => {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      callbacks.current.onError("no_recorder");
      return false;
    }
    setState("starting");
    try {
      // Raw input: voice processing meant for calls damages singing.
      stream.current = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
      });
    } catch (error) {
      release();
      setState("idle");
      callbacks.current.onError(
        error instanceof DOMException && error.name === "NotAllowedError" ? "mic_blocked" : "mic_failed",
      );
      return false;
    }
    const mimeType = MIME_TYPES.find((type) => MediaRecorder.isTypeSupported(type));
    const active = new MediaRecorder(stream.current, mimeType ? { mimeType } : undefined);
    const chunks: Blob[] = [];
    let failed = false;
    active.ondataavailable = (event) => {
      if (event.data.size) chunks.push(event.data);
    };
    active.onerror = () => {
      failed = true;
      callbacks.current.onError("recording_stopped");
      stop();
    };
    active.onstop = () => {
      release();
      setState("idle");
      const seconds = (performance.now() - started.current) / 1000;
      if (!failed && chunks.length) {
        callbacks.current.onTake({
          blob: new Blob(chunks, { type: active.mimeType || mimeType || "audio/webm" }),
          seconds,
          name: "",
        });
      }
    };
    recorder.current = active;
    started.current = performance.now();
    setElapsed(0);
    active.start(250);
    setState("recording");
    timer.current = window.setInterval(() => {
      const seconds = (performance.now() - started.current) / 1000;
      setElapsed(seconds);
      if (seconds >= maxSeconds) stop();
    }, 100);
    return true;
  }, [maxSeconds, release, stop]);

  useEffect(() => () => stop(), [stop]);

  return { state, elapsed, start, stop };
}
