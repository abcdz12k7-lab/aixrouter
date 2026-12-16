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
  ALLOWED_ORIGINS, ENABLE_STREAMING, ENABLE_TOOL_CALLING
"""
import json
import os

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

    # default_model must be a real, configured model id.
    from .models import MODELS
    if config.get("default_model") not in MODELS:
        raise ValueError(
            f"default_model {config.get('default_model')!r} is not a known model; "
            f"known models: {', '.join(sorted(MODELS))}"
        )
    return config
