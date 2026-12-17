"""Official Google Gemini API provider (generativelanguage.googleapis.com).

Only enabled when GEMINI_API_KEY is configured. API keys travel solely in
the ``x-goog-api-key`` header -- never in URLs or logs. Client and model
discovery are lazy: nothing touches the network at startup.
"""
import hashlib
import json
import threading
import time
from contextlib import closing
from urllib.parse import quote

from ..config import CONFIG
from .base import (
    Provider,
    ProviderError,
    ProviderResult,
    error_event_details,
    image_b64,
    is_retryable,
    is_timeout,
    load_images,
    parse_positive_seconds,
    retry_after_from_headers,
    retry_delay,
)


def _sanitize_error_text(text, limit=300):
    if not text:
        return ""
    return " ".join(str(text).split())[:limit]


class GeminiApiProvider(Provider):
    name = "gemini_api"

    def __init__(self, api_key=None, base_url=None, configured_models=None,
                 transport=None, client=None, clock=None):
        self.api_key = (api_key if api_key is not None else CONFIG.get("gemini_api_key")) or ""
        base = base_url if base_url is not None else CONFIG.get("gemini_api_base_url") or ""
        self.base_url = str(base).strip().rstrip("/")
        models = configured_models if configured_models is not None \
            else CONFIG.get("gemini_api_models") or []
        self.configured_models = _clean_models(models)
        self._transport = transport
        self._client = client
        self._client_lock = threading.Lock()
        self._clock = clock or time.monotonic
        self._models_lock = threading.Lock()
        self._models_cache = {"key": None, "ts": 0.0, "ttl": 300.0, "models": {}}

    def is_configured(self) -> bool:
        return bool(str(self.api_key).strip()) and bool(self.base_url)

    def _cache_key(self):
        digest = hashlib.sha256(str(self.api_key).encode()).hexdigest()[:16]
        return (self.base_url, digest)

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

    def _headers(self):
        return {
            "x-goog-api-key": str(self.api_key),
            "Content-Type": "application/json",
        }

    # ── models ───────────────────────────────────────────────────────────

    def models(self) -> dict:
        if not self.is_configured():
            return {}
        if self.configured_models:
            return {
                mid: {
                    "id": mid,
                    "owned_by": "google",
                    "description": "Google Gemini API model",
                    "provider": self.name,
                    "capabilities": {"streaming": True, "tool_calling": True, "vision": True},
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
        models = {}
        ttl = 300.0
        try:
            client = self._get_client()
            url = f"{self.base_url}/v1beta/models"
            page_token = None
            for _page in range(5):
                params = {"pageSize": 1000}
                if page_token:
                    params["pageToken"] = page_token
                resp = client.get(url, headers=self._headers(), params=params)
                if resp.status_code >= 400:
                    raise self._error_from_status(resp.status_code, resp.text,
                                                  getattr(resp, "headers", None))
                data = resp.json()
                for item in data.get("models", []) or []:
                    if not isinstance(item, dict):
                        continue
                    methods = item.get("supportedGenerationMethods") or []
                    if "generateContent" not in methods:
                        continue
                    name = str(item.get("name") or "")
                    if name.startswith("models/"):
                        name = name[len("models/"):]
                    if not name:
                        continue
                    models[name] = {
                        "id": name,
                        "owned_by": "google",
                        "description": item.get("description") or item.get("displayName") or "Google Gemini API model",
                        "provider": self.name,
                        "context_window": item.get("inputTokenLimit"),
                        "max_output_tokens": item.get("outputTokenLimit"),
                        "capabilities": {
                            "streaming": "streamGenerateContent" in methods,
                            "tool_calling": True,
                            "vision": True,
                        },
                    }
                page_token = data.get("nextPageToken")
                if not page_token:
                    break
        except Exception:
            models = {}
            ttl = 30.0
        with self._models_lock:
            self._models_cache = {"key": key, "ts": now, "ttl": ttl, "models": models}
            return dict(models)

    # ── request helpers ──────────────────────────────────────────────────

    @staticmethod
    def _clean_schema(schema):
        if not isinstance(schema, dict):
            return schema
        cleaned = {}
        for k, v in schema.items():
            if k in ("$schema", "additionalProperties", "default", "title"):
                continue
            if isinstance(v, dict):
                cleaned[k] = GeminiApiProvider._clean_schema(v)
            elif isinstance(v, list):
                cleaned[k] = [
                    GeminiApiProvider._clean_schema(item) if isinstance(item, dict) else item
                    for item in v
                ]
            else:
                cleaned[k] = v
        return cleaned

    def _build_native_contents(self, messages, images):
        system_parts = []
        contents = []
        tool_id_to_name = {}
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "system":
                if isinstance(content, str) and content:
                    system_parts.append({"text": content})
                elif isinstance(content, list):
                    for c in content:
                        if isinstance(c, dict) and c.get("type") in ("text", "input_text") and c.get("text"):
                            system_parts.append({"text": c["text"]})
                continue
            if role == "assistant":
                parts = []
                if isinstance(content, str) and content:
                    parts.append({"text": content})
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function", {})
                    name = fn.get("name", "")
                    if tc.get("id") and name:
                        tool_id_to_name[tc["id"]] = name
                    raw_args = fn.get("arguments", "{}")
                    try:
                        args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                    except (ValueError, TypeError):
                        args = {}
                    parts.append({"functionCall": {"name": name, "args": args}})
                if parts:
                    contents.append({"role": "model", "parts": parts})
                continue
            if role == "tool":
                name = msg.get("name") or tool_id_to_name.get(msg.get("tool_call_id"), "") or "tool"
                out_text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
                parts = [{"functionResponse": {"name": name, "response": {"result": out_text}}}]
                if contents and contents[-1]["role"] == "user" and any("functionResponse" in p for p in contents[-1]["parts"]):
                    contents[-1]["parts"].extend(parts)
                else:
                    contents.append({"role": "user", "parts": parts})
                continue
            # user
            parts = []
            if isinstance(content, str) and content:
                parts.append({"text": content})
            elif isinstance(content, list):
                for c in content:
                    if isinstance(c, dict) and c.get("type") in ("text", "input_text") and c.get("text"):
                        parts.append({"text": c["text"]})
            if parts:
                contents.append({"role": "user", "parts": parts})
        if images and contents:
            for img in load_images(images):
                contents[-1]["parts"].append({"inline_data": {"mime_type": img.mime, "data": image_b64(img)}})
        return system_parts, contents

    def _payload(self, prompt, images, options=None):
        opts = options if isinstance(options, dict) else {}
        messages = opts.get("messages")
        tools = opts.get("tools")
        tool_choice = opts.get("tool_choice")
        if isinstance(messages, list) and messages:
            system_parts, contents = self._build_native_contents(messages, images)
            payload = {"contents": contents}
            if system_parts:
                payload["systemInstruction"] = {"parts": system_parts}
        else:
            parts = []
            if prompt:
                parts.append({"text": prompt})
            for img in load_images(images):
                parts.append({"inline_data": {"mime_type": img.mime, "data": image_b64(img)}})
            payload = {"contents": [{"role": "user", "parts": parts}]}

        if isinstance(tools, list) and tools and tool_choice != "none":
            decls = []
            for t in tools:
                if not isinstance(t, dict):
                    continue
                fn = t.get("function", t) if t.get("type") == "function" else t
                name = fn.get("name")
                if not name:
                    continue
                decl = {"name": name, "description": fn.get("description") or ""}
                params = fn.get("parameters")
                if isinstance(params, dict) and params:
                    decl["parameters"] = self._clean_schema(params)
                decls.append(decl)
            if decls:
                payload["tools"] = [{"functionDeclarations": decls}]
                fc_cfg = {"mode": "AUTO"}
                if tool_choice == "required":
                    fc_cfg = {"mode": "ANY"}
                elif isinstance(tool_choice, dict):
                    fn_name = tool_choice.get("function", {}).get("name")
                    if fn_name:
                        fc_cfg = {"mode": "ANY", "allowedFunctionNames": [fn_name]}
                payload["toolConfig"] = {"functionCallingConfig": fc_cfg}
        elif tool_choice == "none" and tools:
            payload["toolConfig"] = {"functionCallingConfig": {"mode": "NONE"}}

        gen_cfg = {}
        if opts.get("temperature") is not None:
            gen_cfg["temperature"] = opts["temperature"]
        if opts.get("max_tokens") is not None:
            gen_cfg["maxOutputTokens"] = opts["max_tokens"]
        if opts.get("stop"):
            stop = opts["stop"]
            gen_cfg["stopSequences"] = [stop] if isinstance(stop, str) else list(stop)
        rf = opts.get("response_format")
        if isinstance(rf, dict):
            rf_type = rf.get("type")
            if rf_type in ("json_object", "json_schema"):
                gen_cfg["responseMimeType"] = "application/json"
                if rf_type == "json_schema" and isinstance(rf.get("json_schema"), dict):
                    schema = rf["json_schema"].get("schema")
                    if isinstance(schema, dict):
                        gen_cfg["responseSchema"] = self._clean_schema(schema)
        if gen_cfg:
            payload["generationConfig"] = gen_cfg
        return payload

    def _endpoint(self, model, method):
        model = str(model).strip()
        if model.startswith("models/"):
            model = model[len("models/"):]
        return f"{self.base_url}/v1beta/models/{quote(model, safe='')}:{method}"

    def _error_from_status(self, status, body_text="", headers=None, retry_after=None):
        message = ""
        try:
            data = json.loads(body_text) if body_text else {}
            if isinstance(data, dict):
                err = data.get("error")
                if isinstance(err, dict):
                    message = err.get("message") or err.get("status") or ""
                elif isinstance(err, str):
                    message = err
        except (ValueError, TypeError):
            message = _sanitize_error_text(body_text)
        retry_after = parse_positive_seconds(retry_after)
        if retry_after is None:
            retry_after = retry_after_from_headers(headers)
        retryable = status in (408, 429) or status >= 500
        text = f"Gemini API error {status}: {_sanitize_error_text(message) or 'request failed'}"
        return ProviderError(text, status=status, retryable=retryable, retry_after=retry_after)

    def _error_from_event(self, err, headers=None):
        status, retryable, retry_after = error_event_details(err, headers)
        message = err.get("message") if isinstance(err, dict) else err
        text = f"Gemini API error {status}: {_sanitize_error_text(message) or 'stream error'}"
        return ProviderError(text, status=status, retryable=retryable,
                             retry_after=retry_after)

    def _wrap_exception(self, exc):
        if isinstance(exc, ProviderError):
            return exc
        name = type(exc).__name__.lower()
        if is_timeout(exc) or "timeout" in name:
            return ProviderError("Gemini API request timed out", status=504, retryable=True)
        return ProviderError(f"Gemini API request failed: {_sanitize_error_text(exc)}",
                             status=502, retryable=True)

    @staticmethod
    def _extract_parts(data):
        """Return (text, tool_calls) from a Gemini generateContent response."""
        if not isinstance(data, dict):
            return "", []
        texts = []
        tool_calls = []
        candidates = data.get("candidates")
        if isinstance(candidates, list):
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                content = candidate.get("content")
                if not isinstance(content, dict):
                    continue
                for idx, part in enumerate(content.get("parts") or []):
                    if not isinstance(part, dict):
                        continue
                    if isinstance(part.get("text"), str):
                        texts.append(part["text"])
                    elif isinstance(part.get("functionCall"), dict):
                        fc = part["functionCall"]
                        name = str(fc.get("name") or "")
                        if name:
                            args = fc.get("args") or {}
                            tool_calls.append({
                                "id": f"call_{hashlib.sha256(f'{idx}:{name}:{json.dumps(args, sort_keys=True)}'.encode()).hexdigest()[:12]}",
                                "type": "function",
                                "function": {
                                    "name": name,
                                    "arguments": json.dumps(args, ensure_ascii=False),
                                },
                            })
        return "".join(texts), tool_calls

    @classmethod
    def _extract_text(cls, data):
        text, _ = cls._extract_parts(data)
        return text

    def _block_reason(self, data):
        if not isinstance(data, dict):
            return None
        feedback = data.get("promptFeedback")
        if isinstance(feedback, dict):
            return feedback.get("blockReason")
        return None

    def _attempts(self):
        try:
            return max(1, int(CONFIG.get("retry_attempts", 3) or 1))
        except (TypeError, ValueError):
            return 1

    # ── generation ───────────────────────────────────────────────────────

    def generate(self, model: str, prompt: str, images=None, options=None) -> str:
        if not self.is_configured():
            raise ProviderError("Gemini API is not configured", status=503, retryable=False)
        payload = self._payload(prompt, images, options)
        url = self._endpoint(model, "generateContent")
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
                    raise ProviderError("Gemini API returned invalid JSON",
                                        status=502, retryable=True)
                if isinstance(data, dict) and data.get("error"):
                    raise self._error_from_event(
                        data["error"], getattr(resp, "headers", None))
                text, tool_calls = self._extract_parts(data)
                if not text and not tool_calls:
                    reason = self._block_reason(data)
                    if reason:
                        raise ProviderError(f"Gemini API blocked the request: {reason}",
                                            status=502, retryable=False)
                    raise ProviderError("Gemini API returned an empty response",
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
            raise ProviderError("Gemini API is not configured", status=503, retryable=False)
        payload = self._payload(prompt, images, options)
        url = self._endpoint(model, "streamGenerateContent")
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
        params = {"alt": "sse"}
        produced = False
        with client.stream("POST", url, headers=self._headers(), json=payload,
                           params=params) as resp:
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
                    raise ProviderError("Gemini API returned an invalid response",
                                        status=502, retryable=True)
                items = data if isinstance(data, list) else [data]
                for item in items:
                    if isinstance(item, dict) and item.get("error"):
                        raise self._error_from_event(
                            item["error"], getattr(resp, "headers", None))
                    text, tool_calls = self._extract_parts(item)
                    if text:
                        produced = True
                        yield text
                    if tool_calls:
                        produced = True
                        yield {"tool_calls": tool_calls}
                if not produced:
                    raise ProviderError("Gemini API returned an empty response",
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
                    raise ProviderError("Gemini API returned malformed stream data",
                                        status=502, retryable=False)
                if isinstance(obj, dict) and obj.get("error"):
                    raise self._error_from_event(
                        obj["error"], getattr(resp, "headers", None))
                text, tool_calls = self._extract_parts(obj)
                if text:
                    produced = True
                    yield text
                if tool_calls:
                    produced = True
                    yield {"tool_calls": tool_calls}
        if not produced:
            raise ProviderError("Gemini API returned an empty response",
                                status=502, retryable=False)


def _clean_models(models):
    result = []
    for item in models or []:
        name = str(item).strip()
        if name and name not in result:
            result.append(name)
    return result
