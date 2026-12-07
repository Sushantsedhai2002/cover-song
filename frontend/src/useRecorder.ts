import { useCallback, useEffect, useRef, useState } from "react";

export type Take = { blob: Blob; seconds: number | null; name: string };

type State = "idle" | "starting" | "recording";

const MIME_TYPES = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus", "audio/webm"];

/** Microphone recording with a hard maximum length. */
export function useRecorder(maxSeconds: number, onTake: (take: Take) => void, onError: (message: string) => void) {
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

  const start = useCallback(async () => {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      callbacks.current.onError("Recording isn't available in this browser. You can upload an audio file instead.");
      return;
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
        error instanceof DOMException && error.name === "NotAllowedError"
          ? "Microphone access was blocked. Allow it in your browser settings, or upload an audio file."
          : "We couldn't open your microphone. Check your input device, or upload an audio file.",
      );
      return;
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
      callbacks.current.onError("Recording stopped unexpectedly. Please try again.");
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
          name: "Your recording",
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
  }, [maxSeconds, release, stop]);

  useEffect(() => () => stop(), [stop]);

  return { state, elapsed, start, stop };
}
