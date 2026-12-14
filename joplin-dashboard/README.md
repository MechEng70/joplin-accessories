# Joplin Dashboard

A small Flask app that shows tasks from Joplin notes and today's Google Calendar
schedule. Three views: Today (agenda and today's tasks), Board (Overdue, then each
day of the week you are viewing, then Later and No date; use the week arrows or Jump to
date to plan ahead) and Tasks (every open task for your filters, whatever its date, grouped by
Due, Notebook or Person, with a search box). You can
mark tasks done, change due dates (buttons, menu or drag), and every change is
written back to the one task line in the Joplin note, with a 4 second undo.

Tasks are the markdown checkboxes in your notes (`- [ ] text (Owner: Name, due: YYYY-MM-DD)`),
read straight from the Joplin Data API. The notes that `joplin_task_sync.py` generates
(`00 - Task List`, `00 - Kanban Board`, `00 - Weekly Board`) are skipped so tasks
aren't counted twice. Native Joplin to-dos (`is_todo=1`) are included too.

The browser only talks to this server. The Joplin token stays on the server and is
never sent to the page.

## Setup

Needs Python 3 (the image uses 3.13) and a running Joplin with the Data API on (desktop Web Clipper service, or the Joplin CLI `server` command).

```bash
cd joplin-dashboard
cp .env.example .env     # then fill in JOPLIN_TOKEN (and the optional keys below)
./launch_dashboard.sh    # creates .venv, installs requirements, starts the server, opens the browser
# or by hand:
pip install -r requirements.txt
python3 joplin_dashboard.py
```

Open <http://localhost:5050>. The server listens on `127.0.0.1` only unless you set `BIND_HOST`.
Checks: `./check.sh` runs the Python tests, the JS tests, the hard-coded-color check and Semgrep.
The tests never touch your notes; try writes on a throwaway note such as "ZZ Dashboard test".

## Settings in `.env`

`.env` sits next to `joplin_dashboard.py`, is git-ignored and is never copied into the Docker image.
Real environment variables win over `.env`. Names and purpose only; never paste values into docs or chat.

| Key | Default | Purpose |
|---|---|---|
| `JOPLIN_TOKEN` | *(none, required)* | Joplin API token. Full read and write access to your notes |
| `JOPLIN_URL` | `http://localhost:41184` | Joplin Data API address, as seen from the server |
| `DASHBOARD_KEY` | *(none)* | Turns on login for writes (see below). Unset means anyone who can reach the page can edit |
| `CF_ACCESS_ENABLED` | `false` | Turns on the Cloudflare Access login (see Single sign-on below) |
| `CF_ACCESS_TEAM_DOMAIN` | *(none)* | Access team domain, for example `https://glithero.cloudflareaccess.com`. Not a secret |
| `CF_ACCESS_AUD` | *(none)* | The Access application's Application Audience (AUD) tag. Not a secret |
| `GCAL_ICAL_URL` | *(none)* | Fallback Google Calendar secret iCal address. A link saved in Settings > Calendar wins over it; with neither, the schedule is off (see Calendar link below) |
| `CALENDAR_SECRET_FILE` | `secrets/calendar.json` next to the settings file | Where Settings > Calendar stores its link (mode 600, folder 700) |
| `TZ` | `America/New_York` | Time zone for overdue, today and this week, and meeting times |
| `BIND_HOST` | `127.0.0.1` (image: `0.0.0.0`) | Address to listen on |
| `PORT` | `5050` | Port to listen on |
| `SETTINGS_FILE` | `./settings.json` (image: `/data/settings.json`) | Server settings file. Its folder also holds the files below |
| `OWNER_LOG` | `owner_changes.jsonl` next to the settings file | Log of owner changes, used for merge undo |
| `THEMES_DIR` | `themes/` next to the settings file | Your own theme files and uploaded backgrounds |
| `BRANDING_DIR` | `branding/` next to the settings file | Uploaded logo |
| `TASK_CACHE_SECONDS` | `300` | How long Joplin notes are cached. Refresh bypasses it |
| `EXCLUDED_NOTEBOOKS` | `Trash` | Root notebooks whose notes are never read. Leave unset: which notebooks and sub-notebooks show is set in Settings > Dashboard: notebooks and colors |

