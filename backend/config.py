"""Settings read from environment variables (and an optional backend/.env file).

Production refuses to start without the secrets it needs, so a misconfigured
deploy fails loudly instead of running open.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


class ConfigError(RuntimeError):
    pass


def _load_env_file(path: Path) -> None:
    """Minimal KEY=VALUE reader. Real environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def _int(env, name, default):
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as error:
        raise ConfigError(f"{name} must be an integer") from error


def _bool(env, name, default):
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    env: str = "development"
    public_url: str = "http://localhost:5173"
    # Base URL GPU workers use to reach /internal/*. Defaults to public_url.
    worker_callback_url: str = ""
    secret_key: str = ""
    data_dir: Path = ROOT / "backend" / "data"
    database_url: str = ""
    catalog_path: Path = ROOT / "catalog" / "songs.json"
    frontend_dist: Path | None = None
    trust_proxy: bool = False
    cookie_secure: bool = True

    turnstile_site_key: str = ""
    turnstile_secret_key: str = ""

    dispatch_mode: str = "local"  # "runpod" or "local"
    runpod_api_key: str = ""
    runpod_endpoint_id: str = ""
    local_worker_python: str = str(ROOT / ".venv" / "bin" / "python")
    local_cover_script: str = ""  # override cover.py (tests use a stand-in)

    max_upload_bytes: int = 15 * 1024 * 1024
    max_result_bytes: int = 64 * 1024 * 1024
    min_reference_seconds: int = 5
    max_reference_seconds: int = 30

    # Abuse and budget limits. Covers count against a limit when created, whatever their outcome.
    # Per-IP limits are looser than per-session ones because mobile carriers put many people behind one IP.
    ip_hourly_limit: int = 5
    ip_daily_limit: int = 15
    session_daily_limit: int = 6
    global_daily_limit: int = 200
    max_active_per_session: int = 1
    max_active_per_ip: int = 3
    max_queued: int = 40
    max_concurrent_jobs: int = 3
    upload_attempts_per_10min: int = 10
    api_requests_per_minute: int = 120
    # Share videos render on the API server's CPU (about 1-3 s each); these keep it responsive.
    share_videos_per_hour: int = 10
    max_waiting_videos: int = 4
    # Address printed on share videos ("Make yours at ..."). Default: the host of PUBLIC_URL.
    share_site_label: str = ""

    job_timeout_seconds: int = 30 * 60
    queue_ttl_seconds: int = 60 * 60
    result_retention_hours: int = 72
    poll_interval_seconds: float = 3.0

    extra_hosts: list[str] = field(default_factory=list)

    @property
    def production(self) -> bool:
        return self.env == "production"

    @property
    def public_origin(self) -> str:
        parts = urlsplit(self.public_url)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def allowed_hosts(self) -> list[str]:
        hosts = {urlsplit(self.public_url).hostname or "", "localhost", "127.0.0.1"}
        callback = urlsplit(self.callback_base).hostname
        if callback:
            hosts.add(callback)
        hosts.update(self.extra_hosts)
        return sorted(h for h in hosts if h)

    @property
    def share_site(self) -> str:
        host = urlsplit(self.public_url).hostname or "cover studio"
        return self.share_site_label or (host[4:] if host.startswith("www.") else host)

    @property
    def callback_base(self) -> str:
        return (self.worker_callback_url or self.public_url).rstrip("/")

    @property
    def turnstile_enabled(self) -> bool:
        return bool(self.turnstile_secret_key)

    @property
    def cookie_name(self) -> str:
        # __Host- cookies must be Secure, host-only and Path=/: they cannot be set by subdomains.
        return "__Host-cs_session" if self.cookie_secure else "cs_session"

    def validate(self) -> None:
        if self.env not in {"development", "production"}:
            raise ConfigError("APP_ENV must be development or production")
        if self.dispatch_mode not in {"runpod", "local"}:
            raise ConfigError("DISPATCH_MODE must be runpod or local")
        if self.dispatch_mode == "runpod" and not (self.runpod_api_key and self.runpod_endpoint_id):
            raise ConfigError("DISPATCH_MODE=runpod needs RUNPOD_API_KEY and RUNPOD_ENDPOINT_ID")
        if not self.production:
            return
        problems = []
        if len(self.secret_key) < 32:
            problems.append("SECRET_KEY must be at least 32 random characters")
        if not self.public_url.startswith("https://"):
            problems.append("PUBLIC_URL must be https:// in production")
        if not self.callback_base.startswith("https://"):
            problems.append("WORKER_CALLBACK_URL must be https:// in production")
        if not (self.turnstile_site_key and self.turnstile_secret_key):
            problems.append("TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY are required in production")
        if self.dispatch_mode != "runpod":
            problems.append("DISPATCH_MODE must be runpod in production")
        if not self.cookie_secure:
            problems.append("COOKIE_SECURE cannot be disabled in production")
        if problems:
            raise ConfigError("Refusing to start: " + "; ".join(problems))


