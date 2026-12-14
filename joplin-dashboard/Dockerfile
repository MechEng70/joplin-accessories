# Build context: the repo root (the image needs joplin_common/ from beside this folder):
#   docker build -f joplin-dashboard/Dockerfile -t joplin-dashboard:local .
# The root .dockerignore keeps secrets and local data out of the context.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# OS time zone database, so TZ also applies to the process clock and logs
# (the app itself uses zoneinfo + the tzdata pip package).
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY joplin-dashboard/requirements.txt .
RUN pip install -r requirements.txt gunicorn

COPY joplin-dashboard/joplin_dashboard.py joplin-dashboard/done_snapshot.py joplin-dashboard/themes.py joplin-dashboard/branding.py joplin-dashboard/owner_merge.py joplin-dashboard/owner_bulk.py joplin-dashboard/notebook_visibility.py joplin-dashboard/calendar_feed.py joplin-dashboard/cf_access.py ./
COPY joplin-dashboard/static ./static
COPY joplin_common/*.py ./joplin_common/

# Version shown in Settings and on /api/version: pass the git tag and short commit at build
# (docs/DEPLOY.md step 3). No tag: shows "dev". Build time defaults to now.
ARG APP_VERSION=dev
ARG APP_COMMIT=
ARG APP_BUILT=
RUN python -c "import json, os, datetime; json.dump({'version': os.environ.get('APP_VERSION', ''), 'commit': os.environ.get('APP_COMMIT', ''), 'built': os.environ.get('APP_BUILT') or datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')}, open('version.json', 'w'))"

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app \
 && mkdir /data && chown app /data
USER app

# Container defaults. Secrets (JOPLIN_TOKEN, GCAL_ICAL_URL, DASHBOARD_KEY) are
# passed at run time with -e / --env-file, never baked into the image.
ENV TZ=America/New_York \
    BIND_HOST=0.0.0.0 \
    PORT=5050 \
    SETTINGS_FILE=/data/settings.json
VOLUME /data
EXPOSE 5050

HEALTHCHECK --interval=60s --timeout=5s --start-period=10s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/', timeout=4)"

# One worker so the 5-minute Joplin cache is shared; threads for concurrency.
# No access log: it would record /login?key=... query strings.
CMD ["sh", "-c", "exec gunicorn --bind \"$BIND_HOST:$PORT\" --workers 1 --threads 4 --timeout 60 joplin_dashboard:app"]
