"""Provider interface, normalized errors, image loading, circuit breaker."""
import base64
import math
import random
import threading
import time
from dataclasses import dataclass
from typing import Optional

from ..config import CONFIG
from ..multimodal import detect_image_mime, fetch_image_bytes


class ProviderError(RuntimeError):
    """Normalized upstream/provider failure."""

    def __init__(self, message, status=None, retryable=None, retry_after=None):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.retry_after = retry_after


@dataclass
class ImagePart:
    data: bytes
    mime: str


@dataclass
class ProviderResult:
    """Structured inference result supporting text and native tool calls."""
    text: str = ""
    tool_calls: list = None
    finish_reason: str = None
    model: str = None


class Provider:
    """Base class for inference providers.

    A provider must only be invoked when ``is_configured()`` is true. The
    registry handles ordering, fallback and circuit breaking; providers own
    their protocol, client pooling, timeouts and pre-content retries.
    """

    name = "base"

    def is_configured(self) -> bool:
        return False

    def models(self) -> dict:
        """Return {model_id: metadata} for configured/available models."""
        return {}

    def supports_model(self, model: str) -> bool:
        return model in self.models()

    def generate(self, model: str, prompt: str, images=None) -> str:
        raise NotImplementedError

    def generate_stream(self, model: str, prompt: str, images=None):
        raise NotImplementedError


def _valid_status(value) -> Optional[int]:
    if isinstance(value, int) and not isinstance(value, bool) \
            and 100 <= value <= 599:
        return value
    return None


def http_status_of(exc) -> Optional[int]:
    for attr in ("status", "status_code", "code"):
        status = _valid_status(getattr(exc, attr, None))
        if status is not None:
            return status
    response = getattr(exc, "response", None)
    return _valid_status(getattr(response, "status_code", None))


def is_caller_error(exc) -> bool:
    return http_status_of(exc) in (400, 413, 422)


def is_timeout(exc) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    return "timeout" in name or "timed out" in text or "timeout" in text


def is_retryable(exc) -> bool:
    if getattr(exc, "retryable", None) is not None:
        return bool(exc.retryable)
    if is_timeout(exc):
        return True
    status = http_status_of(exc)
    if status is not None:
        return status == 429 or status >= 500 or status == 408
    # Definitive web rejections are not safely repeatable.
    if "BardErrorInfo" in str(exc):
        return False
    return True


def _positive_seconds(value) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(seconds) or seconds <= 0:
        return None
    return seconds


def _header_value(headers, name):
    if headers is None:
        return None
    try:
        for key in (name, name.lower()):
            value = headers.get(key)
            if value is not None:
                return value
    except Exception:
        pass
    try:
        for key, value in headers.items():
            if str(key).lower() == name.lower():
                return value
    except Exception:
        pass
    return None


def parse_positive_seconds(value) -> Optional[float]:
    return _positive_seconds(value)


def retry_after_from_headers(headers) -> Optional[float]:
    return _positive_seconds(_header_value(headers, "Retry-After"))


def retry_after_seconds(exc) -> Optional[float]:
    if exc is None:
        return None
    explicit = _positive_seconds(getattr(exc, "retry_after", None))
    if explicit is not None:
        return explicit
    parsed = retry_after_from_headers(getattr(exc, "headers", None))
    if parsed is not None:
        return parsed
    response = getattr(exc, "response", None)
    return retry_after_from_headers(getattr(response, "headers", None))


def retry_after_header_value(exc, max_seconds=3600) -> Optional[str]:
    seconds = retry_after_seconds(exc)
    if seconds is None:
        return None
    try:
        cap = float(max_seconds)
    except (TypeError, ValueError):
        cap = 3600.0
    if not math.isfinite(cap) or cap <= 0:
        cap = 3600.0
    return str(max(1, int(math.ceil(min(seconds, cap)))))


def retry_delay(attempt: int, exc=None) -> float:
    base = float(CONFIG.get("retry_delay_sec", 2) or 2)
    delay = min(base * (2 ** max(0, attempt)), 30.0)
    retry_after = retry_after_seconds(exc)
    if retry_after is not None:
        return max(delay, min(retry_after, 60.0))
    return delay + random.uniform(0.0, min(1.0, delay * 0.25))


_ERROR_TOKEN_STATUSES = {
    "INVALID_ARGUMENT": 400,
    "INVALID_REQUEST_ERROR": 400,
    "INVALID_REQUEST": 400,
    "BAD_REQUEST": 400,
    "FAILED_PRECONDITION": 400,
    "OUT_OF_RANGE": 400,
    "UNAUTHENTICATED": 401,
    "AUTHENTICATION_ERROR": 401,
    "INVALID_API_KEY": 401,
    "PERMISSION_DENIED": 403,
    "PERMISSION_ERROR": 403,
    "INSUFFICIENT_PERMISSIONS": 403,
    "NOT_FOUND": 404,
    "NOT_FOUND_ERROR": 404,
    "RATE_LIMIT_EXCEEDED": 429,
    "RATE_LIMIT_ERROR": 429,
    "RESOURCE_EXHAUSTED": 429,
    "TOO_MANY_REQUESTS": 429,
    "INSUFFICIENT_QUOTA": 429,
    "INTERNAL": 500,
    "INTERNAL_ERROR": 500,
    "SERVER_ERROR": 500,
    "UNAVAILABLE": 503,
    "SERVICE_UNAVAILABLE": 503,
    "OVERLOADED": 503,
    "OVERLOADED_ERROR": 503,
    "DEADLINE_EXCEEDED": 504,
    "UPSTREAM_TIMEOUT": 504,
    "TIMEOUT": 504,
    "TIMEOUT_ERROR": 504,
}


