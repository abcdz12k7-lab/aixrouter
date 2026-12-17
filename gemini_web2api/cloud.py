"""Cloud gateway helpers: authentication, rate limiting, CORS, safe errors.

These helpers implement the production protections for the Aix Gemini
Gateway. They never log complete API keys or upstream credentials.
"""
import hashlib
import re
import secrets
import threading
import time
from collections import deque
from urllib.parse import parse_qs, urlparse

from .config import CONFIG, auth_required
from .providers.base import (
    http_status_of,
    is_caller_error,
    is_timeout as _is_upstream_timeout,
    retry_after_header_value,
)


class RequestTooLargeError(ValueError):
    """Request body exceeded MAX_REQUEST_BYTES."""


# --------------------------------------------------------------------------
# Authentication
# --------------------------------------------------------------------------

def candidate_keys(headers, path):
    """Extract gateway key candidates from a request.

    Supports OpenAI/Google styles, in order:
      Authorization: Bearer <key>, x-api-key, x-goog-api-key, ?key=<key>
    """
    candidates = []
    try:
        auth = headers.get("Authorization", "") if headers is not None else ""
    except Exception:
        auth = ""
    if auth and auth.startswith("Bearer "):
        candidates.append(auth[7:].strip())
    if headers is not None:
        for name in ("x-api-key", "x-goog-api-key"):
            value = headers.get(name, "")
            if value:
                candidates.append(value.strip())
    try:
        query = parse_qs(urlparse(path or "").query)
        for value in query.get("key", []):
            if value:
                candidates.append(value)
    except Exception:
        pass
    return [c for c in candidates if c]


def matched_key_fingerprint(candidates, keys):
    """Return a non-sensitive fingerprint of the matching key, or None.

    Comparison uses secrets.compare_digest (constant-time per candidate).
    The fingerprint is sha256(key)[:16] -- safe to use as a rate-limit
    identity, never exposes the key itself.
    """
    if not keys:
        return None
    for candidate in candidates:
        for key in keys:
            try:
                if secrets.compare_digest(candidate, str(key)):
                    return hashlib.sha256(str(key).encode()).hexdigest()[:16]
            except Exception:
                continue
    return None


def is_authorized(headers, path, config=None):
    """(allowed, fingerprint) for a request against CONFIG."""
    if config is None:
        config = CONFIG
    if not auth_required(config):
        return True, None
    fingerprint = matched_key_fingerprint(
        candidate_keys(headers, path), config.get("api_keys") or [])
    return fingerprint is not None, fingerprint


# --------------------------------------------------------------------------
# Rate limiting (per-key, sliding window)
# --------------------------------------------------------------------------

class RateLimiter:
    """Bounded in-memory sliding-window rate limiter.

    limit_per_minute == 0 disables limiting. State is per-process (a
    single-instance Render web service is the intended deployment);
    no conversation or key material is persisted.
    """

    def __init__(self, limit_per_minute=30, window_sec=60):
        self.limit = int(limit_per_minute or 0)
        self.window = float(window_sec)
        self._hits = {}
        self._lock = threading.Lock()

    def allow(self, identity):
        """Return (allowed, retry_after_seconds)."""
        if self.limit <= 0:
            return True, 0
        now = time.monotonic()
        cutoff = now - self.window
        with self._lock:
            bucket = self._hits.get(identity)
            if bucket is None:
                bucket = deque()
                self._hits[identity] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                retry_after = max(1, int(bucket[0] + self.window - now) + 1)
                return False, retry_after
            bucket.append(now)
            # Opportunistic cleanup so identities cannot grow unbounded.
            if len(self._hits) > 5000:
                empty = [k for k, v in self._hits.items()
                         if not v or v[-1] <= cutoff]
                for k in empty:
                    self._hits.pop(k, None)
            return True, 0


# --------------------------------------------------------------------------
# CORS
# --------------------------------------------------------------------------

def cors_allow_origin(origin, allowed_origins):
    """Return the Access-Control-Allow-Origin value, or None (no CORS).

    Default behaviour is deny-by-default: no origins are allowed unless
    ALLOWED_ORIGINS is explicitly configured. The literal "*" may be
    configured by operators who deliberately want open CORS; responses
    never combine "*" with credentials.
    """
    if not origin:
        return None
    allowed = [str(o).strip() for o in (allowed_origins or []) if str(o).strip()]
    if not allowed:
        return None
    if "*" in allowed:
        return "*"
    if origin in allowed:
        return origin
    return None


# --------------------------------------------------------------------------
# Safe errors / redaction
# --------------------------------------------------------------------------

_SECRET_PATTERNS = [
    (re.compile(r"Bearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE), "Bearer [REDACTED]"),
    (re.compile(r"sk-[A-Za-z0-9._\-]+"), "[REDACTED]"),
    (re.compile(r"(?i)(key=)[^&\s'\"]+"), r"\1[REDACTED]"),
    (re.compile(r"SAPISIDHASH\s+\S+"), "SAPISIDHASH [REDACTED]"),
    (re.compile(r"(?i)(cookie\s*[:=]\s*)[^\s'\"]+"), r"\1[REDACTED]"),
]


def redact(text, max_len=300):
    s = str(text or "")
    for pattern, replacement in _SECRET_PATTERNS:
        s = pattern.sub(replacement, s)
    s = " ".join(s.split())
    if len(s) > max_len:
        s = s[:max_len].rstrip() + "..."
    return s


def safe_error_message(exc, default="upstream error"):
    msg = redact(exc)
    return msg or default


def is_timeout_error(exc):
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    return (_is_upstream_timeout(exc) or "timeout" in name
            or "timed out" in text or "timeout" in text)


def upstream_error_status(exc):
    """Map an upstream exception to (http_status, safe_message)."""
    if is_timeout_error(exc):
        return 504, "upstream request timed out"
    status = http_status_of(exc)
    if status in (408, 504):
        return 504, "upstream request timed out"
    if status in (429, 503) or is_caller_error(exc):
        return status, f"upstream error: {safe_error_message(exc)}"
    return 502, f"upstream error: {safe_error_message(exc)}"


def upstream_retry_after(exc, max_seconds=3600):
    """Return a safe integer Retry-After header value, or None."""
    return retry_after_header_value(exc, max_seconds=max_seconds)


def strip_query(path):
    """Path without query string -- safe for access logs (may carry ?key=)."""
    try:
        return urlparse(path or "").path or "/"
    except Exception:
        return "/"
