#!/usr/bin/env python3
"""Real inference smoke test against a deployed Aix Gemini Gateway.

Environment:
    GATEWAY_BASE_URL   e.g. https://aix-gemini-gateway.onrender.com/v1
    GATEWAY_API_KEY    sk-aix-...
    GATEWAY_MODEL      optional, default gemini-3.5-flash

Exit codes: 0 = PASS (real model reply contained the marker),
            1 = FAIL  (request reached the gateway, reply wrong),
            2 = BLOCKED (not configured / unreachable / upstream or
                         auth rejected the request -- see message).

A health-check or model-list success alone is NEVER reported as PASS;
only an actual chat completion containing GATEWAY_CONNECTION_OK passes.

Usage:
    set GATEWAY_BASE_URL=https://.../v1   (PowerShell: $env:GATEWAY_BASE_URL="...")
    python scripts/live_test.py
"""
import json
import os
import sys
import urllib.error
import urllib.request

MARKER = "GATEWAY_CONNECTION_OK"


def _blocked(message):
    print(f"BLOCKED: {message}")
    return 2


def main():
    base_url = (os.environ.get("GATEWAY_BASE_URL") or "").strip().rstrip("/")
    api_key = (os.environ.get("GATEWAY_API_KEY") or "").strip()
    model = (os.environ.get("GATEWAY_MODEL") or "gemini-3.5-flash").strip()

    if not base_url:
        return _blocked("GATEWAY_BASE_URL is not set (expected https://<service>.onrender.com/v1)")
    if not api_key:
        return _blocked("GATEWAY_API_KEY is not set")
    if not base_url.endswith("/v1"):
        print(f"WARNING: GATEWAY_BASE_URL={base_url!r} does not end with /v1; "
              "appending /chat/completions anyway")

    url = f"{base_url}/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "user",
                      "content": f"Reply with exactly {MARKER}"}],
        "stream": False,
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            body = json.loads(response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        hints = {
            401: "gateway rejected the API key -- check GATEWAY_API_KEY",
            403: "access denied by gateway/upstream",
            404: "endpoint/model not found -- check base URL and GATEWAY_MODEL",
            429: "rate limited by gateway or upstream",
            502: "upstream Gemini rejected/failed the request from this hosting "
                 "environment (cloud IPs may be blocked or throttled by Google)",
            503: "gateway overloaded or upstream unavailable",
            504: "upstream timed out",
        }
        hint = hints.get(e.code, "see gateway logs")
        return _blocked(f"HTTP {e.code} from {url}: {hint}. Response: {detail}")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return _blocked(f"could not reach gateway at {url}: {type(e).__name__}: {e}")
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        return _blocked(f"gateway returned a non-JSON response: {e}")

    try:
        content = body["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        print(f"FAIL: unexpected response shape: {json.dumps(body)[:500]}")
        return 1

    if MARKER in content:
        print(f"PASS: model {model} replied with {MARKER}")
        print(f"      reply preview: {content.strip()[:200]!r}")
        return 0
    print(f"FAIL: expected {MARKER!r} in reply, got: {content.strip()[:300]!r}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
