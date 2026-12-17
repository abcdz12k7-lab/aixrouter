"""Configuration management.

Configuration sources, highest priority first:
  1. CLI arguments (--port / --host / --cookie-file / --proxy)
  2. Environment variables (Render / cloud hosting, see .env.example)
  3. config.json (local development only, git-ignored)
  4. Built-in defaults below

Environment variables (see cloud.apply_env_config):
  APP_NAME, APP_ENV, HOST, PORT, GATEWAY_API_KEYS, GATEWAY_API_KEY,
  REQUIRE_API_KEY, LOG_LEVEL, REQUEST_TIMEOUT, MAX_RETRIES,
  MAX_CONCURRENT_REQUESTS, RATE_LIMIT_PER_MINUTE, MAX_REQUEST_BYTES,
  ALLOWED_ORIGINS, ENABLE_STREAMING, ENABLE_TOOL_CALLING,
  DEFAULT_PROVIDER, DEFAULT_MODEL, PROVIDER_PRIORITY,
  ENABLE_PROVIDER_FALLBACK, PROVIDER_FAILURE_THRESHOLD,
  PROVIDER_COOLDOWN_SECONDS, CONNECT_TIMEOUT,
  GEMINI_API_KEY, GEMINI_API_BASE_URL, GEMINI_API_MODELS,
  OPENAI_COMPATIBLE_BASE_URL, OPENAI_COMPATIBLE_API_KEY,
  OPENAI_COMPATIBLE_MODELS, OLLAMA_BASE_URL, OLLAMA_MODELS
"""
import json
import os
from urllib.parse import urlparse

PROVIDER_NAMES = ("gemini_web", "gemini_api", "openai_compatible", "ollama")

DEFAULT_CONFIG = {
    "port": 8081,
    "host": "0.0.0.0",
    "retry_attempts": 3,
    "retry_delay_sec": 2,
    "request_timeout_sec": 180,
    "gemini_bl": "boq_assistant-bard-web-server_20260716.08_p0",
    "auth_user": None,
    "xsrf_token": None,
    "default_model": "gemini-3.6-flash",
    "log_requests": True,
    "cookie_file": None,
    "proxy": None,
    "api_keys": [],
    "temporary_chats": False,
    # --- Cloud / gateway settings (Aix Gemini Gateway) ---
    "app_name": "Aix Gemini Gateway",
    "app_env": "development",
    # None = auto: required when api_keys are configured or APP_ENV=production
    "require_api_key": None,
    "rate_limit_per_minute": 30,
    "max_concurrent_requests": 3,
    "max_request_bytes": 2097152,
    "allowed_origins": [],
    "enable_streaming": True,
    "enable_tool_calling": True,
    # --- Providers: routing, fallback, resilience ---
    "default_provider": None,
    "provider_priority": list(PROVIDER_NAMES),
    "enable_provider_fallback": True,
    "provider_failure_threshold": 3,
    "provider_cooldown_seconds": 60,
    "connect_timeout_sec": 10,
    # --- Optional providers (all opt-in via env/config; none called unless configured) ---
    "gemini_api_key": None,
    "gemini_api_base_url": "https://generativelanguage.googleapis.com",
    "gemini_api_models": [],
    "openai_compatible_base_url": None,
    "openai_compatible_api_key": None,
    "openai_compatible_models": [],
    "ollama_base_url": None,
    "ollama_api_key": None,
    "ollama_models": [],
    "ollama_num_ctx": None,
    "model_aliases": {},
}

CONFIG = dict(DEFAULT_CONFIG)


def load_config(path: str = None):
    """Load config from JSON file."""
    if path and os.path.exists(path):
        with open(path) as f:
            CONFIG.update(json.load(f))
    return CONFIG


def find_config():
    """Search for config file in standard locations."""
    for p in ["./config.json", os.path.expanduser("~/.config/gemini-web2api/config.json")]:
        if os.path.exists(p):
            return p
    return None


def _parse_bool(value):
    """Parse an env-var boolean. Returns None if value is unset/blank."""
    if value is None:
        return None
    v = str(value).strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"invalid boolean value: {value!r} (expected true/false)")