## Logging in to edit (`DASHBOARD_KEY`)

With `DASHBOARD_KEY` set, everyone who can reach the page can read it, but only logged-in devices can complete tasks,
change dates or owners, or save settings. Others see a READ-ONLY badge and no edit controls.

1. Open `http://<server>:5050/login?key=<DASHBOARD_KEY>` once on each device.
2. The server sets a long-lived cookie (HttpOnly, SameSite=Strict) and redirects to the dashboard.
3. From then on use the plain address. Changing the key logs every device out.

The key is in that URL, so it stays in the browser history of that device. Use https or a network you trust.
The server keeps its access log off so the key is not written down; keep it off.

## Single sign-on (Cloudflare Access)

`https://dashboard.medtechcto.com` reaches the dashboard through a Cloudflare Tunnel, behind Cloudflare Access (Google
login). With `CF_ACCESS_ENABLED=true`, `CF_ACCESS_TEAM_DOMAIN` and `CF_ACCESS_AUD` set, a valid Access login counts
as logged in, so there is no key link to open on that address.

- Cloudflare adds a signed token to every request it lets through (header `Cf-Access-Jwt-Assertion`, or the
  `CF_Authorization` cookie). The server checks it on every request: RS256 signature against the team's public keys
  (`<team domain>/cdn-cgi/access/certs`, cached for an hour, fetched again when a token names an unknown key, at most
  once a minute), issuer = team domain, audience = `CF_ACCESS_AUD`, not expired (30 s leeway).
- Valid token and an email on the allowlist: full edit access, same as the key cookie. Valid token, any other
  email: read-only. No token or a bad one: as before (key cookie or read-only). The page is also reachable on the LAN
  and at dash.glithero.icu, so a header without a valid signature counts for nothing.
- The `DASHBOARD_KEY` login works exactly as before, on every address. `/api/summary` needs no login.
- Settings > Edit access shows "Signed in as <email> (Google via Cloudflare Access)" and a Sign out link
  (`/cdn-cgi/access/logout`, which ends the Access session) when the login came from Access.
- Writes still need a same-host `Origin`, as with the key.

### Allow another email

The allowlist is `access_allowed_emails` in `settings.json` (a list; case does not matter). Without the key the
default is `["jason@medtechcto.com"]`; an empty list lets no Access login edit. The page never shows or saves it, so it
is edited on the server. Two steps:

1. Cloudflare Zero Trust > Access > Applications > the dashboard app > Policies: add the email to the Allow policy,
   or Access will not let that person reach the page at all.
2. On the server, write the full list (it replaces the old one; takes effect on the next request, no restart):

   ```bash
   docker exec -i joplin-dashboard python - <<'EOF'
   import json
   p = "/data/settings.json"
   s = json.load(open(p))
   s["access_allowed_emails"] = ["jason@medtechcto.com", "someone@example.com"]
   json.dump(s, open(p, "w"), indent=2)
   EOF
   ```

Someone allowed through by the Access policy but not on this list can look but not edit.

## Calendar link

Settings > Calendar shows whether a calendar is connected, its name (from the feed), the last good download, how many
events fall in the next 14 days, and the last error. The link itself is write-only: no endpoint returns it, the page
never shows it, and the logs replace it with `<calendar feed>`.

- **Which link is used:** the one saved from Settings > Calendar (`CALENDAR_SECRET_FILE`), else `GCAL_ICAL_URL` from
  `.env` or the env file, else no calendar. The link is read at each fetch, so a change applies without a restart.
- **Replace calendar link:** paste the secret iCal address (Google Calendar: Settings, your calendar, Integrate
  calendar). It must be `https://calendar.google.com/...` (the allow-list is `calendar_feed.ALLOWED_HOSTS`).
- **Test link** downloads the pasted link on the server and reports the calendar name and event count without saving.
  Guards: https only, allowed host only, 10 s, 20 MB, no redirect to another host, 5 tests a minute.
