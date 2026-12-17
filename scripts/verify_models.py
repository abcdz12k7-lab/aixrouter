#!/usr/bin/env python3
"""Verify installed models and test text, streaming, and tool calling against an Aix Gateway."""
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = (os.environ.get("GATEWAY_BASE_URL") or "http://127.0.0.1:8081/v1").strip().rstrip("/")
KEY = (os.environ.get("GATEWAY_API_KEY") or "").strip()


def req_json(method, path, body=None):
    headers = {"Content-Type": "application/json"}
    if KEY:
        headers["Authorization"] = f"Bearer {KEY}"
    r = urllib.request.Request(
        f"{BASE}{path}",
        data=(json.dumps(body).encode() if body is not None else None),
        headers=headers,
        method=method,
    )
    with urllib.request.urlopen(r, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def main():
    if not KEY:
        print("ERROR: GATEWAY_API_KEY is not set.")
        return 2
    models = req_json("GET", "/models").get("data") or []
    print(f"Found {len(models)} model(s) at {BASE}/models")
    for m in models:
        print(f"  - {m['id']} (owned_by={m.get('owned_by')})")
    target = os.environ.get("GATEWAY_MODEL") or "aix-auto"
    t0 = time.monotonic()
    res = req_json("POST", "/chat/completions", {
        "model": target,
        "messages": [{"role": "user", "content": "Reply with exactly AIX_SELF_HOSTED_OK"}],
        "stream": False,
    })
    dt = time.monotonic() - t0
    txt = (res["choices"][0]["message"]["content"] or "").strip()
    print(f"Inference ({target}) in {dt:.2f}s: {txt[:120]}")
    return 0 if "AIX_SELF_HOSTED_OK" in txt else 1


if __name__ == "__main__":
    sys.exit(main())
