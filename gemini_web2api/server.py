"""HTTP server: OpenAI-compatible API endpoints."""
import json
import threading
import time
import uuid
import re
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn
from urllib.parse import unquote, urlparse

from . import __version__
from .cloud import (
    RateLimiter,
    RequestTooLargeError,
    cors_allow_origin,
    is_authorized,
    redact,
    safe_error_message,
    strip_query,
    upstream_error_status,
    upstream_retry_after,
)
from .config import CONFIG
from .gemini import HAS_HTTPX, UpstreamChallengeError, generate, generate_stream, log
from .models import MODELS, resolve_model
from .multimodal import detect_image_mime, fetch_image_bytes, upload_image
from .providers import ProviderError, ROLE_ALIASES, get_registry
from .providers.base import ProviderResult, http_status_of, is_caller_error
from .tools import google_contents_to_prompt, messages_to_prompt, parse_google_function_calls, parse_tool_calls

_ERROR_TYPES = {
    400: ("invalid_request_error", "invalid_request"),
    401: ("authentication_error", "invalid_api_key"),
    403: ("permission_error", "insufficient_permissions"),
    404: ("invalid_request_error", "not_found"),
    405: ("invalid_request_error", "method_not_allowed"),
    413: ("invalid_request_error", "request_too_large"),
    422: ("invalid_request_error", "invalid_request"),
    429: ("rate_limit_error", "rate_limit_exceeded"),
    500: ("server_error", "internal_error"),
    502: ("server_error", "upstream_error"),
    503: ("server_error", "service_unavailable"),
    504: ("server_error", "upstream_timeout"),
}

_GOOGLE_STATUSES = {
    400: "INVALID_ARGUMENT",
    401: "UNAUTHENTICATED",
    403: "PERMISSION_DENIED",
    404: "NOT_FOUND",
    405: "INVALID_ARGUMENT",
    413: "INVALID_ARGUMENT",
    422: "INVALID_ARGUMENT",
    429: "RESOURCE_EXHAUSTED",
    500: "INTERNAL",
    502: "UNAVAILABLE",
    503: "UNAVAILABLE",
    504: "DEADLINE_EXCEEDED",
}

_START_TIME = time.monotonic()