- **Remove link** deletes the saved link; the env link applies again if there is one, otherwise the calendar is off.
- All of this needs the key cookie, like every write.

## Where settings live

| What | Where | Per |
|---|---|---|
| Theme, glass level, accent, background, text size, density, navigation, Hide completed, Board toggles (Overdue, Expand week, Show weekend, Later), name list sort | Browser `localStorage`, key `dashPrefs` (theme cache in `dashThemeCache`) | Device. A phone and a laptop can look different |
| Notebook colors and visibility, branding (title, subtitle, logo), hidden people, name aliases, calendar keyword and domain mapping, `refresh_seconds` (auto-refresh, default 300, 0 = off, 30 to 3600), `access_allowed_emails` (Single sign-on, edited on the server only) | `settings.json` on the server (path from `SETTINGS_FILE`) | Whole dashboard. Every device sees the same |
| Calendar link saved from Settings > Calendar | `secrets/calendar.json` next to `settings.json` (a secret, mode 600) | Whole dashboard |
| Which notebooks get Task Sync's 00 notes (Settings > Joplin: 00 notes (Kanban)) | `/shared/task-sync-views.json` (Task Sync's file) | Task Sync |

Clearing site data in a browser resets that device to the defaults (Frost, glass on, comfortable). `settings.json` is
backed up by copying it; it holds no secrets, but it names your notebooks, so keep it out of git (it is git-ignored).

Older saved settings keep working. A saved theme that no longer exists (Orbit) becomes Frost, and old Plan toggles map to their
Board equivalents or are dropped; `#plan` bookmarks open the Board.

## Themes

Pick a theme in Settings > Appearance. Built in: Frost and Aurora (glass), Brand Light and Brand Dark. Light and dark follow
the device when the choice is Auto.

To add your own theme:

