"""Structured JSON logging, correlation IDs, rate limiting, and security headers."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

_SECRET_REDACTION_RE = re.compile(
    r"(AIza[0-9A-Za-z_\-]{20,}|gsk_[0-9A-Za-z_\-]{20,}|Bearer\s+[0-9A-Za-z._\-]{16,})"
)


def redact_sensitive_log_text(text: str) -> str:
    """Redact API keys and bearer tokens before any structured log line is emitted."""
    return _SECRET_REDACTION_RE.sub("[REDACTED]", text)


class JsonLogFormatter(logging.Formatter):
    """Compact structured JSON log formatter with built-in secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive_log_text(record.getMessage()),
        }
        correlation_id = getattr(record, "correlation_id", None)
        if correlation_id:
            payload["correlation_id"] = correlation_id
        return json.dumps(payload)


def configure_structured_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure the ``antbox`` application logger with JSON output once."""
    logger = logging.getLogger("antbox")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    return logger


class SlidingWindowRateLimiter:
    """Thread-safe per-client-IP sliding-window limiter for single-instance APIs."""

    def __init__(self, limit_per_minute: int = 180) -> None:
        self.limit_per_minute = max(1, limit_per_minute)
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, client_key: str) -> bool:
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            bucket = self._hits[client_key]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit_per_minute:
                return False
            bucket.append(now)
            return True


MAX_REQUEST_BODY_BYTES = 256 * 1024
MAX_VOICE_BODY_BYTES = 5 * 1024 * 1024


class ObservabilityAndSecurityMiddleware(BaseHTTPMiddleware):
    """Adds correlation IDs, security headers, rate limiting, and request logs."""

    def __init__(self, app, *, rate_limiter: SlidingWindowRateLimiter) -> None:  # type: ignore[no-untyped-def]
        super().__init__(app)
        self._limiter = rate_limiter
        self._logger = configure_structured_logging()

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        supplied = request.headers.get("X-Correlation-ID") or ""
        # Only accept short, safe correlation IDs from clients (prevents log injection).
        if supplied and len(supplied) <= 64 and all(ch.isalnum() or ch in "-_." for ch in supplied):
            corr_id = supplied
        else:
            corr_id = f"REQ-{uuid.uuid4().hex[:12].upper()}"
        request.state.correlation_id = corr_id
        path = request.url.path

        # Input size limit: reject oversized request bodies before parsing.
        # Voice audio upload endpoints allow up to 5 MB; all other endpoints stay capped at 256 KB.
        max_bytes = (
            MAX_VOICE_BODY_BYTES
            if path.startswith("/api/v1/voice/transcribe")
            else MAX_REQUEST_BODY_BYTES
        )
        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit() and int(content_length) > max_bytes:
            return JSONResponse(
                status_code=413,
                content={"error_code": "payload_too_large", "error_message": "Request body too large."},
                headers={"X-Correlation-ID": corr_id},
            )

        # Rate-limit backend API routes (/api/*, /shortlist, /inbox/triage) while exempting
        # /health, /ready, static /assets/* bundles, and GET SPA document shell navigations.
        is_api_route = (
            path.startswith("/api/")
            or path == "/shortlist"
            or (path.startswith("/inbox/") and request.method != "GET")
        )
        if is_api_route:
            client_ip = request.client.host if request.client else "unknown"
            if not self._limiter.allow(client_ip):
                return JSONResponse(
                    status_code=429,
                    content={"error_code": "rate_limited", "error_message": "Too many requests."},
                    headers={"X-Correlation-ID": corr_id},
                )

        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)

        response.headers["X-Correlation-ID"] = corr_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(self), geolocation=()"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"

        self._logger.info(
            "%s %s -> %s (%.2fms)",
            request.method,
            path,
            response.status_code,
            elapsed_ms,
            extra={"correlation_id": corr_id},
        )
        return response
