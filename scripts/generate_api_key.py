#!/usr/bin/env python3
"""Generate a cryptographically secure Aix Gemini Gateway API key.

Usage:
    python scripts/generate_api_key.py          # one key
    python scripts/generate_api_key.py --count 3

Output format: sk-aix-<url-safe random value> (>= 32 random bytes).
Set the result as GATEWAY_API_KEYS on Render (comma-separate several
keys to rotate). Never commit a generated key to git.
"""
import argparse
import secrets
import sys


def generate_key(nbytes=32):
    if nbytes < 32:
        raise ValueError("at least 32 random bytes are required")
    return "sk-aix-" + secrets.token_urlsafe(nbytes)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate gateway API key(s)")
    parser.add_argument("--count", type=int, default=1, help="number of keys (default 1)")
    parser.add_argument("--bytes", type=int, default=32, help="random bytes per key (min 32)")
    args = parser.parse_args(argv)
    if args.count < 1:
        parser.error("--count must be >= 1")
    if args.bytes < 32:
        parser.error("--bytes must be >= 32")
    for _ in range(args.count):
        print(generate_key(args.bytes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
