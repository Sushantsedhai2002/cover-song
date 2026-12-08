import { useEffect, useRef } from "react";

type TurnstileApi = {
  render: (element: HTMLElement, options: Record<string, unknown>) => string;
  reset: (widgetId: string) => void;
  remove: (widgetId: string) => void;
};

declare global {
  interface Window {
    turnstile?: TurnstileApi;
  }
}

const SCRIPT_URL = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
let scriptPromise: Promise<TurnstileApi> | null = null;

function loadScript(): Promise<TurnstileApi> {
  scriptPromise ??= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = SCRIPT_URL;
    script.async = true;
    script.onload = () => (window.turnstile ? resolve(window.turnstile) : reject(new Error("Turnstile missing")));
    script.onerror = () => {
      scriptPromise = null;
      reject(new Error("Turnstile failed to load"));
    };
    document.head.appendChild(script);
  });
  return scriptPromise;
}

type Props = {
  siteKey: string;
  action: string;
  /** Increment to get a fresh token (tokens are single-use). */
  resetSignal: number;
  onToken: (token: string | null) => void;
  /** "turnstile_error" or "turnstile_blocked"; translated by i18n.tsx as err.<code>. */
  onError: (code: "turnstile_error" | "turnstile_blocked") => void;
  /** Widget language: "en", or "auto" (the browser's) where Turnstile may not support Nepali. */
  language: string;
};

/** Cloudflare's bot check. Only shown when the backend has a site key configured. */
export function Turnstile({ siteKey, action, resetSignal, onToken, onError, language }: Props) {
  const container = useRef<HTMLDivElement>(null);
  const widget = useRef<string | null>(null);
  const api = useRef<TurnstileApi | null>(null);
  const callbacks = useRef({ onToken, onError });
  callbacks.current = { onToken, onError };

  useEffect(() => {
    let cancelled = false;
    loadScript()
      .then((turnstile) => {
        if (cancelled || !container.current) return;
        api.current = turnstile;
        widget.current = turnstile.render(container.current, {
          sitekey: siteKey,
          action,
          theme: "dark",
          language,
          callback: (token: string) => callbacks.current.onToken(token),
          "expired-callback": () => callbacks.current.onToken(null),
          "error-callback": () => {
            callbacks.current.onToken(null);
            callbacks.current.onError("turnstile_error");
          },
        });
      })
      .catch(() => callbacks.current.onError("turnstile_blocked"));
    return () => {
      cancelled = true;
      if (widget.current && api.current) api.current.remove(widget.current);
      widget.current = null;
    };
  }, [siteKey, action, language]);

  useEffect(() => {
    if (resetSignal && widget.current && api.current) {
      callbacks.current.onToken(null);
      api.current.reset(widget.current);
    }
  }, [resetSignal]);

  return <div className="turnstile" ref={container} />;
}
