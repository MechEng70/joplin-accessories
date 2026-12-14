# Joplin Task Sync as a server loop, next to headless Joplin.
# Build context: the repo root (the image needs joplin_common/ from beside this folder):
#   docker build -f joplin-task-sync/Dockerfile -t joplin-task-sync:local .
# The root .dockerignore keeps secrets and local data out of the context.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# OS time zone database, so TZ applies to log times and "today" on the boards.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# Only requests is needed headless (no GTK GUI, no anthropic, no dotenv).
COPY joplin-task-sync/requirements-server.txt ./
RUN pip install --no-cache-dir -r requirements-server.txt

COPY joplin-task-sync/joplin_task_sync.py ./
COPY joplin_common/*.py ./joplin_common/

# Same uid as the dashboard's app user: both read and write /shared (group 10001).
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app \
 && mkdir /data && chown app /data
USER app
# Secrets (JOPLIN_TOKEN) come from --env-file at run time, never baked in.
ENV TZ=America/New_York \
    JOPLIN_URL=http://joplin:80 \
    TASK_SYNC_DATA=/data \
    TASK_SYNC_VIEWS_FILE=/shared/task-sync-views.json \
    TASK_SYNC_STATUS_FILE=/shared/task-sync-status.json \
    TASK_SYNC_SETTINGS_FILE=/shared/tasksync-settings.json \
    TASK_SYNC_TRIGGER_FILE=/shared/tasksync-now \
    TASK_SYNC_LAST_FILE=/shared/last-tasksync.json \
    TASK_SYNC_SYNC_TRIGGER_FILE=/shared/sync-now
VOLUME /data

# Healthy while passes keep finishing: the status file is younger than two intervals
# (interval_seconds in the status file itself, at most 60 minutes) plus 10 minutes.
# The first pass after the upgrade sweeps every note, hence the start period.
HEALTHCHECK --interval=5m --timeout=10s --start-period=30m \
  CMD python -c "import json,os,sys,time; p=os.environ['TASK_SYNC_STATUS_FILE']; i=json.load(open(p)).get('interval_seconds'); i=i if isinstance(i,int) and 60<=i<=3600 else 3600; sys.exit(0 if time.time()-os.path.getmtime(p) < 2*i+600 else 1)"

# docker stop sends SIGTERM: the current pass finishes first (run with --stop-timeout 120).
CMD ["python", "joplin_task_sync.py", "--loop"]
