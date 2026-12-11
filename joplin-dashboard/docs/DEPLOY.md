# Deploy to the media server

Follows Step 3 of `docs/dash-redesign-runbook.md`. **Nothing here has been run for the redesign yet.** Jason runs each step
after review. The live site is `https://dash.glithero.icu` (container `joplin-dashboard`, port 5050, Docker network `joplin`).

| What | Where |
|---|---|
| Source of truth | Laptop: `~/Documents/git/joplin-accessories/joplin-dashboard` (branch `redesign`, merged to `main` first) |
| Code on the server | `/home/plex/apps/joplin-accessories/` on 172.16.5.250 (user `plex`): a copy of the repo's `joplin-dashboard/`, `joplin-task-sync/`, `joplin_common/` and `.dockerignore`. The build context is that folder (since v2.4.0; before, `/home/plex/apps/JoplinDashboard`, now unused) |
| Secrets (env file) | `/home/plex/media/configs/joplin-dashboard.env` (server only, never in the repo or the rsync) |
| Settings and data (`/data`) | `/home/plex/media/configs/joplin-dashboard/` |
| Depends on the dashboard | Home Assistant `sensor.joplin_dashboard_summary` reads `/api/summary` |

## Environment variables (server env file)

Every variable the dashboard reads. Keep this table complete: nothing that changes what the dashboard shows may be
hidden in code or in the env file alone. The template is `.env.example`.

| Variable | Default | What it does |
|---|---|---|
| `JOPLIN_TOKEN` | (required) | Joplin Web Clipper API token. Secret. |
| `JOPLIN_URL` | `http://localhost:41184` | Joplin API address (`http://joplin:80` on the server). |
| `GCAL_ICAL_URL` | empty | Private Google Calendar iCal feed. Secret. |
| `CAL_CACHE_SECONDS` | `300` | How long the calendar feed is cached. |
| `TASK_CACHE_SECONDS` | `300` | How long the Joplin notes snapshot is cached. |
| `TZ` | `America/New_York` | Time zone for due dates and the calendar. |
| `BIND_HOST`, `PORT` | `127.0.0.1`, `5050` | Where the server listens. |
| `DASHBOARD_KEY` | empty | Key for `/login?key=`; without it every write is open. Secret. |
| `EXCLUDED_NOTEBOOKS` | `Trash` | Root notebook titles, comma-separated, whose notes are never read. **Leave it unset.** Which notebooks and sub-notebooks show is set in Settings > Notebook colors. Set but empty hides nothing, not even Trash. Does not affect Task Sync, which has its own list. |
| `SETTINGS_FILE`, `OWNER_LOG`, `TASK_LOG`, `BRANDING_DIR`, `THEMES_DIR`, `SHARED_DIR`, `VERSION_FILE` | see `joplin_dashboard.py` | File locations. The image sets `SETTINGS_FILE=/data/settings.json`; the logs, branding and themes default to the same folder, `SHARED_DIR` to `/shared`. |

## What changed since the running version

- New Python modules the app imports: `themes.py`, `branding.py`, `owner_merge.py`, `owner_bulk.py`. The Dockerfile now copies them. An image built from the old Dockerfile would crash on start.
- New static files: `static/themes/*.json` (Frost, Aurora, Brand Light, Brand Dark), `static/theme.js`, `static/fonts/` (Inter, JetBrains Mono), `static/vendor/Sortable.min.js`. `COPY static ./static` covers all of them. Orbit and Cormorant are gone and nothing references them (a test checks).
- New files the app writes into `/data` on its own: `owner_changes.jsonl`, `done_snapshot.json`, `themes/` (uploaded backgrounds), `branding/` (logo). `/data` is the mounted folder, so they persist.
- The existing `settings.json` keeps working as is (tested with a pre-redesign copy). Per-device prefs in each browser migrate on first load: Orbit becomes Frost, old Plan toggles map to Board.
- No new environment variables are required. The env file stays as it is.

## v2.3.3 notes