def _parse_int_env(name, value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be an integer, got: {value!r}")


def _split_csv(value):
    if value is None:
        return []
    return [item.strip() for item in str(value).split(",") if item.strip()]


def apply_env_config(config=None):
    """Apply cloud environment variables onto config dict (in place).

    Raises ValueError with a clear message on malformed values so the
    process can fail fast at startup instead of misbehaving silently.
    """
    if config is None:
        config = CONFIG
    env = os.environ

    if env.get("APP_NAME"):
        config["app_name"] = env["APP_NAME"].strip()
    if env.get("APP_ENV"):
        config["app_env"] = env["APP_ENV"].strip()
    if env.get("HOST"):
        config["host"] = env["HOST"].strip()
    if env.get("PORT"):
        config["port"] = _parse_int_env("PORT", env["PORT"])

    # Gateway API keys: plural var wins; singular is a convenience alias.
    keys = _split_csv(env.get("GATEWAY_API_KEYS"))
    if not keys and env.get("GATEWAY_API_KEY"):
        keys = _split_csv(env["GATEWAY_API_KEY"])
    if keys:
        config["api_keys"] = keys

    require = _parse_bool(env.get("REQUIRE_API_KEY"))
    if require is not None:
        config["require_api_key"] = require

    log_level = (env.get("LOG_LEVEL") or "").strip().upper()
    if log_level in ("WARNING", "WARN", "ERROR", "CRITICAL"):
        config["log_requests"] = False
    elif log_level in ("DEBUG", "INFO"):
        config["log_requests"] = True

    if env.get("REQUEST_TIMEOUT"):
        config["request_timeout_sec"] = _parse_int_env(
            "REQUEST_TIMEOUT", env["REQUEST_TIMEOUT"])
    if env.get("MAX_RETRIES"):
        # MAX_RETRIES counts *extra* attempts after the first try.
        config["retry_attempts"] = _parse_int_env(
            "MAX_RETRIES", env["MAX_RETRIES"]) + 1
    if env.get("RATE_LIMIT_PER_MINUTE"):
        config["rate_limit_per_minute"] = _parse_int_env(
            "RATE_LIMIT_PER_MINUTE", env["RATE_LIMIT_PER_MINUTE"])
    if env.get("MAX_CONCURRENT_REQUESTS"):
        config["max_concurrent_requests"] = _parse_int_env(
            "MAX_CONCURRENT_REQUESTS", env["MAX_CONCURRENT_REQUESTS"])
    if env.get("MAX_REQUEST_BYTES"):
        config["max_request_bytes"] = _parse_int_env(
            "MAX_REQUEST_BYTES", env["MAX_REQUEST_BYTES"])
    if env.get("ALLOWED_ORIGINS") is not None and env["ALLOWED_ORIGINS"].strip():
        config["allowed_origins"] = _split_csv(env["ALLOWED_ORIGINS"])

    streaming = _parse_bool(env.get("ENABLE_STREAMING"))
    if streaming is not None:
        config["enable_streaming"] = streaming
    tool_calling = _parse_bool(env.get("ENABLE_TOOL_CALLING"))
    if tool_calling is not None:
        config["enable_tool_calling"] = tool_calling

    if env.get("DEFAULT_MODEL"):
        config["default_model"] = env["DEFAULT_MODEL"].strip()
    if env.get("DEFAULT_PROVIDER"):
        config["default_provider"] = env["DEFAULT_PROVIDER"].strip().lower()
    if env.get("PROVIDER_PRIORITY") is not None and env["PROVIDER_PRIORITY"].strip():
        config["provider_priority"] = [p.strip().lower() for p in _split_csv(env["PROVIDER_PRIORITY"])]
    fallback = _parse_bool(env.get("ENABLE_PROVIDER_FALLBACK"))
    if fallback is not None:
        config["enable_provider_fallback"] = fallback
    if env.get("PROVIDER_FAILURE_THRESHOLD"):
        config["provider_failure_threshold"] = _parse_int_env(
            "PROVIDER_FAILURE_THRESHOLD", env["PROVIDER_FAILURE_THRESHOLD"])
    if env.get("PROVIDER_COOLDOWN_SECONDS"):
        config["provider_cooldown_seconds"] = _parse_int_env(
            "PROVIDER_COOLDOWN_SECONDS", env["PROVIDER_COOLDOWN_SECONDS"])
    if env.get("CONNECT_TIMEOUT"):
        config["connect_timeout_sec"] = _parse_int_env(
            "CONNECT_TIMEOUT", env["CONNECT_TIMEOUT"])

    if env.get("GEMINI_API_KEY"):
        config["gemini_api_key"] = env["GEMINI_API_KEY"].strip()
    if env.get("GEMINI_API_BASE_URL"):
        config["gemini_api_base_url"] = env["GEMINI_API_BASE_URL"].strip()
    if "GEMINI_API_MODELS" in env:
        config["gemini_api_models"] = _split_csv(env["GEMINI_API_MODELS"])
    if env.get("OPENAI_COMPATIBLE_BASE_URL"):
        config["openai_compatible_base_url"] = env["OPENAI_COMPATIBLE_BASE_URL"].strip()
    if env.get("OPENAI_COMPATIBLE_API_KEY"):
        config["openai_compatible_api_key"] = env["OPENAI_COMPATIBLE_API_KEY"].strip()
    if "OPENAI_COMPATIBLE_MODELS" in env:
        config["openai_compatible_models"] = _split_csv(env["OPENAI_COMPATIBLE_MODELS"])
    if env.get("OLLAMA_BASE_URL"):
        config["ollama_base_url"] = env["OLLAMA_BASE_URL"].strip()
    if env.get("OLLAMA_API_KEY"):
        config["ollama_api_key"] = env["OLLAMA_API_KEY"].strip()
    if "OLLAMA_MODELS" in env:
        config["ollama_models"] = _split_csv(env["OLLAMA_MODELS"])
    if env.get("OLLAMA_NUM_CTX"):
        config["ollama_num_ctx"] = _parse_int_env("OLLAMA_NUM_CTX", env["OLLAMA_NUM_CTX"])
    aliases = dict(config.get("model_aliases") or {})
    for alias_key, env_name in (
        ("aix-chat", "AIX_CHAT_MODEL"),
        ("aix-code", "AIX_CODE_MODEL"),
        ("aix-fast", "AIX_FAST_MODEL"),
        ("aix-reasoning", "AIX_REASONING_MODEL"),
        ("aix-agent", "AIX_AGENT_MODEL"),
    ):
        if env.get(env_name):
            aliases[alias_key] = env[env_name].strip()
    config["model_aliases"] = aliases
    return config


def auth_required(config=None):
    """Whether gateway authentication must be enforced."""
    if config is None:
        config = CONFIG
    require = config.get("require_api_key")
    if require is not None:
        return bool(require)
    if config.get("api_keys"):
        return True
    return str(config.get("app_env", "")).strip().lower() == "production"


def validate_config(config=None):
    """Validate effective configuration. Raises ValueError on problems.

    Called at startup (gemini_web2api.__main__) so an unauthenticated or
    otherwise unsafe production deployment fails immediately with a
    clear message instead of serving traffic.
    """
    if config is None:
        config = CONFIG

    port = config.get("port")
    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
        raise ValueError(f"port must be an integer in 1..65535, got: {port!r}")
    if not str(config.get("host") or "").strip():
        raise ValueError("host must not be empty")

    timeout = config.get("request_timeout_sec")
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) \
            or not (1 <= timeout <= 3600):
        raise ValueError(f"request_timeout_sec must be in 1..3600, got: {timeout!r}")

    attempts = config.get("retry_attempts")
    if not isinstance(attempts, int) or isinstance(attempts, bool) \
            or not (1 <= attempts <= 10):
        raise ValueError(f"retry_attempts must be an integer in 1..10, got: {attempts!r}")

    concurrent = config.get("max_concurrent_requests")
    if not isinstance(concurrent, int) or isinstance(concurrent, bool) \
            or not (1 <= concurrent <= 64):
        raise ValueError(
            f"max_concurrent_requests must be an integer in 1..64, got: {concurrent!r}")

    rate = config.get("rate_limit_per_minute")
    if not isinstance(rate, int) or isinstance(rate, bool) or rate < 0:
        raise ValueError(f"rate_limit_per_minute must be an integer >= 0, got: {rate!r}")

    max_bytes = config.get("max_request_bytes")
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 1024:
        raise ValueError(f"max_request_bytes must be an integer >= 1024, got: {max_bytes!r}")

    keys = config.get("api_keys") or []
    if not isinstance(keys, list) or any(not isinstance(k, str) or not k.strip() for k in keys):
        raise ValueError("api_keys must be a list of non-empty strings")

    production = str(config.get("app_env", "")).strip().lower() == "production"
    if auth_required(config) and not keys:
        raise ValueError(
            "authentication is required (REQUIRE_API_KEY=true or APP_ENV=production) "
            "but no gateway API key is configured. Set GATEWAY_API_KEYS in the "
            "environment (generate one with: python scripts/generate_api_key.py) "
            "or set REQUIRE_API_KEY=false for local development only."
        )
    if production:
        for key in keys:
            if len(key) < 16:
                raise ValueError(
                    "production gateway API keys must be at least 16 characters; "
                    "generate a secure key with: python scripts/generate_api_key.py"
                )

    _validate_provider_settings(config)

    # default_model must be a real, configured model id (web registry or a
    # model explicitly listed for one of the configured providers).
    from .models import MODELS
    known = set(MODELS)
    for key in ("gemini_api_models", "openai_compatible_models", "ollama_models"):
        models = config.get(key) or []
        if not isinstance(models, list) or any(not isinstance(m, str) or not m.strip() for m in models):
            raise ValueError(f"{key} must be a list of non-empty strings")
        known.update(m.strip() for m in models)
    default_model = config.get("default_model")
    if isinstance(default_model, str):
        default_model = default_model.strip()
    if default_model not in known:
        raise ValueError(
            f"default_model {config.get('default_model')!r} is not a known model; "
            f"known models: {', '.join(sorted(known))}"
        )
    return config


