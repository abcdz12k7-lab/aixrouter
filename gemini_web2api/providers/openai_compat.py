"""OpenAI-compatible chat-completions provider.

Serves both a generic OpenAI-compatible endpoint (``openai_compatible``)
and local Ollama (``ollama``; adds ``/v1`` when absent and sends images in
the Ollama ``images`` field). Disabled unless a base URL is configured.
"""
import hashlib
import json
import threading
import time
from contextlib import closing
from urllib.parse import quote, urlparse

from ..config import CONFIG
from .base import (
    Provider,
    ProviderError,
    ProviderResult,
    data_url,
    error_event_details,
    image_b64,
    is_retryable,
    is_timeout,
    load_images,
    parse_positive_seconds,
    retry_after_from_headers,
    retry_delay,
)


def _clean_models(models):
    result = []
    for item in models or []:
        name = str(item).strip()
        if name and name not in result:
            result.append(name)
    return result


def _sanitize(text, limit=300):
    if not text:
        return ""
    return " ".join(str(text).split())[:limit]


class OpenAICompatibleProvider(Provider):
    def __init__(self, name="openai_compatible", base_url=None, api_key=None,
                 configured_models=None, transport=None, client=None, clock=None):
        self.name = name
        is_ollama = name == "ollama"
        if base_url is None:
            base_url = CONFIG.get("ollama_base_url") if is_ollama \
                else CONFIG.get("openai_compatible_base_url")
        if api_key is None:
            api_key = CONFIG.get("ollama_api_key") if is_ollama \
                else CONFIG.get("openai_compatible_api_key")
        if configured_models is None:
            configured_models = CONFIG.get("ollama_models") if is_ollama \
                else CONFIG.get("openai_compatible_models")
        base = str(base_url or "").strip().rstrip("/")
        if is_ollama and base:
            path = urlparse(base).path.rstrip("/")
            if not path.endswith("/v1"):
                base = base + "/v1"
        self.base_url = base
        is_local_ollama = is_ollama and (urlparse(base).hostname in ("localhost", "127.0.0.1", "::1", "ollama"))
        self.api_key = "" if is_local_ollama else (str(api_key).strip() if api_key else "")
        self.configured_models = _clean_models(configured_models)
        self._transport = transport
        self._client = client
        self._client_lock = threading.Lock()
        self._clock = clock or time.monotonic
        self._models_lock = threading.Lock()
        self._models_cache = {"key": None, "ts": 0.0, "ttl": 300.0, "models": {}}

    def is_configured(self) -> bool:
        return bool(self.base_url)

    def _cache_key(self):
        digest = hashlib.sha256(self.api_key.encode()).hexdigest()[:16] if self.api_key else ""
        return (self.name, self.base_url, digest)

    def _get_client(self):
        if self._client is not None:
            return self._client
        with self._client_lock:
            if self._client is not None:
                return self._client
            import httpx
            timeout_sec = float(CONFIG.get("request_timeout_sec", 180) or 180)
            connect = float(CONFIG.get("connect_timeout_sec", 10) or 10)
            kwargs = {"timeout": httpx.Timeout(timeout_sec, connect=connect)}
            if self._transport is not None:
                kwargs["transport"] = self._transport
            else:
                proxy = CONFIG.get("proxy")
                if proxy:
                    kwargs["proxy"] = proxy
            self._client = httpx.Client(**kwargs)
            return self._client

    def _ollama_root(self) -> str:
        if self.base_url.endswith("/v1"):
            return self.base_url[:-3]
        return self.base_url

    def ollama_ps(self) -> list:
        """Return currently loaded Ollama models from /api/ps (empty list if unavailable)."""
        if self.name != "ollama" or not self.is_configured():
            return []
        try:
            resp = self._get_client().get(f"{self._ollama_root()}/api/ps", headers=self._headers())
            if resp.status_code >= 400:
                return []
            return list((resp.json() or {}).get("models") or [])
        except Exception:
            return []

    def ollama_manage_model(self, model: str, keep_alive="5m") -> bool:
        """Warm up (keep_alive='5m') or unload (keep_alive=0) an Ollama model."""
        if self.name != "ollama" or not self.is_configured() or not model:
            return False
        try:
            resp = self._get_client().post(
                f"{self._ollama_root()}/api/generate",
                headers=self._headers(),
                json={"model": model, "prompt": "", "keep_alive": keep_alive},
            )
            return resp.status_code < 400
        except Exception:
            return False

    def _headers(self):
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def models(self) -> dict:
        if not self.is_configured():
            return {}
        if self.configured_models:
            return {
                mid: {
                    "id": mid,
                    "owned_by": self.name,
                    "description": f"{self.name} model",
                    "provider": self.name,
                    "capabilities": {"streaming": True},
                }
                for mid in self.configured_models
            }
        return self._discover_models()

    def supports_model(self, model: str) -> bool:
        if not self.is_configured() or not isinstance(model, str):
            return False
        if self.configured_models:
            return model in self.configured_models
        return model in self._discover_models()

    def _discover_models(self) -> dict:
        key = self._cache_key()
        now = self._clock()
        with self._models_lock:
            cached = self._models_cache
            if cached["key"] == key and (now - cached["ts"]) < cached["ttl"]:
                return dict(cached["models"])
        found = {}
        ttl = 300.0
        try:
            resp = self._get_client().get(f"{self.base_url}/models", headers=self._headers())
            if resp.status_code >= 400:
                raise self._error_from_status(resp.status_code, resp.text,
                                              getattr(resp, "headers", None))
            data = resp.json()
            for item in data.get("data", []) or []:
                if not isinstance(item, dict):
                    continue
                mid = str(item.get("id") or "").strip()
                if not mid:
                    continue
                found[mid] = {
                    "id": mid,
                    "owned_by": item.get("owned_by") or self.name,
                    "description": f"{self.name} model",
                    "provider": self.name,
                    "capabilities": {"streaming": True},
                }
        except Exception:
            found = {}
            ttl = 30.0
        with self._models_lock:
            self._models_cache = {"key": key, "ts": now, "ttl": ttl, "models": found}
            return dict(found)

    def _payload(self, model, prompt, images, stream, options=None):
        opts = options if isinstance(options, dict) else {}
        raw_messages = opts.get("messages")
        if isinstance(raw_messages, list) and raw_messages and not images:
            messages = raw_messages
        else:
            parts = load_images(images)
            if not parts:
                messages = [{"role": "user", "content": prompt}]
            elif self.name == "ollama":
                messages = [{
                    "role": "user",
                    "content": prompt,
                    "images": [image_b64(p) for p in parts],
                }]
            else:
                content = []
                if prompt:
                    content.append({"type": "text", "text": prompt})
                for p in parts:
                    content.append({"type": "image_url", "image_url": {"url": data_url(p)}})
                messages = [{"role": "user", "content": content}]
        payload = {"model": model, "messages": messages, "stream": bool(stream)}
        if self.name == "ollama" and CONFIG.get("ollama_num_ctx"):
            payload.setdefault("options", {})["num_ctx"] = int(CONFIG["ollama_num_ctx"])
        for key in ("temperature", "max_tokens", "stop", "response_format",
                    "tools", "tool_choice", "parallel_tool_calls"):
            if opts.get(key) is not None:
                payload[key] = opts[key]
        return payload

    def _error_from_status(self, status, body_text="", headers=None, retry_after=None):
        message = ""
        try:
            data = json.loads(body_text) if body_text else {}
            if isinstance(data, dict):
                err = data.get("error")
                if isinstance(err, dict):
                    message = err.get("message") or ""
                elif isinstance(err, str):
                    message = err
                elif data.get("message"):
                    message = str(data.get("message"))
        except (ValueError, TypeError):
            message = _sanitize(body_text)
        retry_after = parse_positive_seconds(retry_after)
        if retry_after is None:
            retry_after = retry_after_from_headers(headers)
        retryable = status in (408, 429) or status >= 500
        text = f"{self.name} error {status}: {_sanitize(message) or 'request failed'}"
        return ProviderError(text, status=status, retryable=retryable, retry_after=retry_after)

    def _error_from_event(self, err, headers=None):
        status, retryable, retry_after = error_event_details(err, headers)
        message = err.get("message") if isinstance(err, dict) else err
        text = f"{self.name} error {status}: {_sanitize(message) or 'request failed'}"
        return ProviderError(text, status=status, retryable=retryable,
                             retry_after=retry_after)

    def _wrap_exception(self, exc):
        if isinstance(exc, ProviderError):
            return exc
        name = type(exc).__name__.lower()
        if is_timeout(exc) or "timeout" in name:
            return ProviderError(f"{self.name} request timed out", status=504, retryable=True)
        return ProviderError(f"{self.name} request failed: {_sanitize(exc)}",
                             status=502, retryable=True)

    def _attempts(self):
        try:
            return max(1, int(CONFIG.get("retry_attempts", 3) or 1))
        except (TypeError, ValueError):
            return 1

    @staticmethod
    def _content_text(content):
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            out = []
            for part in content:
                if isinstance(part, str):
                    out.append(part)
                elif isinstance(part, dict):
                    text = part.get("text")
                    if isinstance(text, str):
                        out.append(text)
            return "".join(out)
        return ""

    @classmethod
    def _extract_message(cls, data):
        if not isinstance(data, dict):
            return "", []
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return "", []
        choice = choices[0]
        if not isinstance(choice, dict):
            return "", []
        message = choice.get("message")
        if not isinstance(message, dict):
            return "", []
        text = cls._content_text(message.get("content"))
        tool_calls = message.get("tool_calls") or []
        if not isinstance(tool_calls, list):
            tool_calls = []
        return text, tool_calls

    @classmethod
    def _extract_message_text(cls, data):
        text, _ = cls._extract_message(data)
        return text

    @staticmethod
    def _extract_delta(data):
        if not isinstance(data, dict):
            return "", None
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return "", None
        choice = choices[0]
        if not isinstance(choice, dict):
            return "", None
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            return "", None
        tool_calls = delta.get("tool_calls")
        content = delta.get("content")
        text = ""
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            out = []
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    out.append(part["text"])
            text = "".join(out)
        return text, tool_calls

    @classmethod
    def _extract_delta_text(cls, data):
        text, _ = cls._extract_delta(data)
        return text

    def generate(self, model: str, prompt: str, images=None, options=None) -> str:
        if not self.is_configured():
            raise ProviderError(f"{self.name} is not configured", status=503, retryable=False)
        payload = self._payload(model, prompt, images, stream=False, options=options)
        url = f"{self.base_url}/chat/completions"
        attempts = self._attempts()
        last_error = None
        for attempt in range(attempts):
            try:
                resp = self._get_client().post(url, headers=self._headers(), json=payload)
                if resp.status_code >= 400:
                    raise self._error_from_status(resp.status_code, resp.text,
                                                  getattr(resp, "headers", None))
                try:
                    data = resp.json()
                except ValueError:
                    raise ProviderError(f"{self.name} returned invalid JSON",
                                        status=502, retryable=True)
                if isinstance(data, dict) and data.get("error"):
                    raise self._error_from_event(
                        data["error"], getattr(resp, "headers", None))
                text, tool_calls = self._extract_message(data)
                if not text and not tool_calls:
                    raise ProviderError(f"{self.name} returned an empty response",
                                        status=502, retryable=False)
                if tool_calls:
                    return ProviderResult(
                        text=text,
                        tool_calls=tool_calls,
                        finish_reason="tool_calls",
                        model=model,
                    )
                return text
            except Exception as exc:
                err = self._wrap_exception(exc)
                last_error = err
                if attempt >= attempts - 1 or not is_retryable(err):
                    raise err
                time.sleep(retry_delay(attempt, err))
        raise last_error

    def generate_stream(self, model: str, prompt: str, images=None, options=None):
        if not self.is_configured():
            raise ProviderError(f"{self.name} is not configured", status=503, retryable=False)
        payload = self._payload(model, prompt, images, stream=True, options=options)
        url = f"{self.base_url}/chat/completions"
        attempts = self._attempts()
        last_error = None
        for attempt in range(attempts):
            emitted = False
            try:
                with closing(self._stream_once(url, payload)) as stream:
                    for delta in stream:
                        emitted = True
                        yield delta
                return
            except Exception as exc:
                err = self._wrap_exception(exc)
                last_error = err
                if emitted or attempt >= attempts - 1 or not is_retryable(err):
                    raise err
                time.sleep(retry_delay(attempt, err))
        if last_error is not None:
            raise last_error

    def _stream_once(self, url, payload):
        client = self._get_client()
        produced = False
        with client.stream("POST", url, headers=self._headers(), json=payload) as resp:
            if resp.status_code >= 400:
                body = resp.read().decode("utf-8", errors="replace")
                raise self._error_from_status(resp.status_code, body,
                                              getattr(resp, "headers", None))
            content_type = (resp.headers.get("content-type") or "").lower()
            if "text/event-stream" not in content_type:
                body = resp.read().decode("utf-8", errors="replace")
                try:
                    data = json.loads(body)
                except ValueError:
                    raise ProviderError(f"{self.name} returned an invalid response",
                                        status=502, retryable=True)
                if isinstance(data, dict) and data.get("error"):
                    raise self._error_from_event(
                        data["error"], getattr(resp, "headers", None))
                text = self._extract_message_text(data)
                if text:
                    produced = True
                    yield text
                if not produced:
                    raise ProviderError(f"{self.name} returned an empty response",
                                        status=502, retryable=False)
                return
            for raw_line in resp.iter_lines():
                line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else str(raw_line)
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                data_text = line[5:].strip()
                if not data_text or data_text == "[DONE]":
                    continue
                try:
                    obj = json.loads(data_text)
                except ValueError:
                    raise ProviderError(f"{self.name} sent a malformed stream event",
                                        status=502, retryable=False)
                if isinstance(obj, dict) and obj.get("error"):
                    raise self._error_from_event(
                        obj["error"], getattr(resp, "headers", None))
                text, tool_calls = self._extract_delta(obj)
                if text:
                    produced = True
                    yield text
                if tool_calls:
                    produced = True
                    yield {"tool_calls": tool_calls}
        if not produced:
            raise ProviderError(f"{self.name} returned an empty response",
                                status=502, retryable=False)
