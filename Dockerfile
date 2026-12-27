# ─────────────────────────────────────────────────────────────────
# Linus Music Player — Dockerfile
# Multi-stage build: keeps final image lean
# ─────────────────────────────────────────────────────────────────

# Stage 1: dependency installer
FROM python:3.12-slim AS builder

WORKDIR /app

# Install system build deps for Python wheels
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Copy and install Python dependencies (+ gunicorn for production Linux serving)
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt gunicorn

# Stage 2: runtime image
FROM python:3.12-slim AS runtime

WORKDIR /app

# Install runtime-only system packages
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Copy installed Python packages from builder
COPY --from=builder /install /usr/local

# Copy application source
COPY . .

# Create runtime directories and run as a non-root user
RUN useradd --create-home --shell /usr/sbin/nologin linus \
    && mkdir -p downloads stream_cache lyrics_cache static/wallpapers static/videos static/live_wallpapers \
    && chown -R linus:linus /app

USER linus

# Expose the default port
EXPOSE 5000

# Health check so Docker / compose knows the app is live
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:5000/api/health')"

# Default environment
ENV LINUS_HOST=0.0.0.0
ENV LINUS_PORT=5000
ENV DOCKER=1

# Run the app with production Gunicorn WSGI server (1 worker x 8 threads keeps in-memory download jobs consistent while serving concurrent SSE & media streams)
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "8", "--timeout", "120", "web_app:app"]
