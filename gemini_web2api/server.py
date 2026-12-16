"""HTTP server: OpenAI-compatible API endpoints."""
import json
import threading
import time
import uuid
import re
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn
from urllib.parse import urlparse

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
)
from .config import CONFIG
from .gemini import HAS_HTTPX, generate, generate_stream, log
from .models import MODELS, resolve_model
from .multimodal import detect_image_mime, fetch_image_bytes, upload_image
from .tools import google_contents_to_prompt, messages_to_prompt, parse_google_function_calls, parse_tool_calls

_ERROR_TYPES = {
    400: ("invalid_request_error", "invalid_request"),
    401: ("authentication_error", "invalid_api_key"),
    403: ("permission_error", "insufficient_permissions"),
    404: ("invalid_request_error", "not_found"),
    413: ("invalid_request_error", "request_too_large"),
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
    413: "INVALID_ARGUMENT",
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

    def _send_error(self, message, status, google=False, extra_headers=None):
        message = redact(message)
        if google:
            body = {"error": {"code": status, "message": message,
                              "status": _GOOGLE_STATUSES.get(status, "UNKNOWN")}}
        else:
            err_type, code = _ERROR_TYPES.get(status, ("server_error", "internal_error"))
            body = {"error": {"message": message, "type": err_type, "code": code}}
        self.send_json(body, status, extra_headers=extra_headers)

    def _send_upstream_error(self, exc, google=False):
        status, message = upstream_error_status(exc)
        self._send_error(message, status, google=google)

    def _model_error(self, err, google=False):
        """Map a resolve_model error to 404 (unknown) or 400 (invalid)."""
        status = 404 if str(err).startswith("Unknown model") else 400
        self._send_error(err, status, google=google)

    def _start_sse(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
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
        origin = self._cors_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers",
                             "Authorization, Content-Type, x-api-key, x-goog-api-key")
            self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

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
                self.send_json({
                    "status": "ready",
                    "version": __version__,
                    "checks": {
                        "streaming": "httpx" if HAS_HTTPX else "buffered",
                        "tool_calling": bool(CONFIG.get("enable_tool_calling", True)),
                    },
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
                    self.send_json({"object": "list", "data": [
                        {"id": n, "object": "model", "created": 1700000000,
                         "owned_by": "google", "description": c["desc"]}
                        for n, c in MODELS.items()
                    ]})
                elif path.startswith("/v1beta/models"):
                    self.send_json({"models": [
                        {"name": f"models/{n}", "displayName": n, "description": c["desc"],
                         "supportedGenerationMethods": ["generateContent", "streamGenerateContent"]}
                        for n, c in MODELS.items()
                    ]})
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
                    or ":generateContent" in path:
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

    # ─── /v1/chat/completions ─────────────────────────────────────────────────

    def _handle_chat(self, body: bytes):
        req = self._parse_body(body)
        if req is None:
            self._send_error("invalid JSON", 400)
            return
        model_name, model_id, think_mode, err, extra_fields = resolve_model(
            req.get("model", CONFIG["default_model"]))
        if err:
            self._model_error(err)
            return
        if "messages" in req and not isinstance(req.get("messages"), list):
            self._send_error("messages must be a list", 400)
            return

        tools = req.get("tools") if CONFIG.get("enable_tool_calling", True) else None
        tool_choice = req.get("tool_choice", "auto")
        prompt, images = messages_to_prompt(req.get("messages", []), tools, tool_choice)
        if not prompt.strip():
            self._send_error("empty prompt", 400)
            return

        stream = bool(req.get("stream", False))
        if stream and not CONFIG.get("enable_streaming", True):
            self._send_error("streaming is disabled on this gateway", 400)
            return
        cid = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        try:
            file_refs = _upload_images(images)
        except RuntimeError as e:
            self._send_upstream_error(e)
            return

        if stream and (not tools or tool_choice == "none"):
            # Prime the upstream stream before sending SSE headers so an
            # upstream failure before any content is a normal JSON error
            # (502/504) instead of a silent empty 200 stream.
            try:
                gen = generate_stream(prompt, model_id, think_mode, file_refs, extra_fields)
                first_delta = next(gen, None)
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as e:
                self._send_upstream_error(e)
                return
            self._start_sse()

            def write_chunk(delta_obj, finish=None):
                chunk = {"id": cid, "object": "chat.completion.chunk",
                         "created": int(time.time()), "model": model_name,
                         "choices": [{"index": 0, "delta": delta_obj,
                                      "finish_reason": finish}]}
                self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()

            try:
                write_chunk({"role": "assistant"})
                if first_delta is not None:
                    write_chunk({"content": first_delta})
                for delta in gen:
                    write_chunk({"content": delta})
                write_chunk({}, "stop")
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
            return

        try:
            text = generate(prompt, model_id, think_mode, file_refs, extra_fields)
        except Exception as e:
            self._send_upstream_error(e)
            return

        tool_calls = None
        if tools and text and tool_choice != "none":
            text, tool_calls = parse_tool_calls(text)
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
        model_name, model_id, think_mode, err, extra_fields = resolve_model(
            req.get("model", CONFIG["default_model"]))
        if err:
            self._model_error(err)
            return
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

        tool_choice = req.get("tool_choice", "auto")
        prompt, images = messages_to_prompt(messages, tools, tool_choice)
        if not prompt.strip():
            self._send_error("empty input", 400)
            return

        try:
            file_refs = _upload_images(images)
            text = generate(prompt, model_id, think_mode, file_refs, extra_fields)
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
        model_name = m.group(1) if m else CONFIG["default_model"]
        model_name, model_id, think_mode, err, extra_fields = resolve_model(model_name)
        if err:
            self._model_error(err, google=True)
            return

        tool_config = req.get("toolConfig", {}) or {}
        fc_mode = tool_config.get("functionCallingConfig", {}).get("mode", "AUTO") \
            if isinstance(tool_config, dict) else "AUTO"
        has_tools = bool(req.get("tools")) and fc_mode != "NONE" \
            and CONFIG.get("enable_tool_calling", True)
        prompt, images = google_contents_to_prompt(req)
        if not prompt.strip():
            self._send_error("empty content", 400, google=True)
            return

        try:
            file_refs = _upload_images(images)
        except RuntimeError as e:
            self._send_upstream_error(e, google=True)
            return
        log(f"Google API: model={model_name} stream={stream} tools={has_tools} prompt_len={len(prompt)}")

        if stream and not has_tools:
            try:
                gen = generate_stream(prompt, model_id, think_mode, file_refs, extra_fields)
                first_delta = next(gen, None)
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as e:
                self._send_upstream_error(e, google=True)
                return
            self._start_sse()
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
                for delta in gen:
                    if not delta:
                        continue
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
            return

        try:
            text = generate(prompt, model_id, think_mode, file_refs, extra_fields)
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