def _usage(prompt: str, text: str) -> dict:
    p = len(prompt) // 4
    c = len(text or "") // 4
    return {"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c}


def _upload_images(images: list) -> list:
    """Upload images and return list of file references. Returns None if no images."""
    if not images:
        return None
    file_refs = []
    for item in images:
        if not (isinstance(item, tuple) and len(item) == 2):
            continue
        data, mime = item
        if isinstance(data, str):
            data = fetch_image_bytes(data)
            mime = mime or "image/png"
        if not data:
            raise RuntimeError("image fetch failed")
        mime = detect_image_mime(data, mime or "image/png")
        try:
            ref = upload_image(data, "image.png", mime or "image/png")
            file_refs.append(ref)
        except Exception as e:
            raise RuntimeError(f"image upload failed: {e}") from e
    return file_refs if file_refs else None


def _provider_routes(resolved):
    """Ordered routes to try for one request, honoring fallback + breaker."""
    routes = list(resolved.routes)
    if not routes:
        return []
    if not CONFIG.get("enable_provider_fallback", True):
        return routes[:1]
    breaker = get_registry().breaker
    available = [r for r in routes if breaker.allow(r.provider.name)]
    # If every route is open, still probe the first rather than returning a
    # synthetic failure; success closes the circuit again.
    return available or routes[:1]


def _close_stream(gen):
    close = getattr(gen, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def _failure_reason(exc):
    if isinstance(exc, UpstreamChallengeError) or "anti-bot" in str(exc).lower() or "sorry" in str(exc).lower():
        return "challenged"
    if http_status_of(exc) == 429:
        return "rate_limited"
    return None


def _iter_text_deltas(gen):
    """Stream text deltas or native tool_call chunks; reject invalid delta types."""
    for delta in gen:
        if delta is None or delta == "":
            continue
        if isinstance(delta, dict) and "tool_calls" in delta:
            yield delta
            continue
        if not isinstance(delta, str):
            raise ProviderError(
                "provider returned a non-text stream delta",
                status=502, retryable=True)
        yield delta


def _tracked_remainder(gen, provider_name):
    breaker = get_registry().breaker
    try:
        yield from gen
    except Exception as exc:
        if not is_caller_error(exc):
            breaker.record_failure(provider_name)
        raise
    else:
        breaker.record_success(provider_name)
    finally:
        _close_stream(gen)


def _call_provider_generate(provider, model, prompt, images, options=None):
    if options:
        try:
            return provider.generate(model, prompt, images, options=options)
        except TypeError as exc:
            if "options" not in str(exc):
                raise
    return provider.generate(model, prompt, images)


def _call_provider_stream(provider, model, prompt, images, options=None):
    if options:
        try:
            return provider.generate_stream(model, prompt, images, options=options)
        except TypeError as exc:
            if "options" not in str(exc):
                raise
    return provider.generate_stream(model, prompt, images)


def _run_provider_generate(resolved, prompt, images, options=None, request_id=None):
    """Non-streaming dispatch with same-model provider fallback."""
    registry = get_registry()
    routes = _provider_routes(resolved)
    last_exc = None
    for idx, route in enumerate(routes):
        t0 = time.monotonic()
        try:
            res = _call_provider_generate(route.provider, route.model, prompt, images, options)
            if isinstance(res, ProviderResult):
                has_content = bool((res.text or "").strip()) or bool(res.tool_calls)
                if not has_content:
                    raise ProviderError(
                        f"provider {route.provider_name} returned an empty response",
                        status=502, retryable=False)
            elif not isinstance(res, str) or not res.strip():
                raise ProviderError(
                    f"provider {route.provider_name} returned an empty response",
                    status=502, retryable=False)
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            if is_caller_error(exc):
                raise
            registry.breaker.record_failure(route.provider.name, reason=_failure_reason(exc))
            last_exc = exc
            log(f"req={request_id or '-'} provider={route.provider_name} model={route.model} "
                f"status=error err={type(exc).__name__} latency_ms={latency_ms}")
            if idx < len(routes) - 1:
                log(f"Provider {route.provider_name} failed ({type(exc).__name__}); trying fallback")
                continue
            raise
        latency_ms = int((time.monotonic() - t0) * 1000)
        registry.breaker.record_success(route.provider.name)
        log(f"req={request_id or '-'} provider={route.provider_name} model={route.model} "
            f"status=ok latency_ms={latency_ms}")
        return res
    if last_exc is not None:
        raise last_exc
    raise ProviderError("no provider configured for requested model", status=503, retryable=False)


def _start_provider_stream(resolved, prompt, images, options=None, request_id=None):
    """Prime a streaming route until its first delta or pre-content failure.

    Returns ``(remainder_generator, first_delta)``. A failed route is only
    retried on another same-model provider while nothing has been emitted.
    Failures after the first delta are surfaced in-band and never fall back.
    """
    registry = get_registry()
    routes = _provider_routes(resolved)
    last_exc = None
    for idx, route in enumerate(routes):
        gen = None
        t0 = time.monotonic()
        try:
            gen = _call_provider_stream(route.provider, route.model, prompt, images, options)
            first_delta = next(gen, None)
            valid_first = (
                (isinstance(first_delta, str) and bool(first_delta.strip()))
                or (isinstance(first_delta, dict) and bool(first_delta.get("tool_calls")))
            )
            if not valid_first:
                raise ProviderError(
                    f"provider {route.provider_name} returned an empty stream",
                    status=502, retryable=False)
        except Exception as exc:
            _close_stream(gen)
            latency_ms = int((time.monotonic() - t0) * 1000)
            if is_caller_error(exc):
                raise
            registry.breaker.record_failure(route.provider.name, reason=_failure_reason(exc))
            last_exc = exc
            log(f"req={request_id or '-'} provider={route.provider_name} model={route.model} "
                f"stream_start=error err={type(exc).__name__} latency_ms={latency_ms}")
            if idx < len(routes) - 1:
                log(f"Provider {route.provider_name} stream failed ({type(exc).__name__}); trying fallback")
                continue
            raise
        ttft_ms = int((time.monotonic() - t0) * 1000)
        log(f"req={request_id or '-'} provider={route.provider_name} model={route.model} "
            f"stream_start=ok ttft_ms={ttft_ms}")
        return _tracked_remainder(gen, route.provider.name), first_delta
    if last_exc is not None:
        raise last_exc
    raise ProviderError("no provider configured for requested model", status=503, retryable=False)


class GeminiHandler(BaseHTTPRequestHandler):
    # HTTP/1.0 (one request per connection): SSE responses have no
    # Content-Length, so the connection must close at end-of-stream for
    # clients (and Render's proxy) to detect completion. Upstream
    # connection reuse is handled by the pooled httpx client instead.

    def log_message(self, fmt, *args):
        client_ip = self.client_address[0] if self.client_address else "-"
        # Strip the query string: ?key=<api-key> must never reach logs.
        text = fmt % args
        text = re.sub(r"(\s)(\S+)", lambda m: m.group(1) + strip_query(m.group(2))
                      if m.group(2).startswith("/") else m.group(0), text)
        log(f"{client_ip} {redact(text, max_len=500)}")

    # -- response helpers -------------------------------------------------

    def _request_id(self):
        rid = getattr(self, "_req_id", None)
        if rid:
            return rid
        incoming = ""
        try:
            incoming = (self.headers.get("X-Request-Id") or "").strip()
        except Exception:
            incoming = ""
        if incoming and re.fullmatch(r"[A-Za-z0-9._\-]{1,64}", incoming):
            rid = incoming
        else:
            rid = f"req_{uuid.uuid4().hex[:12]}"
        self._req_id = rid
        return rid

    def _cors_origin(self):
        return cors_allow_origin(self.headers.get("Origin", ""),
                                 CONFIG.get("allowed_origins") or [])

    def _send_cors_headers(self):
        origin = self._cors_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def send_json(self, data, status=200, extra_headers=None):
        try:
            body = json.dumps(data, ensure_ascii=False).encode()
        except (TypeError, ValueError):
            body = b'{"error": {"message": "internal serialization error"}}'
            status = 500
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.send_header("X-Request-Id", self._request_id())
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for name, value in extra_headers.items():
                self.send_header(name, str(value))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if getattr(self, "_head_only", False):
            return
        self.wfile.write(body)

    def _send_error(self, message, status, google=False, extra_headers=None, param=None):
        message = redact(message)
        if google:
            body = {"error": {"code": status, "message": message,
                              "status": _GOOGLE_STATUSES.get(status, "UNKNOWN")}}
        else:
            err_type, code = _ERROR_TYPES.get(status, ("server_error", "internal_error"))
            body = {"error": {"message": message, "type": err_type, "code": code, "param": param}}
        self.send_json(body, status, extra_headers=extra_headers)

    def _send_method_not_allowed(self, allowed="GET, POST, OPTIONS"):
        path = self._route_path()
        self._send_error(
            f"method {self.command} not allowed for {path}",
            405,
            google=path.startswith("/v1beta"),
            extra_headers={"Allow": allowed},
        )

    def _send_upstream_error(self, exc, google=False):
        status, message = upstream_error_status(exc)
        extra_headers = None
        if status in (429, 503):
            retry_after = upstream_retry_after(exc)
            if retry_after is not None:
                extra_headers = {"Retry-After": retry_after}
        self._send_error(message, status, google=google,
                         extra_headers=extra_headers)

    def _model_error(self, err, google=False):
        """Map a resolve_model error to 404 (unknown) or 400 (invalid)."""
        status = 404 if str(err).startswith("Unknown model") else 400
        self._send_error(err, status, google=google)

    def _start_sse(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Request-Id", self._request_id())
        self._send_cors_headers()
        self.end_headers()

    # -- request helpers --------------------------------------------------

    def _route_path(self):
        try:
            return urlparse(self.path or "/").path or "/"
        except Exception:
            return "/"

    def _parse_body(self, body: bytes):
        """Parse JSON object body; None for invalid/non-object JSON."""
        try:
            parsed = json.loads(body)
        except (json.JSONDecodeError, ValueError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def _max_body_bytes(self):
        try:
            return int(CONFIG.get("max_request_bytes") or 2097152)
        except (TypeError, ValueError):
            return 2097152

    def _read_request_body(self) -> bytes:
        limit = self._max_body_bytes()
        transfer_encoding = self.headers.get("Transfer-Encoding", "")
        if "chunked" in transfer_encoding.lower():
            chunks = []
            total = 0
            while True:
                size_line = self.rfile.readline()
                if not size_line:
                    break
                size_text = size_line.split(b";", 1)[0].strip()
                try:
                    size = int(size_text, 16)
                except ValueError:
                    raise ValueError("invalid chunked request body")
                if size == 0:
                    while True:
                        trailer = self.rfile.readline()
                        if trailer in (b"\r\n", b"\n", b""):
                            break
                    break
                total += size
                if total > limit:
                    self.close_connection = True
                    raise RequestTooLargeError("request body too large")
                chunks.append(self.rfile.read(size))
                self.rfile.read(2)
            return b"".join(chunks)

        raw_length = self.headers.get("Content-Length", "0") or "0"
        try:
            length = int(raw_length)
        except ValueError:
            raise ValueError("invalid Content-Length")
        if length < 0:
            raise ValueError("invalid Content-Length")
        if length > limit:
            self.close_connection = True
            raise RequestTooLargeError("request body too large")
        return self.rfile.read(length) if length else b""

    def _authorized(self):
        """Backward-compatible boolean wrapper (constant-time compare)."""
        allowed, fingerprint = is_authorized(self.headers, self.path, CONFIG)
        self._key_fingerprint = fingerprint
        return allowed

    def _identity(self):
        fingerprint = getattr(self, "_key_fingerprint", None)
        if fingerprint:
            return f"key:{fingerprint}"
        ip = self.client_address[0] if self.client_address else "unknown"
        return f"ip:{ip}"

    def _check_rate_limit(self):
        limiter = getattr(self.server, "rate_limiter", None)
        if limiter is None:
            limiter = self.server.rate_limiter = RateLimiter(
                CONFIG.get("rate_limit_per_minute") or 0)
        # Honour a changed limit without recreating buckets.
        try:
            limiter.limit = int(CONFIG.get("rate_limit_per_minute") or 0)
        except (TypeError, ValueError):
            pass
        allowed, retry_after = limiter.allow(self._identity())
        if not allowed:
            self.send_json(
                {"error": {"message": "rate limit exceeded",
                           "type": "rate_limit_error",
                           "code": "rate_limit_exceeded"}},
                429, extra_headers={"Retry-After": retry_after})
        return allowed

    def _acquire_slot(self):
        semaphore = getattr(self.server, "inflight_semaphore", None)
        if semaphore is None:
            try:
                value = int(CONFIG.get("max_concurrent_requests") or 3)
            except (TypeError, ValueError):
                value = 3
            semaphore = self.server.inflight_semaphore = threading.BoundedSemaphore(
                max(1, value))
        if not semaphore.acquire(blocking=False):
            self._send_error(
                "service is at maximum concurrency, please retry shortly",
                503, extra_headers={"Retry-After": 1})
            return False
        return True

    def _release_slot(self):
        semaphore = getattr(self.server, "inflight_semaphore", None)
        if semaphore is not None:
            try:
                semaphore.release()
            except ValueError:
                pass

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("X-Request-Id", self._request_id())
        origin = self._cors_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers",
                             "Authorization, Content-Type, x-api-key, x-goog-api-key, X-Request-Id")
            self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_PUT(self):
        self._send_method_not_allowed()

    def do_DELETE(self):
        self._send_method_not_allowed()

    def do_PATCH(self):
        self._send_method_not_allowed()

    def do_HEAD(self):
        self._head_only = True
        try:
            self.do_GET()
        finally:
            self._head_only = False

    def do_GET(self):
        try:
            path = self._route_path()
            # Public, lightweight routes (no auth, no upstream call).
            if path == "/health":
                self.send_json({"status": "healthy"})
                return
            if path == "/ready":
                registry = get_registry()
                providers_summary = registry.provider_summary()
                ai_ready = any(p.get("available") for p in providers_summary)
                self.send_json({
                    "status": "ready" if ai_ready else "degraded",
                    "ai_ready": ai_ready,
                    "version": __version__,
                    "checks": {
                        "streaming": "httpx" if HAS_HTTPX else "buffered",
                        "tool_calling": bool(CONFIG.get("enable_tool_calling", True)),
                    },
                    "providers": providers_summary,
                    "uptime_sec": int(time.monotonic() - _START_TIME),
                })
                return
            if path == "/":
                self.send_json({
                    "name": CONFIG.get("app_name") or "Aix Gemini Gateway",
                    "status": "running",
                    "version": __version__,
                })
                return
            if path.startswith("/v1"):
                if not self._authorized():
                    self._send_error("invalid api key", 401,
                                     google=path.startswith("/v1beta"))
                    return
                if not self._check_rate_limit():
                    return
                if path == "/v1/models":
                    data = []
                    for item in get_registry().catalog().values():
                        entry = {
                            "id": item["id"], "object": "model",
                            "created": item["created"],
                            "owned_by": item["owned_by"],
                            "description": item["description"],
                        }
                        if item.get("capabilities"):
                            entry["capabilities"] = item["capabilities"]
                        if item.get("context_window"):
                            entry["context_window"] = item["context_window"]
                        if item.get("max_output_tokens"):
                            entry["max_output_tokens"] = item["max_output_tokens"]
                        data.append(entry)
                    self.send_json({"object": "list", "data": data})
                elif path.startswith("/v1/models/"):
                    raw_id = path[len("/v1/models/"):]
                    model_id = unquote(raw_id)
                    item = None
                    if raw_id and "/" not in raw_id:
                        reg = get_registry()
                        item = reg.catalog().get(model_id)
                        if item is None and model_id in ROLE_ALIASES:
                            auto_res = reg.resolve(model_id)
                            if not auto_res.error and auto_res.routes:
                                item = {
                                    "id": model_id, "created": 1700000000,
                                    "owned_by": "aix-gateway",
                                    "description": f"Smart alias ({auto_res.routes[0].provider_name}:{auto_res.routes[0].model})",
                                    "providers": [r.provider_name for r in auto_res.routes],
                                    "capabilities": {"streaming": True, "tool_calling": True, "vision": True},
                                }
                    if item is None:
                        self._send_error(f"model not found: {model_id}", 404)
                    else:
                        resp_item = {
                            "id": item["id"], "object": "model",
                            "created": item["created"], "owned_by": item["owned_by"],
                            "description": item["description"],
                            "providers": list(item.get("providers") or []),
                        }
                        if item.get("capabilities"):
                            resp_item["capabilities"] = item["capabilities"]
                        if item.get("context_window"):
                            resp_item["context_window"] = item["context_window"]
                        if item.get("max_output_tokens"):
                            resp_item["max_output_tokens"] = item["max_output_tokens"]
                        self.send_json(resp_item)
                elif path == "/v1beta/models":
                    models = []
                    for item in get_registry().catalog().values():
                        mid = item["id"]
                        models.append({
                            "name": f"models/{mid}",
                            "displayName": mid,
                            "description": item["description"],
                            "supportedGenerationMethods": ["generateContent", "streamGenerateContent"],
                        })
                    self.send_json({"models": models})
                elif path.startswith("/v1beta/models/"):
                    raw_id = path[len("/v1beta/models/"):]
                    model_id = unquote(raw_id)
                    item = None
                    if raw_id and "/" not in raw_id:
                        item = get_registry().catalog().get(model_id)
                    if item is None:
                        self._send_error(f"models/{model_id} is not found", 404, google=True)
                    else:
                        self.send_json({
                            "name": f"models/{item['id']}",
                            "displayName": item["id"],
                            "description": item["description"],
                            "supportedGenerationMethods": ["generateContent", "streamGenerateContent"],
                        })
                elif path in ("/v1/chat/completions", "/v1/responses"):
                    self._send_method_not_allowed("POST, OPTIONS")
                else:
                    self._send_error("not found", 404,
                                     google=path.startswith("/v1beta"))
                return
            self._send_error("not found", 404)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        slot_acquired = False
        try:
            path = self._route_path()
            is_google = path.startswith("/v1beta")
            if path.startswith("/v1"):
                if not self._authorized():
                    self._send_error("invalid api key", 401, google=is_google)
                    return
                if not self._check_rate_limit():
                    return
            if path in ("/v1/chat/completions", "/v1/responses") \
                    or ":generateContent" in path or ":streamGenerateContent" in path:
                if not self._acquire_slot():
                    return
                slot_acquired = True
            try:
                body = self._read_request_body()
            except RequestTooLargeError:
                self._send_error("request body too large", 413, google=is_google)
                return
            except ValueError as e:
                self._send_error(safe_error_message(e, "invalid request body"),
                                 400, google=is_google)
                return
            if path == "/v1/chat/completions":
                self._handle_chat(body)
            elif path == "/v1/responses":
                self._handle_responses(body)
            elif ":streamGenerateContent" in path:
                self._handle_google_generate(body, stream=True)
            elif ":generateContent" in path:
                self._handle_google_generate(body, stream=False)
            elif path in ("/health", "/ready", "/", "/v1/models", "/v1beta/models") \
                    or path.startswith("/v1/models/") or path.startswith("/v1beta/models/"):
                self._send_method_not_allowed("GET, HEAD, OPTIONS")
            else:
                self._send_error("not found", 404, google=is_google)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            log(f"POST error: {type(e).__name__}")
            try:
                self._send_error("internal server error", 500)
            except Exception:
                pass
        finally:
            if slot_acquired:
                self._release_slot()

    def _extract_generation_options(self, req: dict, is_responses: bool = False):
        """Validate and extract optional generation parameters.

        Returns (options_dict, error_tuple_or_none) where error_tuple is (msg, param).
        """
        options = {}
        if "temperature" in req and req["temperature"] is not None:
            temp = req["temperature"]
            if isinstance(temp, bool) or not isinstance(temp, (int, float)) or not (0.0 <= float(temp) <= 2.0):
                return None, ("temperature must be a number between 0 and 2", "temperature")
            options["temperature"] = float(temp)

        max_key = "max_output_tokens" if is_responses else (
            "max_completion_tokens" if "max_completion_tokens" in req else "max_tokens"
        )
        if max_key in req and req[max_key] is not None:
            mt = req[max_key]
            if isinstance(mt, bool) or not isinstance(mt, int) or mt < 1:
                return None, (f"{max_key} must be a positive integer", max_key)
            options["max_tokens"] = mt

        if "stop" in req and req["stop"] is not None:
            stop = req["stop"]
            if isinstance(stop, str):
                options["stop"] = stop
            elif isinstance(stop, list) and all(isinstance(s, str) for s in stop):
                options["stop"] = stop[:4]
            else:
                return None, ("stop must be a string or list of strings", "stop")

        if "response_format" in req and req["response_format"] is not None:
            rf = req["response_format"]
            if not isinstance(rf, dict) or rf.get("type") not in ("text", "json_object", "json_schema"):
                return None, ("response_format.type must be text, json_object, or json_schema", "response_format")
            options["response_format"] = rf

        return options, None

    # ─── /v1/chat/completions ─────────────────────────────────────────────────

    def _handle_chat(self, body: bytes):
        req = self._parse_body(body)
        if req is None:
            self._send_error("invalid JSON", 400)
            return
        resolved = get_registry().resolve(req.get("model", CONFIG["default_model"]))
        if resolved.error:
            self._model_error(resolved.error)
            return
        model_name = resolved.name
        if "messages" in req and not isinstance(req.get("messages"), list):
            self._send_error("messages must be a list", 400, param="messages")
            return
        messages = req.get("messages", [])
        if any(not isinstance(m, dict) for m in messages):
            self._send_error("each message must be a JSON object", 422, param="messages")
            return

        options, opt_err = self._extract_generation_options(req, is_responses=False)
        if opt_err:
            self._send_error(opt_err[0], 422, param=opt_err[1])
            return

        tools = req.get("tools") if CONFIG.get("enable_tool_calling", True) else None
        tool_choice = req.get("tool_choice", "auto")
        prompt, images = messages_to_prompt(messages, tools, tool_choice)
        if not prompt.strip():
            self._send_error("empty prompt", 400, param="messages")
            return

        if not resolved.is_web:
            options["messages"] = messages
            if tools:
                options["tools"] = tools
                options["tool_choice"] = tool_choice
                if "parallel_tool_calls" in req:
                    options["parallel_tool_calls"] = bool(req["parallel_tool_calls"])

        stream = bool(req.get("stream", False))
        if stream and not CONFIG.get("enable_streaming", True):
            self._send_error("streaming is disabled on this gateway", 400)
            return
        cid = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        req_id = self._request_id()
        native_stream_tools = (not resolved.is_web)

        if stream and ((not tools or tool_choice == "none") or native_stream_tools):
            # Prime the upstream stream before sending SSE headers so an
            # upstream failure before any content is a normal JSON error
            # (502/504) instead of a silent empty 200 stream.
            try:
                gen, first_delta = _start_provider_stream(
                    resolved, prompt, images, options=options, request_id=req_id)
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as e:
                self._send_upstream_error(e)
                return
            try:
                self._start_sse()
            except Exception:
                _close_stream(gen)
                raise

            def write_chunk(delta_obj, finish=None):
                chunk = {"id": cid, "object": "chat.completion.chunk",
                         "created": int(time.time()), "model": model_name,
                         "choices": [{"index": 0, "delta": delta_obj,
                                      "finish_reason": finish}]}
                self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()

            try:
                write_chunk({"role": "assistant"})
                saw_tool_calls = False

                def emit_delta(d):
                    nonlocal saw_tool_calls
                    if isinstance(d, dict) and "tool_calls" in d:
                        saw_tool_calls = True
                        tcs = []
                        for i, tc in enumerate(d["tool_calls"]):
                            item = dict(tc)
                            item.setdefault("index", i)
                            tcs.append(item)
                        write_chunk({"tool_calls": tcs})
                    elif isinstance(d, str) and d:
                        write_chunk({"content": d})

                if first_delta is not None:
                    emit_delta(first_delta)
                for delta in _iter_text_deltas(gen):
                    emit_delta(delta)
                write_chunk({}, "tool_calls" if saw_tool_calls else "stop")
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                # Headers are already sent: report the failure in-band and
                # terminate without finish_reason=stop or [DONE].
                log(f"Stream error: {type(e).__name__}")
                status, message = upstream_error_status(e)
                err_type, code = _ERROR_TYPES.get(status, ("server_error", "internal_error"))
                err_event = {"error": {"message": message, "type": err_type, "code": code}}
                try:
                    self.wfile.write(f"data: {json.dumps(err_event, ensure_ascii=False)}\n\n".encode())
                    self.wfile.flush()
                except Exception:
                    pass
            finally:
                _close_stream(gen)
            return

        try:
            res = _run_provider_generate(
                resolved, prompt, images, options=options, request_id=req_id)
        except Exception as e:
            self._send_upstream_error(e)
            return

        tool_calls = None
        if isinstance(res, ProviderResult):
            text = res.text or ""
            tool_calls = res.tool_calls or None
        else:
            text = res
            if tools and text and tool_choice != "none":
                text, tool_calls = parse_tool_calls(text)

        requires_tool = bool(tools) and (
            tool_choice == "required"
            or (isinstance(tool_choice, dict) and bool(tool_choice.get("function", {}).get("name")))
        )
        if requires_tool and not tool_calls:
            self._send_error(
                "tool_choice required could not be satisfied by the selected provider",
                422,
                param="tool_choice",
            )
            return

        msg = {"role": "assistant", "content": text or None}
        if tool_calls:
            msg["tool_calls"] = tool_calls
        finish = "tool_calls" if tool_calls else "stop"

        if stream:
            self._start_sse()
            chunk = {"id": cid, "object": "chat.completion.chunk", "created": int(time.time()),
                     "model": model_name, "choices": [{"index": 0, "delta": msg, "finish_reason": finish}]}
            self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        else:
            self.send_json({
                "id": cid, "object": "chat.completion", "created": int(time.time()),
                "model": model_name,
                "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
                "usage": {"prompt_tokens": len(prompt)//4, "completion_tokens": len(text or "")//4,
                          "total_tokens": (len(prompt)+len(text or ""))//4},
            })

    # ─── /v1/responses (Codex CLI) ───────────────────────────────────────────

    def _handle_responses(self, body: bytes):
        req = self._parse_body(body)
        if req is None:
            self._send_error("invalid JSON", 400)
            return
        resolved = get_registry().resolve(req.get("model", CONFIG["default_model"]))
        if resolved.error:
            self._model_error(resolved.error)
            return
        model_name = resolved.name
        if req.get("stream") and not CONFIG.get("enable_streaming", True):
            self._send_error("streaming is disabled on this gateway", 400)
            return

        input_items = req.get("input", [])
        tools = req.get("tools") if CONFIG.get("enable_tool_calling", True) else None
        messages = []
        if req.get("instructions"):
            messages.append({"role": "system", "content": req["instructions"]})
        if isinstance(input_items, str):
            messages.append({"role": "user", "content": input_items})
        elif isinstance(input_items, list):
            for item in input_items:
                if isinstance(item, str):
                    messages.append({"role": "user", "content": item})
                elif isinstance(item, dict):
                    if item.get("type") == "function_call_output":
                        messages.append({"role": "tool", "tool_call_id": item.get("call_id", ""),
                                         "name": item.get("name", ""), "content": item.get("output", "")})
                    elif item.get("type") in ("input_text", "input_image", "image"):
                        messages.append({"role": "user", "content": [item]})
                    elif item.get("role") == "assistant" or (item.get("type") == "message" and item.get("role") == "assistant"):
                        cp = item.get("content", [])
                        text_acc, tc_list = "", []
                        if isinstance(cp, list):
                            for c in cp:
                                if isinstance(c, dict):
                                    if c.get("type") == "output_text":
                                        text_acc += c.get("text", "")
                                    elif c.get("type") == "function_call":
                                        tc_list.append(c)
                        elif isinstance(cp, str):
                            text_acc = cp
                        m = {"role": "assistant", "content": text_acc or None}
                        if tc_list:
                            m["tool_calls"] = [{"id": tc.get("call_id", f"call_{i}"), "type": "function",
                                                "function": {"name": tc.get("name",""), "arguments": tc.get("arguments","{}")}}
                                               for i, tc in enumerate(tc_list)]
                        messages.append(m)
                    else:
                        role = item.get("role", "user")
                        messages.append({"role": role, "content": item.get("content", "")})

        if tools:
            tools = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""), "parameters": t.get("parameters", {})}}
                     if t.get("type") == "function" and "function" not in t else t for t in tools]

        options, opt_err = self._extract_generation_options(req, is_responses=True)
        if opt_err:
            self._send_error(opt_err[0], 422, param=opt_err[1])
            return

        tool_choice = req.get("tool_choice", "auto")
        prompt, images = messages_to_prompt(messages, tools, tool_choice)
        if not prompt.strip():
            self._send_error("empty input", 400)
            return

        try:
            text = _run_provider_generate(
                resolved, prompt, images, options=options, request_id=self._request_id())
        except Exception as e:
            self._send_upstream_error(e)
            return

        tool_calls = None
        if tools and text and tool_choice != "none":
            text, tool_calls = parse_tool_calls(text)

        rid = f"resp_{uuid.uuid4().hex[:16]}"
        mid = f"msg_{uuid.uuid4().hex[:12]}"
        output = []
        if tool_calls:
            for tc in tool_calls:
                output.append({"type": "function_call", "id": tc["id"], "call_id": tc["id"],
                               "name": tc["function"]["name"], "arguments": tc["function"]["arguments"], "status": "completed"})
        if text or not tool_calls:
            output.append({"type": "message", "id": mid, "role": "assistant", "status": "completed",
                           "content": [{"type": "output_text", "text": text or "", "annotations": []}]})

        if req.get("stream"):
            self._start_sse()
            sequence_number = 0

            def emit(event_type, **fields):
                nonlocal sequence_number
                sequence_number += 1
                event = {
                    "type": event_type,
                    "sequence_number": sequence_number,
                    **fields,
                }
                self.wfile.write(
                    f"event: {event_type}\ndata: {json.dumps(event)}\n\n".encode()
                )

            usage = {
                "input_tokens": len(prompt) // 4,
                "output_tokens": len(text or "") // 4,
                "total_tokens": (len(prompt) + len(text or "")) // 4,
            }
            base_response = {
                "id": rid,
                "object": "response",
                "created_at": int(time.time()),
                "model": model_name,
            }
            emit(
                "response.created",
                response={
                    **base_response,
                    "status": "in_progress",
                    "output": [],
                    "usage": None,
                },
            )
            emit(
                "response.in_progress",
                response={
                    **base_response,
                    "status": "in_progress",
                    "output": [],
                    "usage": None,
                },
            )
            for output_index, item in enumerate(output):
                if item["type"] == "function_call":
                    pending_item = {
                        "type": "function_call",
                        "id": item["id"],
                        "call_id": item["call_id"],
                        "name": item["name"],
                        "arguments": "",
                        "status": "in_progress",
                    }
                    emit(
                        "response.output_item.added",
                        output_index=output_index,
                        item=pending_item,
                    )
                    emit(
                        "response.function_call_arguments.delta",
                        item_id=item["id"],
                        output_index=output_index,
                        delta=item["arguments"],
                    )
                    emit(
                        "response.function_call_arguments.done",
                        item_id=item["id"],
                        output_index=output_index,
                        arguments=item["arguments"],
                    )
                    emit(
                        "response.output_item.done",
                        output_index=output_index,
                        item=item,
                    )
                elif item["type"] == "message":
                    pending_item = {
                        "type": "message",
                        "id": item["id"],
                        "role": "assistant",
                        "status": "in_progress",
                        "content": [],
                    }
                    emit(
                        "response.output_item.added",
                        output_index=output_index,
                        item=pending_item,
                    )
                    for content_index, content_part in enumerate(item["content"]):
                        event_fields = {
                            "item_id": item["id"],
                            "output_index": output_index,
                            "content_index": content_index,
                        }
                        emit(
                            "response.content_part.added",
                            **event_fields,
                            part={
                                "type": "output_text",
                                "text": "",
                                "annotations": [],
                            },
                        )
                        emit(
                            "response.output_text.delta",
                            **event_fields,
                            delta=content_part["text"],
                        )
                        emit(
                            "response.output_text.done",
                            **event_fields,
                            text=content_part["text"],
                        )
                        emit(
                            "response.content_part.done",
                            **event_fields,
                            part=content_part,
                        )
                    emit(
                        "response.output_item.done",
                        output_index=output_index,
                        item=item,
                    )
            emit(
                "response.completed",
                response={
                    **base_response,
                    "status": "completed",
                    "output": output,
                    "usage": usage,
                },
            )
            self.wfile.flush()
        else:
            self.send_json({"id": rid, "object": "response", "created_at": int(time.time()), "status": "completed",
                            "model": model_name, "output": output,
                            "usage": {"input_tokens": len(prompt)//4, "output_tokens": len(text or "")//4, "total_tokens": (len(prompt)+len(text or ""))//4}})

    # ─── /v1beta/models (Google Gemini CLI) ──────────────────────────────────

    def _handle_google_generate(self, body: bytes, stream: bool):
        req = self._parse_body(body)
        if req is None:
            self._send_error("invalid JSON", 400, google=True)
            return
        if stream and not CONFIG.get("enable_streaming", True):
            self._send_error("streaming is disabled on this gateway", 400, google=True)
            return
        route_path = self._route_path()
        m = re.match(r'/v1beta/models/([^:?]+)', route_path)
        requested_model = unquote(m.group(1)) if m else CONFIG["default_model"]
        resolved = get_registry().resolve(requested_model)
        if resolved.error:
            self._model_error(resolved.error, google=True)
            return
        model_name = resolved.name

        tool_config = req.get("toolConfig", {}) or {}
        fc_mode = tool_config.get("functionCallingConfig", {}).get("mode", "AUTO") \
            if isinstance(tool_config, dict) else "AUTO"
        has_tools = bool(req.get("tools")) and fc_mode != "NONE" \
            and CONFIG.get("enable_tool_calling", True)
        prompt, images = google_contents_to_prompt(req)
        if not prompt.strip():
            self._send_error("empty content", 400, google=True)
            return

        log(f"Google API: model={model_name} stream={stream} tools={has_tools} prompt_len={len(prompt)}")

        if stream and not has_tools:
            try:
                gen, first_delta = _start_provider_stream(
                    resolved, prompt, images, request_id=self._request_id())
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as e:
                self._send_upstream_error(e, google=True)
                return
            try:
                self._start_sse()
            except Exception:
                _close_stream(gen)
                raise
            full_text = ""

            def write_google_chunk(delta_text):
                chunk_obj = {
                    "candidates": [{"content": {"parts": [{"text": delta_text}], "role": "model"}, "index": 0}],
                    "modelVersion": model_name,
                }
                self.wfile.write(f"data: {json.dumps(chunk_obj, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()

            try:
                if first_delta:
                    full_text += first_delta
                    write_google_chunk(first_delta)
                for delta in _iter_text_deltas(gen):
                    full_text += delta
                    write_google_chunk(delta)
                final_chunk = {
                    "candidates": [{"finishReason": "STOP", "index": 0}],
                    "usageMetadata": {
                        "promptTokenCount": len(prompt) // 4,
                        "candidatesTokenCount": len(full_text) // 4,
                        "totalTokenCount": (len(prompt) + len(full_text)) // 4,
                    },
                    "modelVersion": model_name,
                }
                self.wfile.write(f"data: {json.dumps(final_chunk, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                # Headers are already sent: report the failure in-band and
                # terminate without a STOP finishReason.
                log(f"Google stream error: {type(e).__name__}")
                status, message = upstream_error_status(e)
                err_obj = {"error": {"code": status, "message": message,
                                     "status": _GOOGLE_STATUSES.get(status, "UNKNOWN")}}
                try:
                    self.wfile.write(f"data: {json.dumps(err_obj, ensure_ascii=False)}\n\n".encode())
                    self.wfile.flush()
                except Exception:
                    pass
            finally:
                _close_stream(gen)
            return

        try:
            text = _run_provider_generate(
                resolved, prompt, images, request_id=self._request_id())
        except Exception as e:
            self._send_upstream_error(e, google=True)
            return

        if not text:
            # Never fabricate a successful answer for a failed inference.
            log("Warning: empty response from Gemini")
            self._send_error("upstream returned an empty response", 502, google=True)
            return

        response_parts = []
        if has_tools and text:
            clean_text, function_calls = parse_google_function_calls(text)
            if function_calls:
                if clean_text:
                    response_parts.append({"text": clean_text})
                for fc in function_calls:
                    response_parts.append({"functionCall": {"name": fc["name"], "args": fc["args"]}})
            else:
                response_parts.append({"text": text})
        else:
            response_parts.append({"text": text})

        candidate = {
            "content": {"parts": response_parts, "role": "model"},
            "finishReason": "STOP",
            "index": 0,
        }
        usage = {
            "promptTokenCount": len(prompt) // 4,
            "candidatesTokenCount": len(text or "") // 4,
            "totalTokenCount": (len(prompt) + len(text or "")) // 4,
        }
        response_obj = {
            "candidates": [candidate],
            "usageMetadata": usage,
            "modelVersion": model_name,
        }

        if stream:
            self._start_sse()
            self.wfile.write(f"data: {json.dumps(response_obj, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()
        else:
            self.send_json(response_obj)


class ThreadedServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(self, server_address, handler_class, bind_and_activate=True):
        try:
            concurrent = int(CONFIG.get("max_concurrent_requests") or 3)
        except (TypeError, ValueError):
            concurrent = 3
        self.inflight_semaphore = threading.BoundedSemaphore(max(1, concurrent))
        try:
            rate = int(CONFIG.get("rate_limit_per_minute") or 0)
        except (TypeError, ValueError):
            rate = 0
        self.rate_limiter = RateLimiter(rate)
        super().__init__(server_address, handler_class,
                         bind_and_activate=bind_and_activate)