def error_status_from_payload(error) -> Optional[int]:
    if isinstance(error, dict):
        for key in ("code", "status", "status_code"):
            status = _valid_status(error.get(key))
            if status is not None and status >= 400:
                return status
        for key in ("status", "code", "type"):
            value = error.get(key)
            if isinstance(value, str):
                status = _ERROR_TOKEN_STATUSES.get(value.strip().upper())
                if status is not None:
                    return status
        message = error.get("message")
    elif isinstance(error, str):
        message = error
    else:
        message = None
    if isinstance(message, str):
        text = message.lower()
        if any(hint in text for hint in (
                "rate limit", "rate-limit", "too many requests",
                "quota exceeded", "exceeded your current quota",
                "insufficient_quota")):
            return 429
        if any(hint in text for hint in ("timed out", "timeout", "deadline exceeded")):
            return 504
        if any(hint in text for hint in ("unavailable", "overloaded")):
            return 503
    return None


def _duration_seconds(value) -> Optional[float]:
    seconds = _positive_seconds(value)
    if seconds is not None:
        return seconds
    if isinstance(value, str) and value.strip().endswith("s"):
        return _positive_seconds(value.strip()[:-1])
    return None


def retry_after_from_error_payload(error, headers=None) -> Optional[float]:
    if isinstance(error, dict):
        for key in ("retry_after", "retryAfter"):
            seconds = _duration_seconds(error.get(key))
            if seconds is not None:
                return seconds
        details = error.get("details")
        if isinstance(details, list):
            for detail in details:
                if not isinstance(detail, dict):
                    continue
                seconds = _duration_seconds(
                    detail.get("retryDelay") or detail.get("retry_delay"))
                if seconds is not None:
                    return seconds
    return retry_after_from_headers(headers)


def error_event_details(error, headers=None) -> tuple:
    status = error_status_from_payload(error) or 502
    retryable = status in (408, 429) or status >= 500
    retry_after = retry_after_from_error_payload(error, headers)
    return status, retryable, retry_after


def load_images(images) -> list:
    """Normalize raw (bytes_or_url, mime) tuples into ImagePart objects."""
    parts = []
    for item in images or []:
        if isinstance(item, ImagePart):
            parts.append(item)
            continue
        if not (isinstance(item, tuple) and len(item) == 2):
            continue
        data, mime = item
        mime = mime or "image/png"
        if isinstance(data, str):
            data = fetch_image_bytes(data)
            mime = mime or "image/png"
        if not data:
            raise ProviderError("image fetch failed", status=400)
        if not isinstance(data, (bytes, bytearray)):
            raise ProviderError("unsupported image data", status=400)
        data = bytes(data)
        parts.append(ImagePart(data=data, mime=detect_image_mime(data, mime or "image/png")))
    return parts


def image_b64(image: ImagePart) -> str:
    return base64.b64encode(image.data).decode("ascii")


def data_url(image: ImagePart) -> str:
    return f"data:{image.mime};base64,{image_b64(image)}"


class CircuitBreaker:
    """Per-provider failure threshold with cooldown and half-open probe."""

    def __init__(self, failure_threshold=3, cooldown_seconds=60, clock=None):
        self.threshold = max(1, int(failure_threshold or 1))
        self.cooldown = max(0.0, float(cooldown_seconds or 0))
        self._clock = clock or time.monotonic
        self._state = {}
        self._lock = threading.Lock()

    def _entry(self, name):
        entry = self._state.get(name)
        if entry is None:
            entry = {
                "failures": 0,
                "open_until": 0.0,
                "opened": False,
                "last_reason": None,
            }
            self._state[name] = entry
        return entry

    def allow(self, name) -> bool:
        now = self._clock()
        with self._lock:
            entry = self._entry(name)
            return not entry["opened"] or entry["open_until"] <= now

    def is_open(self, name) -> bool:
        return not self.allow(name)

    def record_success(self, name):
        with self._lock:
            self._entry(name).update({
                "failures": 0,
                "open_until": 0.0,
                "opened": False,
                "last_reason": None,
            })

    def record_failure(self, name, reason: str = None):
        now = self._clock()
        with self._lock:
            entry = self._entry(name)
            entry["failures"] += 1
            if reason:
                entry["last_reason"] = reason
            if entry["opened"] or entry["failures"] >= self.threshold:
                entry["opened"] = True
                entry["open_until"] = now + self.cooldown

    def reset(self):
        with self._lock:
            self._state.clear()

    def last_reason(self, name):
        with self._lock:
            return self._entry(name).get("last_reason")

    def snapshot(self, name):
        now = self._clock()
        with self._lock:
            entry = self._entry(name)
            is_open = entry["opened"] and entry["open_until"] > now
            return {
                "state": "open" if is_open else "closed",
                "failures": entry["failures"],
                "retry_after_sec": int(max(0.0, entry["open_until"] - now)) if is_open else 0,
            }
