# One image for the api and the worker (different start commands), and one for caddy that holds the built pages.
# Build from the repository root:  docker build -f deploy/Dockerfile --target backend -t geora-backend .
# Build arguments: VITE_TURNSTILE_SITE_KEY is public by design (the page needs it), nothing else is put in an image.

# ---- the pages ----
FROM node:22-alpine AS frontend-build
WORKDIR /build
COPY frontend/diagnose/package.json frontend/diagnose/package-lock.json ./
RUN npm ci
COPY frontend/diagnose/ ./
ARG VITE_TURNSTILE_SITE_KEY=""
ENV VITE_TURNSTILE_SITE_KEY=$VITE_TURNSTILE_SITE_KEY
RUN npm run build && test -s dist/index.html && test -s dist/workspace/index.html && test -s dist/admin/index.html

# ---- the python packages, built once ----
FROM python:3.13-slim AS python-build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
COPY backend/requirements.txt /tmp/requirements.txt
RUN /opt/venv/bin/pip install -r /tmp/requirements.txt

# ---- the api and the worker ----
# GEORA_ENV=production is set by docker-compose, not here: the build step below imports the code and must not need the production settings.
FROM python:3.13-slim AS backend
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH=/opt/venv/bin:$PATH
RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin geora
COPY --from=python-build /opt/venv /opt/venv
WORKDIR /app/backend
COPY backend/ /app/backend/
# The plugin download is built from this folder (api/customer_routes.py plugin_zip). The build stops when the zip would be empty.
COPY wordpress-plugin/ /app/wordpress-plugin/
RUN python -c "from api.customer_routes import plugin_zip; size = len(plugin_zip()); assert size > 1000, size; print('plugin zip bytes', size)" \
    && rm -rf /app/backend/venv /app/backend/tests /app/backend/geora_backend.egg-info
USER geora
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health/live', timeout=4)"
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "127.0.0.1"]

# ---- caddy with the built pages ----
FROM caddy:2-alpine AS web
COPY --from=frontend-build /build/dist /srv/app
COPY deploy/Caddyfile /etc/caddy/Caddyfile
COPY deploy/cloudflare_ips.caddy /etc/caddy/cloudflare_ips.caddy
