"""Entry point: python -m gemini_web2api  (also used by gemini_web2api.py)

Cloud behaviour (Render / any container platform):
  * Binds 0.0.0.0:$PORT (PORT env var; --port CLI wins; 8081 fallback).
    Startup never performs upstream/network calls, so a slow or blocked
    gemini.google.com cannot delay/health-check the HTTP server.
  * Validates configuration and exits with code 2 on error -- in
    particular, production mode without a gateway API key refuses to
    start instead of serving unauthenticated traffic.
  * Handles SIGTERM/SIGINT gracefully (platform deploy/restart).
"""
import argparse
import os
import signal
import sys
import threading

from . import __version__
from .config import CONFIG, apply_env_config, auth_required, find_config, load_config, validate_config
from .gemini import HAS_HTTPX
from .models import MODELS
from .server import GeminiHandler, ThreadedServer


def main(argv=None):
    parser = argparse.ArgumentParser(description="Gemini Web to OpenAI API")
    parser.add_argument("--port", type=int, default=None,
                        help="listen port (overrides $PORT and config.json; default 8081)")
    parser.add_argument("--host", type=str, default=None,
                        help="listen host (overrides $HOST and config.json; default 0.0.0.0)")
    parser.add_argument("--config", type=str, default=None)
    parser.add_argument("--cookie-file", type=str, default=None)
    parser.add_argument("--proxy", type=str, default=None, help="HTTP proxy, e.g. http://127.0.0.1:7890")
    parser.add_argument("--version", action="version", version=f"gemini-web2api {__version__}")
    args = parser.parse_args(argv)

    config_path = args.config or os.environ.get("GEMINI_WEB2API_CONFIG") or find_config()
    if config_path:
        load_config(config_path)

    # Environment (cloud) configuration, then explicit CLI overrides.
    try:
        apply_env_config(CONFIG)
    except ValueError as e:
        print(f"ERROR: invalid environment configuration: {e}", file=sys.stderr, flush=True)
        sys.exit(2)
    if args.port is not None:
        CONFIG["port"] = args.port
    if args.host:
        CONFIG["host"] = args.host
    if args.cookie_file:
        CONFIG["cookie_file"] = args.cookie_file
    if args.proxy:
        CONFIG["proxy"] = args.proxy

    try:
        validate_config(CONFIG)
    except ValueError as e:
        print(f"ERROR: configuration error: {e}", file=sys.stderr, flush=True)
        sys.exit(2)

    port = CONFIG["port"]
    server = ThreadedServer((CONFIG["host"], port), GeminiHandler)

    stopped = threading.Event()

    def _shutdown(signum, frame):
        if stopped.is_set():
            return
        stopped.set()
        print(f"gemini-web2api: received signal {signum}, shutting down...", flush=True)
        # server.shutdown() must not run on the serve_forever thread.
        threading.Thread(target=server.shutdown, daemon=True).start()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _shutdown)
        except (ValueError, OSError, AttributeError):
            pass  # not the main thread / unsupported platform

    print(f"gemini-web2api v{__version__} ({CONFIG.get('app_name')})", flush=True)
    print(f"  Listening: http://{CONFIG['host']}:{port}", flush=True)
    print(f"  Base URL:  http://localhost:{port}/v1", flush=True)
    print(f"  Models:    {', '.join(MODELS.keys())}", flush=True)
    print(f"  Cookie:    {'yes' if CONFIG.get('cookie_file') else 'none (anonymous)'}", flush=True)
    print(f"  Proxy:     {CONFIG.get('proxy') or 'system env'}", flush=True)
    print(f"  Streaming: {'httpx (true streaming)' if HAS_HTTPX else 'urllib (buffered)'}", flush=True)
    print(f"  Temporary: {'yes' if CONFIG.get('temporary_chats', False) else 'no'}", flush=True)
    print(f"  Auth:      {'required' if auth_required(CONFIG) else 'disabled (dev only)'}"
          f" ({len(CONFIG.get('api_keys') or [])} key(s) configured)", flush=True)
    print(f"  Rate:      {CONFIG.get('rate_limit_per_minute')}/min per key,"
          f" concurrency {CONFIG.get('max_concurrent_requests')},"
          f" max_body {CONFIG.get('max_request_bytes')} bytes", flush=True)
    print(flush=True)
    try:
        server.serve_forever(poll_interval=0.1)
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    finally:
        if not stopped.is_set():
            server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
