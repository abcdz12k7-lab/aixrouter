"""Provider registry, routing and fallback orchestration.

Routes are resolved per request. A response is only ever produced by a
provider that explicitly supports the requested model id; fallback may try
another configured provider for that same model, never substitute a
different model. Providers are only called when configured, and nothing
here performs network I/O at import or at /ready time.
"""
import hashlib
import json
import threading
from dataclasses import dataclass, field
from typing import Optional

from ..config import CONFIG, PROVIDER_NAMES
from ..models import MODELS, resolve_model
from .base import CircuitBreaker, Provider, ProviderError
from .gemini_api import GeminiApiProvider
from .openai_compat import OpenAICompatibleProvider
from .web import GeminiWebProvider

__all__ = [
    "Provider",
    "ProviderError",
    "Route",
    "ResolvedModel",
    "ProviderRegistry",
    "get_registry",
    "reset_registry",
    "build_registry",
]

_CONFIG_KEYS = (
    "provider_priority", "default_provider", "enable_provider_fallback",
    "provider_failure_threshold", "provider_cooldown_seconds",
    "request_timeout_sec", "connect_timeout_sec", "retry_attempts",
    "retry_delay_sec", "proxy",
    "gemini_api_key", "gemini_api_base_url", "gemini_api_models",
    "openai_compatible_base_url", "openai_compatible_api_key",
    "openai_compatible_models", "ollama_base_url", "ollama_models",
)


@dataclass(frozen=True)
class Route:
    provider: Provider
    model: str

    @property
    def provider_name(self) -> str:
        return self.provider.name


@dataclass(frozen=True)
class ResolvedModel:
    name: Optional[str] = None
    routes: tuple = field(default_factory=tuple)
    error: Optional[str] = None

    @property
    def is_web(self) -> bool:
        return bool(self.routes) and self.routes[0].provider.name == "gemini_web"