- New file the app writes into `/data`: `task_changes.jsonl` (every single-task write and revert; Undo reads it). Like
  `owner_changes.jsonl` it is real data: never tracked, never in the rsync (the `git ls-files` list cannot include it).
- New endpoints: `GET /api/status` (public, no Joplin call), `POST /api/task/revert` (needs the key cookie).
- New env (optional): `CAL_CACHE_SECONDS` (default 300). `docker logs` now shows one INFO line per task write
  (`task change due note=… tid=… change=…`), no task text, no token.
- Extra smoke checks: `curl -s https://dash.glithero.icu/api/status` returns `can_write`, `calendar_configured: true`,
  `calendar_source`. Since v2.3.4 the parsed feed is cached too: the first `/api/data` after a start or a changed feed
  takes a few seconds, later calls are well under 1 s.

## v2.4.0 notes: shared parser, new build context, Kanban configuration (not deployed)

Part of Phase 1 (Task Sync on the server): deploy together with `docs/TASK-SYNC-DEPLOY.md` (repo root docs), dashboard
first.

- Build context is now the mirror's root, `/home/plex/apps/joplin-accessories/` (step 1 and step 3 changed). The task
  parser lives in `joplin_common/`, shared with Task Sync; the image copies it to `/app/joplin_common/`.
- Owners split on `&`, `+`, `/`, commas and " and " everywhere (`Owner: Jason & Katie` is two people). Due dates with
  a comma (`due: May 14, 2026`) were already read right here; Task Sync now reads them the same way.
- New Settings row, Kanban configuration: which notebooks get Task Sync's 00 notes. Reads and writes
  `/shared/task-sync-views.json` (mode 0640, atomic) through `GET`/`POST /api/task-sync/views`; both need the key
  cookie. Saving is off until Task Sync's first pass has written the file. It shows Task Sync's last run from
  `/shared/task-sync-status.json`. No new env variables; `/shared` is the mount the dashboard already has.
- Extra smoke check after the deploy: Settings > Kanban configuration opens and lists the notebook tree. Before Task
  Sync runs on the server it says it has not written its configuration yet.

## v2.3.6 notes: notebook visibility from the GUI only (deployed 2026-12-10)

- The dashboard no longer hides Personal in code. Only `Trash` is hard-excluded (`EXCLUDED_NOTEBOOKS`, see the table
  above). Before, the default was `Personal,Trash`, borrowed from Task Sync's list.
- Settings > Notebook colors now lists sub-notebooks indented under their root, each with its own on/off switch (no
  color; colors stay on roots). A task shows only when its root and every notebook on its path are on. New
  sub-notebooks start on, except Personal / Health and Personal / Finance and everything below them, which start off.
- `settings.json` gains a `subnotebooks` key on the first load (one entry per sub-notebook: `enabled`, `label`, `path`,
  `root`). Root colors, root switches, calendar keywords and everything else are kept as they are. The old image
  ignores the new key, so rollback needs no settings change.
- People lists, owner counts and the merge scope follow the same switches, so hidden notebooks do not leak names.
- New module `notebook_visibility.py`; the Dockerfile copies it (a test checks every local import is copied).
- **Behavior change to expect:** the root Personal is `enabled: true` in the laptop `settings.json` (it never mattered
  before because the env default hid it). If the server copy is the same, Personal tasks appear after the deploy,
  without Health and Finance. Turn Personal off in Settings > Notebook colors if that is not wanted.
- Task Sync is not changed. For Personal tasks to get `tid` markers, Personal must be checked in Task Sync's own GUI
  (its exclusion list is separate). Until then Personal tasks show with `line-…` IDs, which work but change when lines move.

Before step 3, check what the server env file sets (it overrides the default):

```bash
ssh plex@172.16.5.250 "grep '^EXCLUDED_NOTEBOOKS=' /home/plex/media/configs/joplin-dashboard.env || echo not-set"
```

