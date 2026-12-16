#!/usr/bin/env python3
"""
gemini-web2api - Gemini Web to OpenAI API proxy (Aix Gemini Gateway).

Launcher script. The canonical implementation lives in the
``gemini_web2api`` package next to this file (``gemini_web2api/server.py``,
``gemini.py``, ``models.py``, ``tools.py``, ``multimodal.py``,
``config.py``, ``cloud.py``) so there is exactly one implementation to
secure, test, and deploy. Upstream shipped a second, duplicated
single-file copy that had already diverged from the package; this file
preserves the documented invocation:

    pip install -r requirements.txt
    python -u gemini_web2api.py --port "$PORT"        # Render / cloud
    python gemini_web2api.py --port 8081              # local development

Equivalent: ``python -m gemini_web2api``.

Upstream project: https://github.com/Sophomoresty/gemini-web2api
Upstream commit:  2bb988bfcbb82a7fab5d2c99aa5560ff40d64f7e
License:          MIT (see LICENSE) -- copyright notice preserved.

How it works: sends requests to Gemini's web StreamGenerate endpoint
and converts between OpenAI/Google API formats and Gemini's internal
protocol. Model selection uses the upstream MODE_CATEGORY field [79].
Anonymous text generation does not use a Google API key; gateway API
keys (this service's own keys) are enforced separately -- see SECURITY.md.
This launcher must stay in the repository root next to the package
directory; it is not a standalone single-file distribution any more.
"""
import os
import sys

# Make the sibling package importable even if the current working
# directory is elsewhere (e.g. a service manager invoking by path).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gemini_web2api.__main__ import main

if __name__ == "__main__":
    main()