def _validate_provider_url(label, value):
    if value is None or value == "":
        return
    parsed = urlparse(str(value))
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"{label} must be an http(s) URL, got: {value!r}")


def _validate_provider_settings(config):
    for name in ("provider_failure_threshold", "provider_cooldown_seconds",
                 "connect_timeout_sec"):
        value = config.get(name)
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError(f"{name} must be an integer, got: {value!r}")
    if not (1 <= config["provider_failure_threshold"] <= 100):
        raise ValueError(
            f"provider_failure_threshold must be in 1..100, got: "
            f"{config['provider_failure_threshold']!r}")
    if not (0 <= config["provider_cooldown_seconds"] <= 3600):
        raise ValueError(
            f"provider_cooldown_seconds must be in 0..3600, got: "
            f"{config['provider_cooldown_seconds']!r}")
    if not (1 <= config["connect_timeout_sec"] <= 120):
        raise ValueError(
            f"connect_timeout_sec must be in 1..120, got: {config['connect_timeout_sec']!r}")

    priority = config.get("provider_priority")
    if not isinstance(priority, list) or not priority:
        raise ValueError("provider_priority must be a non-empty list of provider names")
    clean_priority = []
    for item in priority:
        name = str(item).strip().lower() if isinstance(item, str) else item
        if name not in PROVIDER_NAMES:
            raise ValueError(
                f"provider_priority contains unknown provider {item!r}; "
                f"valid providers: {', '.join(PROVIDER_NAMES)}")
        if name not in clean_priority:
            clean_priority.append(name)
    config["provider_priority"] = clean_priority

    default_provider = config.get("default_provider")
    if default_provider not in (None, ""):
        name = str(default_provider).strip().lower()
        if name not in PROVIDER_NAMES:
            raise ValueError(
                f"default_provider {default_provider!r} is unknown; "
                f"valid providers: {', '.join(PROVIDER_NAMES)}")
        config["default_provider"] = name
    else:
        config["default_provider"] = None

    if not isinstance(config.get("enable_provider_fallback"), bool):
        raise ValueError("enable_provider_fallback must be a boolean")

    _validate_provider_url("gemini_api_base_url", config.get("gemini_api_base_url"))
    _validate_provider_url("openai_compatible_base_url",
                           config.get("openai_compatible_base_url"))
    _validate_provider_url("ollama_base_url", config.get("ollama_base_url"))
    return config