def load_settings(env: dict | None = None) -> Settings:
    if env is None:
        _load_env_file(ROOT / "backend" / ".env")
        env = dict(os.environ)
    s = Settings()
    s.env = env.get("APP_ENV", s.env)
    s.public_url = env.get("PUBLIC_URL", s.public_url).rstrip("/")
    s.worker_callback_url = env.get("WORKER_CALLBACK_URL", "").rstrip("/")
    s.secret_key = env.get("SECRET_KEY", "")
    s.data_dir = Path(env.get("DATA_DIR", s.data_dir))
    s.database_url = env.get("DATABASE_URL", "") or f"sqlite:///{s.data_dir / 'app.db'}"
    s.catalog_path = Path(env.get("CATALOG_PATH", s.catalog_path))
    dist = env.get("FRONTEND_DIST")
    s.frontend_dist = Path(dist) if dist else None
    s.trust_proxy = _bool(env, "TRUST_PROXY", False)
    s.cookie_secure = _bool(env, "COOKIE_SECURE", s.production)  # plain-http dev servers need False
    s.turnstile_site_key = env.get("TURNSTILE_SITE_KEY", "")
    s.turnstile_secret_key = env.get("TURNSTILE_SECRET_KEY", "")
    s.dispatch_mode = env.get("DISPATCH_MODE", s.dispatch_mode)
    s.runpod_api_key = env.get("RUNPOD_API_KEY", "")
    s.runpod_endpoint_id = env.get("RUNPOD_ENDPOINT_ID", "")
    s.local_worker_python = env.get("LOCAL_WORKER_PYTHON", s.local_worker_python)
    s.local_cover_script = env.get("LOCAL_COVER_SCRIPT", "")
    s.share_site_label = env.get("SHARE_SITE_LABEL", "").strip()[:40]
    for name in ("max_upload_bytes", "max_result_bytes", "min_reference_seconds", "max_reference_seconds",
                 "ip_hourly_limit", "ip_daily_limit", "session_daily_limit", "global_daily_limit",
                 "max_active_per_session", "max_active_per_ip", "max_queued", "max_concurrent_jobs", "upload_attempts_per_10min",
                 "api_requests_per_minute", "job_timeout_seconds", "queue_ttl_seconds", "result_retention_hours",
                 "share_videos_per_hour", "max_waiting_videos"):
        setattr(s, name, _int(env, name.upper(), getattr(s, name)))
    if "MAX_CONCURRENT_JOBS" not in env and s.dispatch_mode == "local":
        s.max_concurrent_jobs = 1  # one local GPU
    s.extra_hosts =[h.strip() for h in env.get("EXTRA_ALLOWED_HOSTS", "").split(",") if h.strip()]
    if not s.secret_key and not s.production:
        # Development only: a per-process key. Sessions and worker tokens reset on restart.
        import secrets
        s.secret_key = secrets.token_urlsafe(48)
    s.validate()
    return s