class ProviderRegistry:
    def __init__(self, providers=None, priority=None, breaker=None):
        if providers is None:
            providers = [
                GeminiWebProvider(),
                GeminiApiProvider(),
                OpenAICompatibleProvider("openai_compatible"),
                OpenAICompatibleProvider("ollama"),
            ]
        self.providers = {p.name: p for p in providers}
        raw_priority = priority if priority is not None \
            else CONFIG.get("provider_priority") or list(PROVIDER_NAMES)
        ordered = [name for name in raw_priority if name in self.providers]
        for name in self.providers:
            if name not in ordered:
                ordered.append(name)
        self.priority_names = ordered
        self.breaker = breaker or CircuitBreaker(
            CONFIG.get("provider_failure_threshold", 3),
            CONFIG.get("provider_cooldown_seconds", 60),
        )

    def _configured(self, provider) -> bool:
        try:
            return bool(provider.is_configured())
        except Exception:
            return False

    def _supports(self, provider, model) -> bool:
        try:
            return bool(provider.supports_model(model))
        except Exception:
            return False

    def _pick_auto_route(self):
        """Select the healthiest configured provider+model for 'aix-auto'."""
        order = list(self.priority_names)
        default_prov = CONFIG.get("default_provider")
        if default_prov in order:
            order.remove(default_prov)
            order.insert(0, default_prov)
        # Prefer closed-circuit providers first, then any configured provider.
        closed = [n for n in order if n in self.providers and self._configured(self.providers[n]) and self.breaker.allow(n)]
        candidates = closed or [n for n in order if n in self.providers and self._configured(self.providers[n])]
        routes = []
        default_model = CONFIG.get("default_model") or "gemini-3.6-flash"
        for name in candidates:
            provider = self.providers[name]
            if name == "gemini_web":
                model_id = default_model if default_model in MODELS else "gemini-3.6-flash"
                routes.append(Route(provider, model_id))
                continue
            avail = {}
            try:
                avail = provider.models() or {}
            except Exception:
                avail = {}
            if default_model in avail:
                routes.append(Route(provider, default_model))
            elif name == "gemini_api" and "gemini-2.5-flash" in avail:
                routes.append(Route(provider, "gemini-2.5-flash"))
            elif avail:
                routes.append(Route(provider, next(iter(avail))))
        return routes

    def resolve(self, requested) -> ResolvedModel:
        normalized = requested.strip() if isinstance(requested, str) else requested
        if normalized == "aix-auto":
            routes = self._pick_auto_route()
            if not routes:
                return ResolvedModel(error="No configured provider available for aix-auto")
            return ResolvedModel(name=routes[0].model, routes=tuple(routes))
        web_name, _mode, _think, web_err, _extra = resolve_model(normalized)
        matching = []
        if web_err is None and "gemini_web" in self.providers:
            matching.append("gemini_web")
        if isinstance(normalized, str) and normalized:
            for name in self.priority_names:
                if name == "gemini_web":
                    continue
                provider = self.providers.get(name)
                if provider is None or not self._configured(provider):
                    continue
                if self._supports(provider, normalized):
                    matching.append(name)
        if not matching:
            if web_err and web_err.startswith("Invalid model"):
                return ResolvedModel(error=web_err)
            return ResolvedModel(error=web_err or f"Unknown model: {normalized}")
        order = {name: idx for idx, name in enumerate(self.priority_names)}
        matching.sort(key=lambda n: order.get(n, len(order)))
        default = CONFIG.get("default_provider")
        if default in matching:
            matching.remove(default)
            matching.insert(0, default)
        routes = tuple(Route(self.providers[name], normalized) for name in matching)
        canonical = web_name if web_err is None else normalized
        return ResolvedModel(name=canonical, routes=routes)

    def catalog(self) -> dict:
        """Merged model catalog: web models first, then provider models, plus aix-auto."""
        items = {}
        if "gemini_web" in self.providers:
            for name, cfg in MODELS.items():
                items[name] = {
                    "id": name,
                    "object": "model",
                    "created": 1700000000,
                    "owned_by": "google",
                    "description": cfg.get("desc", ""),
                    "providers": ["gemini_web"],
                    "capabilities": {"streaming": True, "tool_calling": True, "vision": True},
                }
        for name in self.priority_names:
            if name == "gemini_web":
                continue
            provider = self.providers.get(name)
            if provider is None or not self._configured(provider):
                continue
            try:
                discovered = provider.models() or {}
            except Exception:
                discovered = {}
            for mid, meta in discovered.items():
                if mid in items:
                    if name not in items[mid]["providers"]:
                        items[mid]["providers"].append(name)
                    continue
                if not isinstance(meta, dict):
                    meta = {}
                entry = {
                    "id": mid,
                    "object": "model",
                    "created": 1700000000,
                    "owned_by": meta.get("owned_by") or name,
                    "description": meta.get("description") or f"{name} model",
                    "providers": [name],
                    "capabilities": meta.get("capabilities") or {"streaming": True},
                }
                if meta.get("context_window"):
                    entry["context_window"] = meta["context_window"]
                if meta.get("max_output_tokens"):
                    entry["max_output_tokens"] = meta["max_output_tokens"]
                items[mid] = entry
        return items

    def provider_summary(self) -> list:
        """Configuration, auth, and circuit state only; never performs discovery."""
        summary = []
        for name in self.priority_names:
            provider = self.providers.get(name)
            if provider is None:
                continue
            configured = self._configured(provider)
            circuit = self.breaker.snapshot(name)
            if not configured:
                status_detail = "unconfigured"
            elif circuit["state"] == "open":
                reason = self.breaker.last_reason(name)
                if reason in ("challenged", "rate_limited"):
                    status_detail = reason
                else:
                    status_detail = "temporarily_unavailable"
            else:
                status_detail = "operational"

            if name == "gemini_web":
                authenticated = bool(CONFIG.get("cookie_file"))
            elif name == "gemini_api":
                authenticated = configured
            elif name == "openai_compatible":
                authenticated = bool(getattr(provider, "api_key", ""))
            else:
                authenticated = configured

            summary.append({
                "name": name,
                "configured": configured,
                "authenticated": authenticated,
                "available": configured and circuit["state"] == "closed",
                "status": status_detail,
                "circuit": circuit["state"],
                "failures": circuit["failures"],
                "retry_after_sec": circuit["retry_after_sec"],
            })
        return summary


def build_registry() -> ProviderRegistry:
    return ProviderRegistry()


_registry_lock = threading.Lock()
_registry = None
_registry_fingerprint = None


def _fingerprint() -> str:
    payload = {key: CONFIG.get(key) for key in _CONFIG_KEYS}
    raw = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_registry() -> ProviderRegistry:
    global _registry, _registry_fingerprint
    fp = _fingerprint()
    with _registry_lock:
        if _registry is None or _registry_fingerprint != fp:
            _registry = build_registry()
            _registry_fingerprint = fp
        return _registry


def reset_registry():
    global _registry, _registry_fingerprint
    with _registry_lock:
        _registry = None
        _registry_fingerprint = None
