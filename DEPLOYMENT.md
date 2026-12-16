# Deployment Guide — Aix Gemini Gateway on Render

Beginner-friendly, exact steps. PowerShell commands are given for Windows;
equivalent shell commands work the same on macOS/Linux where noted.
Total time: roughly 10–20 minutes (plus Render's first build).

You do **not** need to keep your computer on after deployment. Render
runs the service; your laptop can be switched off. (Render *Free*
instances sleep when idle — see §24.)

---

## 1. Create your own GitHub repository

1. Sign in at <https://github.com>.
2. Click **+ → New repository**.
3. Name it `aix-gemini-gateway`, keep it **Private** (recommended) or Public,
   tick **“Add a README”** off (we bring our own files).
4. Create the repository.

## 2. Import / fork the upstream code

Option A — clone this project locally first (recommended, steps 3–7):

```powershell
git clone https://github.com/Sophomoresty/gemini-web2api.git aix-gemini-gateway
cd aix-gemini-gateway
git log --oneline -1   # upstream commit should start with 2bb988b (or newer)
```

You will replace/add the deployment files from this distribution
(`render.yaml`, `Dockerfile`, `.env.example`, docs, tests, …) — simply
copy the whole `aix-gemini-gateway` folder you received over the clone,
keeping the `.git` folder if you cloned it yourself.

Option B — GitHub **Fork** button on the upstream repo, then add the files
from this distribution as a commit. (A fork also receives future upstream
changes, which you must re-test before merging.)

> Never commit real keys, `.env`, `config.json`, or cookie files.
> They are git-ignored, but double-check before every push: `git status`.

## 3. Add all deployment files

This distribution already contains them at the repo root:

`render.yaml`, `Dockerfile`, `.dockerignore`, `.env.example`, `requirements.txt`,
`README.md`, `DEPLOYMENT.md`, `API_DOCUMENTATION.md`, `SECURITY.md`,
`tests/`, `scripts/`, `examples/`.

Verify locally:

```powershell
Get-ChildItem render.yaml, Dockerfile, .env.example, requirements.txt
```

## 4. Install dependencies (local check)

```powershell
python --version          # 3.9+ required (3.12/3.13 recommended)
pip install -r requirements.txt
```

## 5. Run local tests

```powershell
pip install pytest
python -m pytest tests/ -q
```

All tests must pass (upstream mocked tests + gateway tests). If PyYAML is
missing, one blueprint-shape test is skipped — install it with
`pip install pyyaml` to run it too (it is **not** a runtime dependency).

## 6. Generate a gateway API key

```powershell
python scripts/generate_api_key.py
# -> sk-aix-<long random value>   (keep it secret; copy it now)
```

Generate 2 keys if you want an immediate spare for rotation later.

## 7. Push the complete codebase to your repository

```powershell
git add -A
git status                 # confirm: no .env, no config.json, no keys, no cookies
git commit -m "Deploy Aix Gemini Gateway on Render"
git remote add origin https://github.com/<YOUR-USERNAME>/aix-gemini-gateway.git
git push -u origin main
```

(Starting from the distributed ZIP instead of a clone/fork? Run
`git init` in the unzipped folder first, then the commands above.
Do not push to the upstream `Sophomoresty/gemini-web2api` remote.)

(If you forked, just commit + push to your fork instead of adding a remote.)

## 8. Open the Render dashboard

Sign in at <https://dashboard.render.com>.

## 9. Connect the GitHub repository

**New → Blueprint** (top-right) → connect GitHub → select
`aix-gemini-gateway`. Render reads `render.yaml` automatically.

## 10. Create the Render Web Service

Render creates **one** web service named `aix-gemini-gateway` from the
blueprint. Do not create a second manual service for the same repo.

## 11. Deploy using render.yaml

Click **Apply** / let the first deploy start. The blueprint already sets:

- Runtime: Python · Plan: Free (change later in §24 if needed)
- Build: `pip install -r requirements.txt`
- Start: `python -u gemini_web2api.py --port $PORT`
- Health check: `/health`
- Auto-deploy on every commit

## 12. Configure secret environment variables

At setup Render prompts for `GATEWAY_API_KEYS` (marked `sync: false`) —
paste the key from §6. Other variables (limits, logging, CORS) are
pre-set in `render.yaml` and listed in `.env.example`; edit them later
under **Service → Environment** if needed. **Never** edit a real key
into `render.yaml` or commit it.

## 13–15. Build/start/health settings

Already correct in the blueprint (§11). Understand why:

- `$PORT` is injected by Render (typically `10000`); our code binds
  `0.0.0.0:$PORT` and falls back to `8081` locally.
- `/health` returns `200 {"status": "healthy"}` without calling Google,
  so Render's health check passes even if upstream is slow/blocked.

Manual equivalent if you ever create the service by hand:
Environment → add each variable from `.env.example`; Settings →
Build Command / Start Command / Health Check Path as above.

## 16. Monitor deployment logs

Service → **Logs**. A healthy start prints:

```
gemini-web2api v1.2.0 (Aix Gemini Gateway)
  Listening: http://0.0.0.0:<port>
  Auth:      required (1 key(s) configured)
```

If it exits with `ERROR: configuration error: ... GATEWAY_API_KEYS ...`,
the key was not set (§12). Fix it under Environment and **Manual Deploy**.

## 17. Find the public Render URL

Service → top of page: `https://<your-service>.onrender.com`
(the current Aix deployment is live at `https://aixrouter.onrender.com`;
**use the URL Render shows**, never guess).
Your API base URL is that URL + `/v1`.

## 18. Test the model listing

```powershell
$env:GATEWAY_BASE_URL = "https://<your-service>.onrender.com/v1"
$env:GATEWAY_API_KEY  = "sk-aix-<your-key>"
$env:GATEWAY_MODEL    = "gemini-3.5-flash-thinking"

curl.exe -s $env:GATEWAY_BASE_URL/models -H "Authorization: Bearer $env:GATEWAY_API_KEY"
# Expect a JSON list containing gemini-3.5-flash-thinking.
# Without the header you must get HTTP 401.
curl.exe -s -o NUL -w "%{http_code}`n" $env:GATEWAY_BASE_URL/models
```

## 19. Test real AI inference

```powershell
python scripts/live_test.py
```

- `PASS` → a real model replied `GATEWAY_CONNECTION_OK`. Done!
- `FAIL` → gateway reachable but reply wrong (check model name).
- `BLOCKED` → read the message. Common cause: Google's web endpoint
  rejects/throttles requests from datacenter IPs (HTTP 502 from the
  gateway, or upstream timeouts). The gateway code is healthy; the
  limitation is upstream/environmental. Do **not** try to spoof or
  circumvent Google's restrictions — instead retry later, try another
  model, or move to a host/region where access is permitted.

## 20. Connect external applications

Set in your client (OpenAI SDK, ChatBox, Cherry Studio, OpenCode, …):

| Field | Value |
|---|---|
| Provider type | OpenAI Compatible |
| Base URL | `https://<your-service>.onrender.com/v1` |
| API Key | `sk-aix-...` (from §6, stored per-client) |
| Model | `gemini-3.5-flash-thinking` (or any id from §18) |

Ready-made examples: `examples/python_example.py`,
`examples/node_example.js`, `examples/curl_example.sh`,
`examples/powershell_example.ps1`, `examples/opencode.json.example`
(copy it to `opencode.json`, replace the host, set env `GATEWAY_API_KEY`).
See [README.md](README.md) “Client configuration”.

## 21. Update through GitHub commits

Edit → commit → push to the synced branch. With
`autoDeployTrigger: commit`, Render rebuilds automatically.
Always run `python -m pytest tests/ -q` locally before pushing.

## 22. Rotate API keys

1. `python scripts/generate_api_key.py` → new key.
2. Render → Environment → `GATEWAY_API_KEYS` =
   `sk-aix-old...,sk-aix-new...` (both valid during transition).
3. Update clients to the new key; verify with §18/§19.
4. Remove the old key from `GATEWAY_API_KEYS` and save (redeploy).
   The old key stops working immediately after the redeploy.

## 23. Troubleshooting

| Symptom | Likely cause & fix |
|---|---|
| Deploy fails: `authentication is required ... GATEWAY_API_KEYS` | Key not set/prompts skipped → §12, then Manual Deploy. |
| `401` from every client | Wrong key, stray spaces/quotes, or key removed. Re-copy from Render env; test §18. |
| `/health` OK but live test `BLOCKED ... 502` | Upstream Gemini blocked/throttled cloud IP or protocol changed. Retry, check logs, try another region/host. Not fixable by code changes alone. |
| First request after idle takes ~30–60 s | Free-plan spin-up from sleep. Normal on Free; see §24. |
| `429` errors | `RATE_LIMIT_PER_MINUTE` reached (per key). Wait a minute or raise the limit in Environment. |
| `503` errors | Too many concurrent requests (`MAX_CONCURRENT_REQUESTS`). Retry; raise only if instance memory allows. |
| `413` errors | Request (e.g. base64 image) > `MAX_REQUEST_BYTES`. Raise it deliberately or shrink the payload. |
| Streaming appears not to work in a client | Client must support SSE; ensure URL ends `/v1` and `stream: true` is set. Raw curl test: `examples/curl_example.sh`. |
| `404 Unknown model` | Model id typo — copy exact ids from §18. Aliases: `gemini-3.5-flash` = `gemini-3.6-flash`. |
| Logs show nothing / service restarts | Check for config errors on startup (§16); confirm start command uses `$PORT` (not hardcoded 8081) when creating the service manually. |
| Docker alternative | Runtime = Docker in a *separate, manual* service (never both). Same env vars; image already reads `$PORT`. |

## 24. Always-on (paid) option

Render **Free** web services spin down after inactivity and spin up on
the next request (slow first reply, no SLA). Legitimate always-on options:

1. Render dashboard → your service → **Settings → Instance Type** →
   upgrade from Free to a paid instance (e.g. Starter). No code change
   needed; deploys/restarts behave identically.
2. Or host the same Docker image on any always-on container platform
   with the same environment variables and a health check on `/health`.

Do **not** add keep-alive ping scripts/cron jobs to defeat sleep —
they waste resources, may violate platform terms, and mask real outages.

---

### Alternative: Docker instead of Render's Python runtime

In Render, create the service manually with **Runtime: Docker** (using
this repo's `Dockerfile`) **instead of** the blueprint service — never
both pointing at production traffic. Set the same environment variables
from `.env.example` (especially `GATEWAY_API_KEYS`), health check path
`/health`. The image runs non-root and starts with
`python -u gemini_web2api.py --port ${PORT:-8081}`.
