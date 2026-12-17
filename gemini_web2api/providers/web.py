"""Gemini Web provider: wraps existing StreamGenerate client + uploads.

Server module globals (generate, generate_stream, upload_image, etc.) are
resolved lazily at call time so tests that patch ``gemini_web2api.server.*``
continue to intercept every upstream call.
"""
from .base import Provider, ProviderError
from ..models import MODELS, resolve_model


def _apply_prompt_options(prompt: str, options) -> str:
    if not isinstance(options, dict):
        return prompt
    rf = options.get("response_format")
    if isinstance(rf, dict) and rf.get("type") in ("json_object", "json_schema"):
        return f"{prompt}\n\n[Output format requirement]: Reply with valid JSON only."
    return prompt


def _apply_stop_sequences(text: str, options) -> str:
    if not isinstance(options, dict) or not text:
        return text
    stop = options.get("stop")
    if not stop:
        return text
    stops = [stop] if isinstance(stop, str) else [s for s in stop if isinstance(s, str) and s]
    earliest = None
    for seq in stops:
        idx = text.find(seq)
        if idx != -1 and (earliest is None or idx < earliest):
            earliest = idx
    return text[:earliest] if earliest is not None else text


class GeminiWebProvider(Provider):
    name = "gemini_web"

    def is_configured(self) -> bool:
        return True

    def models(self) -> dict:
        return {
            model_id: {
                "id": model_id,
                "owned_by": "google",
                "description": cfg.get("desc", ""),
                "provider": self.name,
                "capabilities": {"streaming": True},
            }
            for model_id, cfg in MODELS.items()
        }

    def supports_model(self, model: str) -> bool:
        if not isinstance(model, str):
            return False
        _name, _mode, _think, err, _extra = resolve_model(model)
        return err is None

    def generate(self, model: str, prompt: str, images=None, options=None) -> str:
        from .. import server as srv
        _name, mode_id, think_mode, err, extra = resolve_model(model)
        if err:
            raise ProviderError(err, status=400 if not err.startswith("Unknown model") else 404)
        file_refs = srv._upload_images(images)
        effective_prompt = _apply_prompt_options(prompt, options)
        text = srv.generate(effective_prompt, mode_id, think_mode, file_refs, extra)
        return _apply_stop_sequences(text, options)

    def generate_stream(self, model: str, prompt: str, images=None, options=None):
        # A generator function: uploads and upstream connection both happen on
        # the first ``next()`` so pre-content failures are retry-/fallback-able.
        from .. import server as srv
        _name, mode_id, think_mode, err, extra = resolve_model(model)
        if err:
            raise ProviderError(err, status=400 if not err.startswith("Unknown model") else 404)
        file_refs = srv._upload_images(images)
        effective_prompt = _apply_prompt_options(prompt, options)
        yield from srv.generate_stream(effective_prompt, mode_id, think_mode, file_refs, extra)
