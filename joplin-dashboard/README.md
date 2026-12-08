# Joplin Dashboard

A small Flask app that shows tasks from Joplin notes and today's Google Calendar
schedule. Three views: Today (agenda and today's tasks), Board (Overdue, then each
day of the week you are viewing, then Later and No date; use the week arrows or Jump to
date to plan ahead) and People. You can
mark tasks done, change due dates (buttons, menu or drag), and every change is
written back to the one task line in the Joplin note, with a 4 second undo.

Tasks are the markdown checkboxes in your notes (`- [ ] text (Owner: Name, due: YYYY-MM-DD)`),
read straight from the Joplin Data API. The notes that `joplin_task_sync.py` generates
(`00 - Task List`, `00 - Kanban Board`, `00 - Weekly Board`) are skipped so tasks
aren't counted twice. Native Joplin to-dos (`is_todo=1`) are included too.

The browser only talks to this server. The Joplin token stays on the server and is
never sent to the page.

## Run locally (laptop)

```bash
pip install -r requirements.txt
cp .env.example .env   # or create .env with JOPLIN_TOKEN=... and GCAL_ICAL_URL=...
python3 joplin_dashboard.py          # or ./launch_dashboard.sh to also open the browser
```

Then open <http://localhost:5050>. You don't need any environment variables: the
defaults point at desktop Joplin on `localhost:41184`, and the server listens only
on `127.0.0.1`.

Run the tests with `python3 -m unittest -v`.

## Environment variables

Real environment variables take precedence over `.env`.

| Variable | Default | Purpose |
|---|---|---|
| `JOPLIN_URL` | `http://localhost:41184` | Joplin Data API (desktop Web Clipper service or Joplin CLI `server`) |
| `JOPLIN_TOKEN` | *(none, required)* | Joplin API token. It has full read/write access to your notes, so keep it secret |
| `GCAL_ICAL_URL` | *(none)* | Google Calendar "secret address in iCal format". Leave unset to hide meetings |
| `TZ` | `America/New_York` | Time zone for overdue/today/this-week boundaries and meeting times |
| `BIND_HOST` | `127.0.0.1` (image: `0.0.0.0`) | Address the server listens on |
| `PORT` | `5050` | Port the server listens on |
| `DASHBOARD_KEY` | *(none)* | If set, writing (completing tasks, saving settings) requires a login cookie; see below |
| `SETTINGS_FILE` | `./settings.json` (image: `/data/settings.json`) | Notebook colours and calendar mapping (written by the app) |
| `TASK_CACHE_SECONDS` | `300` | How long note data from Joplin is cached. **Refresh** bypasses the cache |
| `EXCLUDED_NOTEBOOKS` | `Personal,Trash` | Comma-separated root notebooks whose tasks are ignored |

## Docker

```bash
docker build -t joplin-dashboard .

docker run -d --name joplin-dashboard --restart unless-stopped \
  -p 5050:5050 \
  -e JOPLIN_URL=http://joplin:41184 \
  -e JOPLIN_TOKEN=... \
  -e GCAL_ICAL_URL=... \
  -e DASHBOARD_KEY=... \
  -v joplin-dashboard-data:/data \
  joplin-dashboard
```

You can also keep the secrets in a file outside the repo and pass `--env-file /path/to/dashboard.env`.

- The image runs as a non-root user (uid 10001) under gunicorn. It contains no secrets: `.env` is excluded by `.dockerignore`.
- `/data` holds `settings.json`. To keep your laptop's colours and calendar mapping, copy `settings.json` into the volume.
- `JOPLIN_URL` must be reachable from inside the container. For example, put a Joplin CLI container on the same Docker network and use its service name. A Joplin bound to `127.0.0.1` on the host can't be reached through the default bridge network.
- Reads from Joplin are retried briefly on `SQLITE_BUSY` / `database is locked`, which happens while the CLI's sync is running. So are writes.
- The health check only checks that the web server responds. `GET /api/summary` returns 503 when Joplin can't be read.

### Editing from a phone (`DASHBOARD_KEY`)

With `DASHBOARD_KEY` set, anyone who can reach the page can read it, but only
authorized devices can complete tasks or change settings. Open this link once on each device:

```
http://<server>:5050/login?key=<DASHBOARD_KEY>
```

It sets a long-lived HttpOnly, SameSite=Strict cookie and redirects to the dashboard.
Unauthorized devices see a **read-only** badge, and the complete/settings controls are hidden.
Changing the key logs every device out. Note that the login URL stays in that browser's
history. Gunicorn's access log is off so the key isn't logged; keep it off.

The `joplin://` "open note" links only work on a computer with Joplin desktop installed.

## API

- `GET /api/data` returns everything the page renders.
- `GET /api/summary` returns compact counts, for example:
  ```json
  {"overdue": 55, "due_today": 1, "due_week": 24, "meetings_today": 5,
   "first_meeting": "09:30", "summary": "55 overdue, 1 due today, 24 more this week; 5 meetings, first at 09:30."}
  ```
  `due_week` counts tasks after today through Sunday. `meetings_today` is `null`, and `calendar_error`
  is added, when the calendar feed fails.
- `POST /api/task/complete`, `POST /api/task/due` and `POST /api/settings` are the write endpoints, guarded by `DASHBOARD_KEY`. The task endpoints re-read the note and return 409 if the line changed in Joplin.
- `GET /api/data` is what the page loads (`?refresh=1` bypasses the notes cache).
- `done_snapshot.json` (next to `settings.json`) remembers which tasks were checked at the first read of each day, to count "Done today".

## Files

- `joplin_dashboard.py`: the server
- `static/`: the page (`index.html`, `app.js`, `app.css`, `logic.js`), vendored SortableJS and fonts, no CDN
- `task_edit.py`: parse and rewrite one task line, board buckets (pure functions)
- `done_snapshot.py`: the daily done-today snapshot
- `check.sh`: runs the Python tests, the JS tests (`node --test jstests/*.test.js`) and Semgrep
- `task_parser.py`: checkbox/owner/due parser, copied word for word from `~/Applications/MeetingGui/joplin_task_sync.py`. `test_dashboard.py` checks the two still match
- `settings.json`: per-notebook colours and calendar keyword/domain mapping