Expect `EXCLUDED_NOTEBOOKS=Trash` (set on purpose since 2026-12-10, same as the default) or `not-set`. If it lists
`Personal` or any other notebook, that notebook is hidden in code again: remove it from the line before the `docker run`.

Extra smoke checks (after section 4):

- [ ] Settings > Notebook colors: roots keep their colors; sub-notebooks are indented under their root with a switch
      and no color picker; Personal / Health and Personal / Finance (and their children) are off.
- [ ] The server has no `jq`; use python3. This prints the sub-notebook count (above 0) and `True` when the root
      colors and switches equal the step 0 backup (replace `<stamp>`):

      ```bash
      ssh plex@172.16.5.250 "python3 -c \"import json; d='/home/plex/media/configs/joplin-dashboard'; n=json.load(open(d+'/settings.json')); o=json.load(open(d+'.bak-<stamp>/settings.json')); print(len(n['subnotebooks']), n['notebooks']==o['notebooks'])\""
      ```
- [ ] Turn one ZZ Test sub-notebook off (create one under ZZ Test if there is none): its tasks leave Today, Board and
      Tasks after Done; turn it back on and they return.
- [ ] No task from Personal / Health or Personal / Finance on any tab, and none of their owners in Settings > People.

## Server sync: change-triggered sync and Sync now (next deploy, not run yet)

Built 2026-12-09, waits for Jason's OK. Two containers change: `joplin` (headless Joplin) gets the new sync loop and a
shared folder, and `joplin-dashboard` gets the same shared folder. Do part A, then the dashboard with the normal steps 0
to 4 below plus the one extra `-v` line, then part C.

| What | Where |
|---|---|
| Sync loop script | Repo `headless-joplin/joplin-sync-run`; server `/home/plex/media/configs/joplin-headless/joplin-sync-run` |
| Shared folder | Server `/home/plex/media/configs/joplin-shared`, mounted at `/shared` in both containers |
| Files in it | `sync-now` (the dashboard writes it, the loop deletes it), `last-sync.json` (the loop writes it after every sync) |
| Headless DB | `/home/plex/media/configs/joplin-headless/data/database.sqlite` (back it up first, A3) |

How it works: the loop replaces the image's `joplin-sync` service by a read-only bind mount over
`/etc/s6-overlay/s6-rc.d/joplin-sync/run`, so the upstream repo and `build.sh` stay untouched and an image rebuild keeps
working. Every 5 s it looks for `/shared/sync-now`; every 15 s it sends one WebDAV PROPFIND (Depth 0) for the Nextcloud
Joplin folder's ETag (it changes when desktop or phone uploads anything); every `sync.interval` (300 s) it syncs anyway.
The login and TLS setting come from `joplin-config.json`, the same file Joplin imports; the password goes to curl on stdin
and is never in an argument or a log line.

### A. Headless Joplin (server)

A1. Laptop: both checks green.

```bash
cd ~/Documents/git/joplin-accessories
headless-joplin/check.sh && joplin-dashboard/check.sh     # both end with "all checks passed"
```

