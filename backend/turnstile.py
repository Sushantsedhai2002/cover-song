"""Cloudflare Turnstile server-side verification. Fails closed."""

from __future__ import annotations

import logging
import uuid
from urllib.parse import urlsplit

import httpx

from .config import Settings

VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
ACTION = "create_cover"
log = logging.getLogger("cover.turnstile")


async def verify(settings: Settings, token: str | None, ip: str, client: httpx.AsyncClient | None = None) -> bool:
    if not settings.turnstile_enabled:
        return True
    if not token or len(token) > 2048:
        return False
    data = {"secret": settings.turnstile_secret_key, "response": token, "remoteip": ip,
            "idempotency_key": str(uuid.uuid4())}
    try:
        if client is None:
            async with httpx.AsyncClient(timeout=10) as owned:
                response = await owned.post(VERIFY_URL, data=data)
        else:
            response = await client.post(VERIFY_URL, data=data)
        result = response.json()
    except (httpx.HTTPError, ValueError):
        log.warning("Turnstile verification unavailable")
        return False
    if not result.get("success"):
        return False
    expected_host = urlsplit(settings.public_url).hostname
    if result.get("hostname") and expected_host and result["hostname"] != expected_host:
        return False
    if result.get("action") and result["action"] != ACTION:
        return False
    return True