1. Copy a built-in file from `static/themes/` (Frost is a good start) to `themes/` next to `settings.json` (or the folder named by `THEMES_DIR`). Name it `mytheme.json`.
2. Change `"id"` (lowercase letters, digits and dashes, up to 40, must not match a built-in), `"name"` (shown in the picker) and `"scheme"` (`"light"` or `"dark"`, it sets the browser's form colors).
3. Edit `"tokens"`. Each key becomes a CSS variable (`--bg`). Every token is checked: colors are hex or `rgb()/hsl()`, sizes are `px/rem/em`, fonts are names only. A bad file is skipped and the reason shows in Appearance. Nothing in a theme can inject CSS.
4. Reload the page. No restart is needed.

Required tokens: page and surface colors (`bg panel card ink body mute rule`), `accent` and `accent-ink`, `red amber`, the `header-*` set,
`undo-*`, `tag-*`, `note-*`, `knob overlay`, `glass-bg glass-border bg-solid bg-grad-a bg-grad-b`, fonts (`font-text font-display font-num`),
`display-weight`, radii (`radius-panel radius-card radius-ctl radius-sm radius-chip`), `border-w`, `glass-blur` and shadows
(`shadow-card shadow-panel shadow-float glow`). Optional, for glass and glow themes: `glass-panel glass-card glass-edge glass-shadow glow-base glow-1 glow-2 glow-3 bg-mode`.
`themes.py` has the exact list and rules.

Contrast: text must reach WCAG AA (4.5:1) on every surface it sits on (3:1 for the undo icon). The JS tests check this for
every file in `static/themes/` (`jstests/logic.test.js`, "contrast" tests; the pairs are `THEME_PAIRS` in `static/logic.js`). To check a
new theme, copy it into `static/themes/` and run `node --test jstests/*.test.js`; fix any pair it names. Colors the user picks in
Appearance get the same guard in the page: a weak pick offers Fix it or Keep my colors. Do not put colors in CSS or JS: `check.sh` fails on hard-coded colors outside the theme files.

## Test on a phone (LAN or Tailscale)

The default stays `127.0.0.1`. To try the dashboard on a phone, run it in the foreground with an explicit bind, with the normal copy stopped so the port is free:

```bash
BIND_HOST=0.0.0.0 PORT=5050 .venv/bin/python joplin_dashboard.py
```

- LAN: open the port for this session only (`sudo firewall-cmd --add-port=5050/tcp` on Fedora, no `--permanent`), find the address with `hostname -I`, and open `http://<LAN-IP>:5050/` on the phone.
- Tailscale: use the machine's Tailscale name or `100.x` address instead; no firewall change is needed.
- To edit from the phone, open `http://<address>:5050/login?key=<DASHBOARD_KEY>` once, then use the plain address. Always use the same address in the page and for the login, not `localhost`.
- Stop the server when you are done. The key travels over plain http on that network.
- Screenshot sizes used for review are 390x844 and 360x780 (see `docs/screenshots/phone/`).

## Docker and deploy

`docs/DEPLOY.md` has the full steps (copy to the media server, build, swap, smoke tests, rollback). In short:

```bash
docker build -t joplin-dashboard .
docker run -d --name joplin-dashboard --restart unless-stopped -p 5050:5050 \
  --env-file /path/outside/repo/joplin-dashboard.env -v /path/to/data:/data joplin-dashboard
```

- The image runs as a non-root user (uid 10001) under gunicorn and contains no secrets.
- `/data` holds `settings.json`, `owner_changes.jsonl`, `done_snapshot.json`, `themes/` and `branding/`. Copy your `settings.json` there to keep your colors and mapping.
- `JOPLIN_URL` must be reachable from inside the container, for example a Joplin CLI container on the same Docker network.
- Reads and writes to Joplin are retried briefly on `SQLITE_BUSY`.
- The health check only checks that the web server answers. `GET /api/summary` returns 503 when Joplin cannot be read.

## API

- `GET /api/data` returns everything the page renders.
- `GET /api/summary` returns compact counts, for example:
  ```json
  {"overdue": 55, "due_today": 1, "due_week": 24, "meetings_today": 5,
   "first_meeting": "09:30", "summary": "55 overdue, 1 due today, 24 more this week; 5 meetings, first at 09:30."}
  ```
  `due_week` counts tasks after today through Sunday. `meetings_today` is `null`, and `calendar_error`
  is added, when the calendar feed fails.
- `GET /api/calendar` (status, never the link), `POST /api/calendar/test`, `POST /api/calendar/link` and `DELETE /api/calendar/link` back Settings > Calendar. All need the key cookie.
- `POST /api/task/complete`, `POST /api/task/due` and `POST /api/settings` are the write endpoints, guarded by `DASHBOARD_KEY` (key cookie, or an allowed Cloudflare Access login). The task endpoints re-read the note and return 409 if the line changed in Joplin.
- `GET /api/data` is what the page loads (`?refresh=1` bypasses the notes cache).
- `done_snapshot.json` (next to `settings.json`) remembers which tasks were checked at the first read of each day, to count "Done today".

## Files

- `joplin_dashboard.py`: the server
- `static/`: the page (`index.html`, `app.js`, `app.css`, `logic.js`, `theme.js`), themes, vendored SortableJS and fonts, no CDN
- `themes.py`, `branding.py`, `owner_merge.py`, `owner_bulk.py`: theme validation, logo upload, People merge and bulk assign
- `cf_access.py`: Cloudflare Access token check (signature, issuer, audience, expiry, key cache), pure
- `calendar_feed.py`: calendar link storage, precedence, allow-list, guarded download, calendar name, redaction (pure)
- `task_edit.py`: parse and rewrite one task line, board buckets (pure functions)
- `done_snapshot.py`: the daily done-today snapshot
- `check.sh`: runs the Python tests, the JS tests (`node --test jstests/*.test.js`) and Semgrep
- `task_parser.py`: checkbox/owner/due parser, copied word for word from `~/Applications/MeetingGui/joplin_task_sync.py`. `test_dashboard.py` checks the two still match
- `settings.json`: per-notebook colors, branding, hidden people, aliases and calendar mapping (server side)
