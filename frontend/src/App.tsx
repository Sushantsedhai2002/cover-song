import { useCallback, useEffect, useRef, useState } from "react";
import type { Job, Song, StudioConfig } from "./api";
import { ACTIVE, ApiError, api } from "./api";
import { ResultCard } from "./components/ResultCard";
import { VoiceStep } from "./components/VoiceStep";
import { Turnstile } from "./Turnstile";
import type { Take } from "./useRecorder";

type Message = { text: string; error: boolean };

const STATUS_LABEL: Record<string, string> = {
  queued: "queued", dispatched: "starting", processing: "creating", completed: "ready", failed: "failed", expired: "expired",
};

export default function App() {
  const [config, setConfig] = useState<StudioConfig | null>(null);
  const [songs, setSongs] = useState<Song[]>([]);
  const [fatal, setFatal] = useState<string | null>(null);
  const [songId, setSongId] = useState("");
  const [take, setTake] = useState<Take | null>(null);
  const [consent, setConsent] = useState(false);
  const [token, setToken] = useState<string | null>(null);
  const [turnstileReset, setTurnstileReset] = useState(0);
  const [submitting, setSubmitting] = useState(false);
  const [message, setMessageState] = useState<Message>({ text: "", error: false });
  const [jobs, setJobs] = useState<Job[]>([]);
  const [current, setCurrent] = useState<Job | null>(null);
  const pollTimer = useRef<number | undefined>(undefined);

  const setMessage = useCallback((text: string, error = false) => setMessageState({ text, error }), []);

  const refreshJobs = useCallback(async () => {
    const list = await api.jobs();
    setJobs(list);
    return list;
  }, []);

  // Initial load: config (also issues the session cookie), songs, then this browser's covers.
  useEffect(() => {
    (async () => {
      try {
        const loaded = await api.config();
        setConfig(loaded);
        const [songList, jobList] = await Promise.all([api.songs(), refreshJobs()]);
        setSongs(songList);
        if (songList.length) setSongId((id) => id || songList[0].id);
        setCurrent(jobList.find((job) => ACTIVE.has(job.status)) ?? jobList[0] ?? null);
      } catch (error) {
        setFatal(error instanceof Error ? error.message : "The studio is unavailable right now.");
      }
    })();
  }, [refreshJobs]);

  // Poll the job on screen while it is in progress.
  const currentId = current?.id;
  const currentActive = current ? ACTIVE.has(current.status) : false;
  useEffect(() => {
    if (!currentId || !currentActive) return;
    let stopped = false;
    let failures = 0;
    const poll = async () => {
      try {
        const job = await api.job(currentId);
        failures = 0;
        if (stopped) return;
        setCurrent(job);
        setJobs((list) => list.map((item) => (item.id === job.id ? job : item)));
        if (!ACTIVE.has(job.status)) return;
      } catch (error) {
        if (stopped) return;
        if (error instanceof ApiError && error.status === 404) {
          setCurrent(null);
          return;
        }
        failures += 1;
      }
      const delay = document.hidden ? 10_000 : Math.min(30_000, 2500 * 2 ** failures);
      pollTimer.current = window.setTimeout(poll, delay);
    };
    pollTimer.current = window.setTimeout(poll, 1500);
    return () => {
      stopped = true;
      window.clearTimeout(pollTimer.current);
    };
  }, [currentId, currentActive]);

  const busy = Boolean(current && ACTIVE.has(current.status));
  const needsToken = Boolean(config?.turnstile_site_key);
  const canSubmit = Boolean(songId && take && consent && !submitting && !busy && (!needsToken || token));

  async function submit() {
    if (!take || !canSubmit) return;
    setSubmitting(true);
    setMessage("Uploading your recording…");
    try {
      const job = await api.create(songId, take.blob, token);
      setCurrent(job);
      setJobs((list) => [job, ...list.filter((item) => item.id !== job.id)]);
      setMessage("Your cover is on its way. It usually takes a few minutes.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Something went wrong. Please try again.", true);
    } finally {
      setSubmitting(false);
      if (needsToken) setTurnstileReset((n) => n + 1); // tokens are single-use
    }
  }

  async function remove(job: Job) {
    if (!window.confirm(`Delete your cover of “${job.song.title}”? This can't be undone.`)) return;
    try {
      await api.remove(job.id);
      const list = await refreshJobs();
      setCurrent(list[0] ?? null);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Couldn't delete that cover.", true);
    }
  }

  const submitLabel = submitting ? "Uploading…" : busy ? "Your cover is in progress" : "Create my cover";

  return (
    <div className="shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="Cover Studio home"><span className="brand-icon">c.</span> cover studio</a>
        <span className="live-badge"><span className="dot" /> Beta</span>
      </header>

      <main>
        <section className="intro">
          <p className="eyebrow">A LITTLE VOICE. A WHOLE NEW VERSION.</p>
          <h1>Your favorite song.<br /><span>Your voice.</span></h1>
          <p className="intro-copy">Pick a track, sing for a few seconds, and hear it sung back in your voice.</p>
        </section>

        {fatal ? (
          <section className="card"><p className="message error" role="alert">{fatal}</p></section>
        ) : (
          <div className="studio-grid">
            <section className="card creation" aria-label="Create a cover">
              <div className="step-heading"><span className="step">01</span><h2>Pick your track</h2></div>
              <div className="song-list" role="radiogroup" aria-label="Song">
                {!config && <p className="hint">Loading songs…</p>}
                {songs.map((song) => (
                  <label key={song.id} className={`song${songId === song.id ? " selected" : ""}`}>
                    <input type="radio" name="song" value={song.id} checked={songId === song.id}
                      disabled={submitting} onChange={() => setSongId(song.id)} />
                    <span className="song-title">{song.title}</span>
                    <span className="song-artist">{song.artist}</span>
                  </label>
                ))}
              </div>

              <div className="divider" />
              <div className="step-heading"><span className="step">02</span><h2>Add your voice</h2></div>
              {config && (
                <VoiceStep
                  take={take}
                  minSeconds={config.min_reference_seconds}
                  maxSeconds={config.max_reference_seconds}
                  maxBytes={config.max_upload_bytes}
                  disabled={submitting}
                  onTake={setTake}
                  onMessage={setMessage}
                />
              )}

              <div className="divider" />
              <label className="consent">
                <input type="checkbox" checked={consent} disabled={submitting} onChange={(e) => setConsent(e.target.checked)} />
                <span>This is my own voice, and I'm using it to make a cover for myself.</span>
              </label>
              {config?.turnstile_site_key && (
                <Turnstile
                  siteKey={config.turnstile_site_key}
                  action={config.turnstile_action}
                  resetSignal={turnstileReset}
                  onToken={setToken}
                  onError={(text) => setMessage(text, true)}
                />
              )}
              <button className="primary-button" type="button" disabled={!canSubmit} onClick={submit}>
                {submitLabel} <span aria-hidden="true">↗</span>
              </button>
              <p className="footnote">
                No account needed. Your recording is deleted as soon as your cover is made,
                and covers are deleted after {config ? Math.round(config.result_retention_hours / 24) : 3} days.
              </p>
              <p className={`message${message.error ? " error" : ""}`} role="status" aria-live="polite">{message.text}</p>
            </section>

            <aside className="right-column">
              <ResultCard job={current} onDelete={remove} />
              <section className="history-section" aria-labelledby="history-title">
                <div className="section-heading">
                  <h2 id="history-title">Your covers</h2>
                  <button type="button" className="text-button"
                    onClick={() => refreshJobs().catch((e: Error) => setMessage(e.message, true))}>Refresh</button>
                </div>
                {jobs.length === 0 ? (
                  <p className="hint">Covers you make in this browser show up here.</p>
                ) : (
                  <ul className="history">
                    {jobs.map((job) => (
                      <li key={job.id}>
                        <button type="button" className={current?.id === job.id ? "active" : ""} onClick={() => setCurrent(job)}>
                          <span>{job.song.title}</span>
                          <span>{STATUS_LABEL[job.status]} · {new Date(job.created_at * 1000).toLocaleDateString()}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </aside>
          </div>
        )}
      </main>
      <footer>
        <span>Covers are for personal listening. Please don't share them as the original artist's work.</span>
        <span>COVER STUDIO</span>
      </footer>
    </div>
  );
}
