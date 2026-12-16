# Aix Gemini Gateway -- alternative Docker deployment
# (primary Render deployment uses the native Python runtime + render.yaml)
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Application code only. Secrets (.env, config.json, cookies) are never
# baked into the image -- see .dockerignore -- configure via environment.
COPY gemini_web2api.py ./
COPY gemini_web2api/ ./gemini_web2api/

# Run as a non-root user.
RUN useradd --create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app
USER appuser

# Default local port; cloud platforms inject $PORT at runtime.
EXPOSE 8081

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.environ.get('PORT','8081')}/health\", timeout=4)"

CMD ["sh", "-c", "exec python -u gemini_web2api.py --port ${PORT:-8081}"]
