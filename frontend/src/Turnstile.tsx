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
  onError: (message: string) => void;
};

/** Cloudflare's bot check. Only shown when the backend has a site key configured. */
export function Turnstile({ siteKey, action, resetSignal, onToken, onError }: Props) {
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
          callback: (token: string) => callbacks.current.onToken(token),
          "expired-callback": () => callbacks.current.onToken(null),
          "error-callback": () => {
            callbacks.current.onToken(null);
            callbacks.current.onError("The human check couldn't load. Refresh the page and try again.");
          },
        });
      })
      .catch(() => callbacks.current.onError("The human check couldn't load. Disable content blockers for this site and refresh."));
    return () => {
      cancelled = true;
      if (widget.current && api.current) api.current.remove(widget.current);
      widget.current = null;
    };
  }, [siteKey, action]);

  useEffect(() => {
    if (resetSignal && widget.current && api.current) {
      callbacks.current.onToken(null);
      api.current.reset(widget.current);
    }
  }, [resetSignal]);

  return <div className="turnstile" ref={container} />;
}
