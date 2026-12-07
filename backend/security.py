"""Tokens, keyed hashes, security headers and request guards."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from .config import Settings

SESSION_TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")
JOB_ID = re.compile(r"^[0-9a-f]{32}$")
CSRF_HEADER = "x-cover-studio"


def keyed_hash(secret: str, purpose: str, value: str) -> str:
    """Stable, non-reversible identifier. Raw IPs and session cookies are never stored."""
    return hmac.new(secret.encode(), f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()


def worker_token(secret: str, job_id: str, ttl_seconds: int, now: float | None = None) -> str:
    """Capability for one job's /internal endpoints, sent to the GPU worker."""
    expires = int((now or time.time()) + ttl_seconds)
    signature = hmac.new(secret.encode(), f"worker:{job_id}:{expires}".encode(), hashlib.sha256).digest()
    return f"{expires}.{base64.urlsafe_b64encode(signature).decode().rstrip('=')}"


def verify_worker_token(secret: str, job_id: str, token: str, now: float | None = None) -> bool:
    try:
        expires_raw, signature = token.split(".", 1)
        expires = int(expires_raw)
    except ValueError:
        return False
    if expires < (now or time.time()):
        return False
    expected = hmac.new(secret.encode(), f"worker:{job_id}:{expires}".encode(), hashlib.sha256).digest()
    expected_text = base64.urlsafe_b64encode(expected).decode().rstrip("=")
    return hmac.compare_digest(expected_text, signature)


def client_ip(request: Request, settings: Settings) -> str:
    if settings.trust_proxy:
        # The reverse proxy (Caddy) overwrites X-Forwarded-For for untrusted clients,
        # so its last entry is the address the proxy saw.
        forwarded = request.headers.get("x-forwarded-for", "")
        last = forwarded.split(",")[-1].strip()
        if last:
            return last
    return request.client.host if request.client else "unknown"


def require_same_origin(request: Request, settings: Settings) -> None:
    """CSRF defense for state-changing browser requests.

    A custom header cannot be sent cross-origin without a CORS preflight, and this app
    answers no preflights. Origin and Fetch Metadata checks are a second layer.
    """
    if request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(403, "Missing app request header.")
    origin = request.headers.get("origin")
    if origin is not None and origin != settings.public_origin:
        raise HTTPException(403, "Requests from other sites are not allowed.")
    if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
        raise HTTPException(403, "Requests from other sites are not allowed.")


class SlidingWindowLimiter:
    """In-memory per-key limiter for request floods. Durable quotas live in the database."""

    def __init__(self, limit: int, window_seconds: float):
        self.limit = limit
        self.window = window_seconds
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()
        self.last_sweep = time.monotonic()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self.lock:
            if now - self.last_sweep > 300:
                for stale in [k for k, q in self.hits.items() if not q or now - q[-1] > self.window]:
                    del self.hits[stale]
                self.last_sweep = now
            hits = self.hits[key]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True


CSP = (
    "default-src 'self'; "
    "script-src 'self' https://challenges.cloudflare.com; "
    "frame-src https://challenges.cloudflare.com; "
    "connect-src 'self'; "
    "media-src 'self' blob:; "
    "img-src 'self' data:; "
    "style-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


class SecurityHeadersMiddleware:
    """Pure ASGI middleware, so streamed request and response bodies pass through untouched."""

    def __init__(self, app, settings: Settings):
        self.app = app
        headers = {
            b"x-content-type-options": b"nosniff",
            b"referrer-policy": b"no-referrer",
            b"x-frame-options": b"DENY",
            b"cross-origin-opener-policy": b"same-origin",
            b"cross-origin-resource-policy": b"same-origin",
            b"permissions-policy": b"microphone=(self), camera=(), geolocation=(), payment=()",
            b"content-security-policy": CSP.encode(),
        }
        if settings.production:
            headers[b"strict-transport-security"] = b"max-age=63072000; includeSubDomains"
        self.headers = list(headers.items())

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                existing = {name.lower() for name, _ in message.get("headers", [])}
                extra = [(n, v) for n, v in self.headers if n not in existing]
                if path.startswith(("/api/", "/internal/")) and b"cache-control" not in existing:
                    extra.append((b"cache-control", b"no-store"))
                message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        await self.app(scope, receive, send_wrapper)