A2. Copy the script and create the shared folder. The folder is owned by `plex` (uid 1000, the same uid as `node` in the
joplin container) with group 10001 (the dashboard's `app` user), mode 2770, so both can create and delete files in it and
nobody else can.

```bash
scp ~/Documents/git/joplin-accessories/headless-joplin/joplin-sync-run plex@172.16.5.250:/home/plex/media/configs/joplin-headless/joplin-sync-run
ssh plex@172.16.5.250
chmod 755 /home/plex/media/configs/joplin-headless/joplin-sync-run
sudo install -d -m 2770 -o plex -g 10001 /home/plex/media/configs/joplin-shared
ls -ld /home/plex/media/configs/joplin-shared        # drwxrws--- plex 10001
```

A3. Record the current container and back up the DB. Stop the container first so the SQLite copy is consistent.

```bash
docker inspect joplin > ~/joplin-inspect-$(date +%Y%m%d).json && chmod 600 ~/joplin-inspect-$(date +%Y%m%d).json
docker stop joplin
cp -a /home/plex/media/configs/joplin-headless/data /home/plex/media/configs/joplin-headless/data.bak-$(date +%Y%m%d-%H%M%S)
ls -la /home/plex/media/configs/joplin-headless/ | grep data.bak
```

A4. Keep the old container for rollback and start the new one with the same settings plus two mounts. The name must stay
`joplin` (the dashboard reaches it by that name on the `joplin` network). No ports are published, as before.

```bash
docker rename joplin joplin-old
docker update --restart no joplin-old
docker run -d --name joplin \
  --restart unless-stopped \
  --network joplin \
  -e TZ=America/New_York \
  -v /home/plex/media/configs/joplin-headless/data:/home/node/.config/joplin \
  -v /home/plex/media/configs/joplin-headless/joplin-config.json:/run/secrets/joplin-config.json:ro \
  -v /home/plex/media/configs/joplin-headless/joplin-sync-run:/etc/s6-overlay/s6-rc.d/joplin-sync/run:ro \
  -v /home/plex/media/configs/joplin-shared:/shared \
  headless-joplin:local
```

A5. Check it. Compare with the old container: only the two new mounts may differ.

```bash
diff <(docker inspect joplin-old --format '{{json .Config.Env}} {{.HostConfig.RestartPolicy.Name}} {{json .HostConfig.NetworkMode}} {{json .Config.Entrypoint}} {{json .Config.Cmd}}') \
     <(docker inspect joplin     --format '{{json .Config.Env}} {{.HostConfig.RestartPolicy.Name}} {{json .HostConfig.NetworkMode}} {{json .Config.Entrypoint}} {{json .Config.Cmd}}') && echo same-settings
docker inspect joplin --format '{{range .Mounts}}{{.Source}} -> {{.Destination}} ({{if .RW}}rw{{else}}ro{{end}}){{"\n"}}{{end}}'
sleep 20; docker logs --tail 20 joplin 2>&1 | grep -av 'Request:'
cat /home/plex/media/configs/joplin-shared/last-sync.json
```

Expect `same-settings`, four mounts, a log line `joplin sync: change-triggered sync: trigger every 5s, ETag every 3x5s,
safety net every 60x5s`, then `starting (startup)` and `finished (startup, ok=true)`, and a `last-sync.json` with
`"reason": "startup"`, `"ok": true`. There must be no `cannot read the sync folder ETag` line (if there is, change
detection is off and only the 300 s timer runs; tell Claude). The dashboard keeps working during all of this: it talks
to the Joplin API, which the new container serves as before.

A6. Change test (ZZ note only). In desktop Joplin add a word to the "ZZ Dashboard test" note. Desktop syncs about 15 s
after an edit. Within 15 s after that the joplin log shows `starting (change)`:

```bash
docker logs --since 2m joplin 2>&1 | grep -a 'joplin sync: \(starting\|finished\)'
```

Then remove the word again.

### B. Dashboard

Do steps 0 to 3 below (the `docker run` in step 3 already has the `-v .../joplin-shared:/shared` line since v2.3.0).

No new environment variables (`SHARED_DIR` defaults to `/shared`).

### C. Smoke tests (in addition to section 4)

- [ ] Header shows `· Server synced HH:MM` next to the connection text, with a time from the last few minutes. The
      tooltip says why it synced and how many items were fetched and updated.
- [ ] Logged in: a cloud "Sync now" button next to Refresh. Click it: the header reads `Syncing…`, the button pulses,
      and within about 10 s a note says `Server synced`; `docker logs --since 1m joplin` shows `starting (manual)`.
- [ ] Private window (read-only): no Sync now button, the `Server synced` text still shows, and
      `curl -i -X POST https://dash.glithero.icu/api/sync-now` returns 403.
- [ ] Edit the ZZ note in desktop Joplin and leave the dashboard open without touching it: the change appears in about
      30 to 50 s (desktop waits about 15 s to sync, the server checks every 15 s, the page checks every 15 s), and the
      `fetched` time advances. Same from the phone app after it syncs.
- [ ] `curl -s https://dash.glithero.icu/api/sync-status` returns `available: true` and the same time as the header.
- [ ] Optional amber check: `docker stop joplin`, wait 11 minutes, the header text turns amber with a dot; `docker start joplin`
      and it turns normal after the startup sync (within about 30 s).
- [ ] No credentials in the logs: `P=$(jq -r '."sync.5.password"' /home/plex/media/configs/joplin-headless/joplin-config.json); docker logs joplin 2>&1 | grep -acF "$P"; unset P` prints 0.

### D. Rollback

Headless Joplin, back to the old container (its DB is the same folder; restore the backup only if the DB is damaged):

```bash
docker rm -f joplin
docker rename joplin-old joplin
docker update --restart unless-stopped joplin
docker start joplin
# Only if the DB is damaged (replace <stamp> with the A3 backup's name):
#   cd /home/plex/media/configs/joplin-headless && docker stop joplin && mv data data.broken && cp -a data.bak-<stamp> data && docker start joplin
```

Dashboard: section 5 as usual. The old image ignores `/shared`, and the new image without the shared folder simply
hides the Sync now button and the server sync text.

After a few good days: `docker rm joplin-old`, and remove `data.bak-<stamp>` with the next cleanup date in HANDOFF.md.
After a future `build.sh` image rebuild, recreate the container with the A4 command (the script and folder are mounts,
not part of the image).

## 0. Before you start (laptop)

```bash
cd ~/Documents/git/joplin-accessories/joplin-dashboard
git status                 # clean, on the commit you reviewed
./check.sh                 # must end with "all checks passed"
TAG=$(git describe --tags --exact-match HEAD); COMMIT=$(git rev-parse --short HEAD); echo "$TAG $COMMIT"
```

`TAG` must print (for example `v2.3.2 84584d9`): tag the commit first (`git tag -a vX.Y.Z -m ...`, push the tag). Step 3
bakes both into the image; the server copy has no git. Without a tag the page would show `dev · <commit>`.

Back up the live settings first (server):

```bash
ssh plex@172.16.5.250 'cp -a /home/plex/media/configs/joplin-dashboard /home/plex/media/configs/joplin-dashboard.bak-$(date +%Y%m%d)'
```

## 1. Copy the code (laptop)

Since v2.4.0 the image needs `joplin_common/` (the task parser shared with Task Sync), which sits beside
`joplin-dashboard/` in the repo. So the server gets a mirror of the repo's three code folders and the root
`.dockerignore`, and the build context is that mirror (step 3). Send only git-tracked files: the `grep -v` on the list
is the filter (rsync ignores `--exclude` for names listed by `--files-from`); the `--exclude` options are a second guard
in case a local data file is ever tracked by mistake (the laptop holds `settings.json*`, `owner_changes.jsonl`,
`task_changes.jsonl`, `done_snapshot.json`, `dashboard.log`, all git-ignored real data).

First time only (server): `mkdir -p /home/plex/apps/joplin-accessories`.

Run from the repo root on the commit you tagged. Dry run first and read the file list:

```bash
cd ~/Documents/git/joplin-accessories
rsync -avn --files-from=<(git ls-files .dockerignore joplin-dashboard joplin-task-sync joplin_common \
    | grep -vE '/(docs|jstests|memory|scratchpad)/|/\.gitignore$|/\.env|settings\.json|\.jsonl$|done_snapshot\.json|\.log$|task-sync-test-log') \
  --exclude '.env' --exclude '.env.*' --exclude '*.env' --exclude '.git' --exclude '.gitignore' \
  --exclude '__pycache__' --exclude '.venv' --exclude 'venv' \
  --exclude 'settings.json*' --exclude '*.jsonl' --exclude 'done_snapshot.json*' \
  --exclude '*.log' --exclude 'state.json' --exclude 'config.json' \
  --exclude 'scratchpad' --exclude '.pytest_cache' \
  ./ plex@172.16.5.250:/home/plex/apps/joplin-accessories/
```

The list must show only `.dockerignore`, code, `Dockerfile`s, `README.md`, `requirements.txt`, `check.sh`, `install.sh`,
`launch_dashboard.sh`, the mockup, `static/`, `joplin_common/` (with `fixtures/`) and the two `joplin_common` symlinks
(`joplin-dashboard/joplin_common -> ../joplin_common`, same in `joplin-task-sync`). It must not show `.env`,
`settings.json*`, `state.json`, `config.json`, any `.jsonl` or `.log`. If it does, stop. Then run it for real: the same
command without `-n`.

`--files-from` cannot be combined with `--delete` (rsync ignores it), so files removed from the repo stay on the server.
The image only copies named modules, `static/` and `joplin_common/*.py`, so a stale `.py` in `joplin-dashboard/` is
harmless; a stale `.py` in `joplin_common/` would be copied, so check
`ssh plex@172.16.5.250 'ls /home/plex/apps/joplin-accessories/joplin_common'` against `git ls-files joplin_common`, and
remove stale files in `static/` by hand the same way.

## 2. Keep the current image for rollback (server)

```bash
docker tag joplin-dashboard:local joplin-dashboard:prev
docker images joplin-dashboard      # both :local and :prev listed, same ID
```

Skip nothing here. Rollback depends on `:prev`.

## 3. Build and swap (server)

```bash
# TAG and COMMIT from step 0 (type them in on the server, or run the build from the laptop over ssh):
# The context is the repo mirror, the Dockerfile is in joplin-dashboard/ (v2.4.0 on; the image needs joplin_common/).
docker build -t joplin-dashboard:local -f /home/plex/apps/joplin-accessories/joplin-dashboard/Dockerfile \
  --build-arg APP_VERSION=<TAG> --build-arg APP_COMMIT=<COMMIT> --build-arg APP_BUILT=$(date -Iseconds) \
  /home/plex/apps/joplin-accessories
docker run --rm --entrypoint python joplin-dashboard:local -c "import joplin_dashboard, joplin_common.task_parser, joplin_common.views" && echo import-ok   # stop here if this fails
docker run --rm --entrypoint cat joplin-dashboard:local version.json; echo   # must show <TAG> and <COMMIT>
docker rm -f joplin-dashboard
docker run -d --name joplin-dashboard \
  --restart unless-stopped \
  --network joplin \
  --env-file /home/plex/media/configs/joplin-dashboard.env \
  -v /home/plex/media/configs/joplin-dashboard:/data \
  -v /home/plex/media/configs/joplin-shared:/shared \
  -p 5050:5050 \
  joplin-dashboard:local
docker logs --tail 30 joplin-dashboard
docker ps --filter name=joplin-dashboard --format '{{.Status}}'     # "healthy" after about a minute
```

The container is down between `docker rm` and `docker run` (a few seconds).

## 4. Smoke tests on `https://dash.glithero.icu`

Laptop browser, hard refresh (Ctrl+Shift+R) first:

- [ ] Version matches the tag: `curl -s https://dash.glithero.icu/api/version` shows `"version": "<TAG>"` and
      `"commit": "<COMMIT>"`; the Settings panel footer and the title's tooltip read `<TAG> · <COMMIT> · built <time>`.
- [ ] Loads in a few seconds; opens on Today; title and subtitle are your branding.
- [ ] Still logged in (no READ-ONLY badge). If not, open `/login?key=<DASHBOARD_KEY>` once.
- [ ] Header tiles (Due today, Overdue, This week, Unassigned) show numbers equal to the Board and Tasks counts (Tasks > Due: Overdue and Today sections match the tiles).
- [ ] Today: Schedule shows today's meetings with past muted, current filled with Now and "ends in N min", the next one outlined, and a thin Now line that moves within a minute; all-day events show an All day badge; Start here card appears only when something is overdue or due today.
- [ ] Board: this week; week arrows and Jump to date work; Overdue toggle works.
- [ ] Tasks: Group by Due, Notebook and Person; Person lists Jason first; search narrows the list; sections fold and stay folded after a reload. `#people` opens Tasks.
- [ ] Settings > People: Jason is in the Merge and Hide lists.
- [ ] Assign all shown on Unassigned: the preview lists Speaker 1/2, Not identified, (no owner) as groups with ticks; unticking a line leaves it as it was (use the ZZ test note).
- [ ] Typing Siva when Shiva exists (or Katy when Katie exists) shows the "looks like" warning.
- [ ] Settings > Appearance: Frost is selected (or your saved theme), glass levels change the look, Aurora and Brand Dark switch cleanly, no "Skipped" warning.
- [ ] Settings > Notebook colors still shows your saved colors and visibility; Branding shows your title.
- [ ] A browser that had Orbit saved comes up in Frost, not blank or unstyled.
- [ ] Old `#plan` bookmark opens the Board.
- [ ] Auto-refresh: change a task in Joplin, leave the page open for the interval (300 s by default); it appears without a reload and the scroll, tab and filters stay. With a sheet or Select mode open nothing moves until it is closed. The `fetched` time in the header advances.
- [ ] Write test on the ZZ test note only: mark one task done, then Undo within 4 seconds; the note line matches the original. Then mark a ZZ task done and let it commit; check the note in Joplin.
- [ ] Without the key (private window): READ-ONLY badge, and `curl -i -X POST https://dash.glithero.icu/api/task/due -H 'content-type: application/json' -d '{}'` returns 403.
- [ ] `curl -s https://dash.glithero.icu/api/summary` returns the same fields as before: `overdue`, `due_today`, `due_week`, `meetings_today`, `first_meeting`, `summary`.
- [ ] Home Assistant: `sensor.joplin_dashboard_summary` updates (Developer tools > States), and the 7:00 notification text still reads right.
- [ ] `docker logs --tail 50 joplin-dashboard` shows no tracebacks and no `/login?key=` lines.

Phone over Tailscale (Android Chrome), after closing the old tab or clearing site data for the host:

- [ ] Page loads at the Tailscale name or address on port 5050, and at the dash.glithero.icu address if you use it on the phone.
- [ ] Header: all four tiles fit on one row with no scrolling; Today's four section pills fit with no clipping.
- [ ] Bottom nav (Today, Board, Tasks) works; swipe between Board days works.
- [ ] Board: day pills scroll sideways, the first and last pill are not clipped, the active pill is fully in view; week title reads like `Dec 7 – 13`; the filter sheet has Overdue, Show weekend and Later (no Expand week).
- [ ] Card: swipe right = Done, swipe left = Defer sheet, amber Undo appears for 4 seconds; the ⋯ menu works.
- [ ] Tasks > Reassign > Add a person: the input stays above the keyboard.
- [ ] Settings > Appearance opens as a sheet and scrolls.

## 5. Rollback (server), if anything is wrong

```bash
docker rm -f joplin-dashboard
docker run -d --name joplin-dashboard --restart unless-stopped --network joplin \
  --env-file /home/plex/media/configs/joplin-dashboard.env \
  -v /home/plex/media/configs/joplin-dashboard:/data -v /home/plex/media/configs/joplin-shared:/shared -p 5050:5050 \
  joplin-dashboard:prev
docker logs --tail 30 joplin-dashboard
```

Data: the new version only adds files to `/data` and never rewrites old keys in `settings.json`, so the old image reads it fine.
If you need to undo a settings change anyway, restore `/home/plex/media/configs/joplin-dashboard.bak-<date>`.
Browsers keep their own prefs; the old version ignores the new ones.

## 6. After the swap

- If it is staying: tag the deployed commit on the laptop (for example `git tag deploy-YYYYMMDD`) so you know what is live.
- Keep `joplin-dashboard:prev` until you have used the new version for a few days, then `docker rmi joplin-dashboard:prev`.
