import { useCallback, useEffect, useRef, useState } from "react";
import type { Job, Song, StudioConfig } from "./api";
import { ACTIVE, ApiError, api } from "./api";
import { ResultCard } from "./components/ResultCard";
import { VoiceStep } from "./components/VoiceStep";
import type { MessageKey } from "./i18n";
import { useI18n } from "./i18n";
import { Turnstile } from "./Turnstile";
import type { Take } from "./useRecorder";

type Message = { text: string; error: boolean };

export default function App() {
  const { t, lang, setLang, errorText } = useI18n();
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
  const resultRef = useRef<HTMLElement>(null);

  const setMessage = useCallback((text: string, error = false) => setMessageState({ text, error }), []);

  // Status lines are stored as text: drop the old-language one when the language changes.
  useEffect(() => setMessage(""), [lang, setMessage]);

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
        setFatal(error instanceof ApiError ? errorText(error) : t("unavailable"));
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
    setMessage(t("uploadingMsg"));
    try {
      const job = await api.create(songId, take.blob, token);
      setCurrent(job);
      setJobs((list) => [job, ...list.filter((item) => item.id !== job.id)]);
      setMessage(t("queuedMsg"));
      // On phones the result card is below the form: bring it into view.
      if (window.matchMedia("(max-width: 760px)").matches) {
        window.setTimeout(() => resultRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }), 150);
      }
    } catch (error) {
      setMessage(errorText(error), true);
    } finally {
      setSubmitting(false);
      if (needsToken) setTurnstileReset((n) => n + 1); // tokens are single-use
    }
  }

  async function remove(job: Job) {
    if (!window.confirm(t("deleteConfirm", { title: job.song.title }))) return;
    try {
      await api.remove(job.id);
      const list = await refreshJobs();
      setCurrent(list[0] ?? null);
    } catch (error) {
      setMessage(error instanceof ApiError ? errorText(error) : t("deleteFailed"), true);
    }
  }

  const submitLabel = submitting ? t("submitting") : busy ? t("inProgress") : t("submit");
  const song = songs.find((item) => item.id === songId) ?? null;

  return (
    <div className="shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="Cover Studio home"><span className="brand-icon">c.</span> cover studio</a>
        <div className="topbar-actions">
          <button type="button" className="lang-toggle" lang={lang === "ne" ? "en" : "ne"}
            aria-label={t("switchLabel")} onClick={() => setLang(lang === "ne" ? "en" : "ne")}>
            {t("switchTo")}
          </button>
          <span className="live-badge"><span className="dot" /> {t("beta")}</span>
        </div>
      </header>

      <main>
        <section className="intro">
          <p className="eyebrow">{t("eyebrow")}</p>
          <h1>{t("h1a")}<br /><span>{t("h1b")}</span></h1>
          <p className="intro-copy">{t("intro")}</p>
        </section>

        {fatal ? (
          <section className="card"><p className="message error" role="alert">{fatal}</p></section>
        ) : (
          <div className="studio-grid">
            <section className="card creation" aria-label="Create a cover">
              <div className="step-heading"><span className="step">01</span><h2>{t("step1")}</h2></div>
              <div className="song-list" role="radiogroup" aria-label="Song">
                {!config && <p className="hint">{t("loadingSongs")}</p>}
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
              <div className="step-heading"><span className="step">02</span><h2>{t("step2")}</h2></div>
              {config && (
                <VoiceStep
                  song={song}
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
                <span>{t("consent")}</span>
              </label>
              {config?.turnstile_site_key && (
                <Turnstile
                  siteKey={config.turnstile_site_key}
                  action={config.turnstile_action}
                  resetSignal={turnstileReset}
                  onToken={setToken}
                  language={lang === "en" ? "en" : "auto"}
                  onError={(code) => setMessage(errorText({ code }), true)}
                />
              )}
              <button className="primary-button" type="button" disabled={!canSubmit} onClick={submit}>
                {submitLabel} <span aria-hidden="true">↗</span>
              </button>
              <p className="footnote">
                {t("footnote", { days: config ? Math.round(config.result_retention_hours / 24) : 3 })}
              </p>
              <p className={`message${message.error ? " error" : ""}`} role="status" aria-live="polite">{message.text}</p>
            </section>

            <aside className="right-column" ref={resultRef}>
              <ResultCard job={current} shareLengths={config?.share_lengths ?? [15, 30, 60]} onDelete={remove} />
              <section className="history-section" aria-labelledby="history-title">
                <div className="section-heading">
                  <h2 id="history-title">{t("historyTitle")}</h2>
                  <button type="button" className="text-button"
                    onClick={() => refreshJobs().catch((e: unknown) => setMessage(errorText(e), true))}>{t("refresh")}</button>
                </div>
                {jobs.length === 0 ? (
                  <p className="hint">{t("historyEmpty")}</p>
                ) : (
                  <ul className="history">
                    {jobs.map((job) => (
                      <li key={job.id}>
                        <button type="button" className={current?.id === job.id ? "active" : ""} onClick={() => setCurrent(job)}>
                          <span>{job.song.title}</span>
                          <span>{t(`status.${job.status}` as MessageKey)} · {new Date(job.created_at * 1000).toLocaleDateString(lang === "ne" ? "ne-NP" : undefined)}</span>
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
        <span>{t("footer")}</span>
        <span>COVER STUDIO</span>
      </footer>
    </div>
  );
}
