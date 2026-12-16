# Deploy to the media server

Follows Step 3 of `docs/dash-redesign-runbook.md`. **Nothing here has been run for the redesign yet.** Jason runs each step
after review. The live site is `https://dash.glithero.icu` (container `joplin-dashboard`, port 5050, Docker network `joplin`).

| What | Where |
|---|---|
| Source of truth | Laptop: `~/Documents/git/joplin-accessories/joplin-dashboard` (branch `redesign`, merged to `main` first) |
| Code on the server | `/home/plex/apps/joplin-accessories/` on 172.16.5.250 (user `plex`): a copy of the repo's `joplin-dashboard/`, `joplin-task-sync/`, `joplin_common/` and `.dockerignore`. The build context is that folder (since v2.4.0; before, `/home/plex/apps/JoplinDashboard`, now unused) |
| Secrets (env file) | `/srv/appdata/deploy/joplin-dashboard.env` (server only, never in the repo or the rsync) |
| Settings and data (`/data`) | `/srv/appdata/joplin-dashboard/` |
| Depends on the dashboard | Home Assistant `sensor.joplin_dashboard_summary` reads `/api/summary` |

## Server layout (since the December 2026 move to the new Proxmox host)

Applies to every section below. Older notes that mention `/home/plex/media/configs/...` mean the paths here.

| What | Where (server `media-server`, 172.16.5.250, user `plex`) |
|---|---|
| Code mirror (build context) | `/home/plex/apps/joplin-accessories/` (rsync, step 1; needs `rsync` installed on the server) |
| App data | `/srv/appdata/joplin-dashboard` (dashboard `/data`), `/srv/appdata/joplin-task-sync` (Task Sync `/data`, owner uid 10001, mode 700, needs sudo to read), `/srv/appdata/joplin-headless` (database, `joplin-config.json`, `joplin-sync-run`), `/srv/appdata/joplin-shared` (`/shared`: owner `plex`, group 10001, mode 2770) |
| Run scripts and env files | `/srv/appdata/deploy/run-joplin-dashboard.sh`, `run-joplin-task-sync.sh`, `run-joplin-headless.sh` (mode 700) and `<name>.env` (mode 600, names only: dashboard `DASHBOARD_KEY GCAL_ICAL_URL JOPLIN_TOKEN JOPLIN_URL CF_ACCESS_ENABLED CF_ACCESS_TEAM_DOMAIN CF_ACCESS_AUD` (the last three since v2.6.0), Task Sync `JOPLIN_TOKEN`, headless `TZ`). Rebuilt from `docker inspect` on 2026-12-14. Never print an env file |
| Docker network | `joplin_default` (not `joplin`; the container names `joplin`, `joplin-dashboard`, `joplin-task-sync` still resolve) |
| Backups | `~/Backups/joplin-<date>-pre-<tag>.tgz`, made with sudo by Jason, in the order under "Backup order" below |

### Backup order (Task Sync stops first, starts last)

Never stop or restart headless Joplin (`joplin`) while Task Sync is running a pass. Before T34 a pass that lost Joplin
closed every task whose note it could not read (2026-09-08: 117 tasks). T34 ends such a pass safely, but keep this order:

```bash
docker stop -t 120 joplin-task-sync                         # lets a running pass finish
docker inspect -f '{{.State.Status}}' joplin-task-sync      # must print: exited  (stop here if not)
docker stop joplin
sudo tar -czf ~/Backups/joplin-$(date +%Y%m%d)-pre-<tag>.tgz -C /srv/appdata \
    joplin-shared joplin-dashboard joplin-task-sync joplin-headless deploy
sudo chown plex:plex ~/Backups/joplin-*-pre-<tag>.tgz && chmod 600 ~/Backups/joplin-*-pre-<tag>.tgz
docker start joplin
docker inspect -f '{{.State.Health.Status}}' joplin         # repeat until: healthy
docker start joplin-task-sync
```

The same rule applies to a headless deploy (`run-joplin-headless.sh` restarts `joplin`): stop Task Sync first
(`docker stop -t 120 joplin-task-sync`), run the headless script, wait for healthy, then `docker start joplin-task-sync`.

### The Joplin API token (T39, rotated 2026-12-16)

One token, in three places on the server (names only, never print the values): `api.token` in
`/srv/appdata/joplin-headless/joplin-config.json` (the source; `joplin config --import` copies it into `data/settings.json`
each time the `joplin` container starts), and `JOPLIN_TOKEN` in `/srv/appdata/deploy/joplin-task-sync.env` and
`joplin-dashboard.env`. The laptop (desktop Joplin, the recorder's keyring entry `service joplin account token`,
`~/.zshrc`, `~/.config/environment.d/joplin.conf`, `joplin-dashboard/.env`) uses desktop Joplin's own token, not this one.

- Joplin's API takes the token only as a `?token=` URL parameter, and its API server logs every request URL. So headless
  runs `joplin server start --quiet` (set in `run-joplin-headless.sh`: no request lines in `docker logs joplin`) and
  `data/log-clipper.txt` is a link to `/dev/null` (the same lines, written to a file). Keep both. Check after any headless
  change: `docker logs joplin 2>&1 | grep -c token=` must print 0, and `readlink data/log-clipper.txt` must print `/dev/null`.
- **Restoring a backup made before 2026-12-16 23:10 UTC (any `~/Backups/*.tgz` up to `joplin-20261216-pre-t37.tgz`, or an
  `.env` or `joplin-config.json` copy from then) brings back the old token, which is logged in old logs. After any such
  restore, rotate the token again:** stop Task Sync (`docker stop -t 120`), write one new 64-hex token to the three places
  without printing it, recreate `joplin` (wait for healthy), then the dashboard, then Task Sync, and check that the old
  token gets 403.

Deploy order for a release that touches all three: tag every running image as `:prev`
(`docker tag $(docker image inspect X:local --format '{{.Id}}') X:prev`), back up, rsync (step 1), then one container at a time
with a health and log check between them: dashboard, Task Sync, headless last. To swap a container: build, then run its script
(`/srv/appdata/deploy/run-<name>.sh` stops the old container gracefully, removes it and recreates it from the same image tag:
Task Sync `docker stop -t 120`, headless `docker stop -t 60`, so a running pass or sync finishes; no manual stop step).
Headless: copy `headless-joplin/joplin-sync-run` over `/srv/appdata/joplin-headless/joplin-sync-run` (keep a `.bak-<date>`),
stop Task Sync first ("Backup order" above), run the script, start Task Sync once `joplin` is healthy; no image rebuild.
`run-joplin-headless.sh` ends with `headless-joplin:local joplin server start --quiet` (T39): keep that when editing it. Rollback of a container: edit nothing, `docker tag X:prev X:local`, run its script.

## Environment variables (server env file)

Every variable the dashboard reads. Keep this table complete: nothing that changes what the dashboard shows may be
hidden in code or in the env file alone. The template is `.env.example`.

| Variable | Default | What it does |
|---|---|---|
| `JOPLIN_TOKEN` | (required) | Joplin Web Clipper API token. Secret. |
| `JOPLIN_URL` | `http://localhost:41184` | Joplin API address (`http://joplin:80` on the server). |
| `GCAL_ICAL_URL` | empty | Private Google Calendar iCal feed. Secret. **Fallback since v2.4.2:** a link saved in Settings > Calendar (`/data/secrets/calendar.json`) wins over it; with neither, the calendar is off. |
| `CALENDAR_SECRET_FILE` | `/data/secrets/calendar.json` | Where Settings > Calendar stores the link (mode 600 in a 700 folder, owned by the container user `app`, uid 10001). |
| `CAL_CACHE_SECONDS` | `300` | How long the calendar feed is cached. |
| `TASK_CACHE_SECONDS` | `300` | How long the Joplin notes snapshot is cached. |
| `TZ` | `America/New_York` | Time zone for due dates and the calendar. |
| `BIND_HOST`, `PORT` | `127.0.0.1`, `5050` | Where the server listens. |
| `DASHBOARD_KEY` | empty | Key for `/login?key=`; without it every write is open. Secret. |
| `CF_ACCESS_ENABLED` | `false` | `true` turns on the Cloudflare Access login (v2.6.0, README "Single sign-on"). Needs both values below, or it stays off with a warning in the log. |
| `CF_ACCESS_TEAM_DOMAIN` | empty | Access team domain, `https://glithero.cloudflareaccess.com`. The token issuer; keys come from `<it>/cdn-cgi/access/certs`. Not a secret. |
| `CF_ACCESS_AUD` | empty | Application Audience (AUD) tag of the dashboard's Access application. Not a secret. |
| `EXCLUDED_NOTEBOOKS` | `Trash` | Root notebook titles, comma-separated, whose notes are never read. **Leave it unset.** Which notebooks and sub-notebooks show is set in Settings > Dashboard: notebooks and colors. Set but empty hides nothing, not even Trash. Does not affect Task Sync, which has its own list. |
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
ssh plex@172.16.5.250 "grep '^EXCLUDED_NOTEBOOKS=' /srv/appdata/deploy/joplin-dashboard.env || echo not-set"
```

Expect `EXCLUDED_NOTEBOOKS=Trash` (set on purpose since 2026-12-10, same as the default) or `not-set`. If it lists
`Personal` or any other notebook, that notebook is hidden in code again: remove it from the line before the `docker run`.

Extra smoke checks (after section 4):

- [ ] Settings > Notebook colors: roots keep their colors; sub-notebooks are indented under their root with a switch
      and no color picker; Personal / Health and Personal / Finance (and their children) are off.
- [ ] The server has no `jq`; use python3. This prints the sub-notebook count (above 0) and `True` when the root
      colors and switches equal the step 0 backup (replace `<stamp>`):

      ```bash
      ssh plex@172.16.5.250 "python3 -c \"import json; d='/srv/appdata/joplin-dashboard'; n=json.load(open(d+'/settings.json')); o=json.load(open(d+'.bak-<stamp>/settings.json')); print(len(n['subnotebooks']), n['notebooks']==o['notebooks'])\""
      ```
- [ ] Turn one ZZ Test sub-notebook off (create one under ZZ Test if there is none): its tasks leave Today, Board and
      Tasks after Done; turn it back on and they return.
- [ ] No task from Personal / Health or Personal / Finance on any tab, and none of their owners in Settings > People.

## v2.3.7 notes: Settings notebook sheet (deployed 2026-12-10 with v2.3.8)

Built on branch `v2.3.7` from `9417b1e` in its own worktree, `~/Documents/git/joplin-accessories-v2.3.7`, because
the main checkout holds uncommitted Phase 1 work. **Run steps 0 and 1 from
`~/Documents/git/joplin-accessories-v2.3.7/joplin-dashboard`**, not the main checkout (its working tree is not v2.3.7).
`main` does not have v2.3.7 until Jason merges it after Phase 1.

- Bug fixed: a root that was later moved under another notebook (PapEasy, `dc84066f7d0843298044e3b9727a7c10`, now
  under 99 Past Engagements) showed twice in the sheet, once as a root with its own color and once as a sub-notebook.
- `settings.json` changes on the first page load or sheet open after the deploy, for notebooks that changed level only:
  - Demoted root: its entry leaves `notebooks`. Its sub-notebook entry keeps its own `enabled` (that switch already
    decided visibility in v2.3.6, so nothing on screen changes) and gains `former_color` (unused).
    `calendar_keywords` and `calendar_domains` for it stay in the file, unused.
  - Promoted sub-notebook: gets a root entry with its `enabled` and its `former_color` if it has one, else the next
    color. Its sub entry is removed.
  - Notebooks deleted from Joplin: kept in the file, hidden from the sheet (a resync can still reclaim them).
- `GET /api/settings` now reads the notebook list from Joplin (the same cached read as `/api/data`) and adds a
  read-only `_live` list; `POST` drops it. If Joplin can't be read the sheet says so and lists nothing.
- Settings: "Notebook colors" is now "Notebook configuration and colors". Each root with sub-notebooks has an arrow that
  shows or hides them, collapsed by default, with "N sub-notebooks, M off" on the collapsed row. Open roots are
  remembered per device (`localStorage` `dashPrefs.nbOpen`).
- No new env, no Dockerfile change, no new module. Rollback (section 5) needs no settings change: v2.3.6 makes root
  entries only for live roots and ignores `former_color`.

Extra smoke checks (after section 4):

- [ ] Settings > Notebook configuration and colors: the row and the sheet heading use the new name.
- [ ] PapEasy appears only under 99 Past Engagements (open its arrow): no PapEasy root row, no second color picker for it.
- [ ] Server file check (replace `<stamp>` with step 0's backup). Expect `False True True`: PapEasy is not a root
      entry, it has a sub entry, and the calendar keywords are unchanged:

      ```bash
      ssh plex@172.16.5.250 "python3 -c \"import json; d='/srv/appdata/joplin-dashboard'; n=json.load(open(d+'/settings.json')); o=json.load(open(d+'.bak-<stamp>/settings.json')); p='dc84066f7d0843298044e3b9727a7c10'; print(p in n['notebooks'], p in n.get('subnotebooks', {}), n.get('calendar_keywords')==o.get('calendar_keywords'))\""
      ```
- [ ] Every root with sub-notebooks starts collapsed with an arrow and a line like "12 sub-notebooks, 7 off" that
      matches the switches when opened. Roots with none have no arrow.
- [ ] Open two roots, Done, hard refresh, reopen the sheet: the same two are open. Close one, reload: it stays closed.
- [ ] While collapsed, the root switch and color picker still work: change a ZZ Test color, Done, it shows on the cards;
      change it back.
- [ ] Keyboard (laptop): Tab reaches each arrow, Enter and Space open and close it; a screen reader announces it as a
      button, collapsed or expanded.
- [ ] Phone: the sheet is full screen with no sideways scroll; the arrows are easy to hit; the count line wraps under the
      name cleanly; opening a long root scrolls inside the sheet.


## v2.3.8 notes: sub-notebooks in Tasks > Notebook and the notebook chips (deployed 2026-12-10)

On the same `v2.3.7` branch, one commit after v2.3.7, from the same worktree
(`~/Documents/git/joplin-accessories-v2.3.7/joplin-dashboard`). Deploying v2.3.8 also deploys v2.3.7, so do the
v2.3.7 smoke checks below as well. `TAG` / `COMMIT` in step 0 must print `v2.3.8` and the v2.3.8 commit.

- Tasks > Notebook: each root shows its total, then a subgroup per notebook its tasks sit in, labelled with the path
  below the root (`MSM - MSBT / MSBT`), each with its own count. Tasks directly in the root come first, under the root's
  name. A root with one subgroup shows no subgroup header. Both levels fold; folds are kept per device in the existing
  `dashPrefs.tkClosed` list (subgroups as `notebook:<root>/<notebook>`). Everything starts open.
- Notebook chips: picking a root (chip on desktop, the notebook menu on the phone) shows a second row with its
  sub-notebooks at every level that have open tasks for the person filter, with counts. A sub-notebook chip filters
  every view (tiles, Today, Board, Tasks) to that notebook and everything below it. "All" or another root clears it.
  Like the root chip, the choice is not kept across a reload. Merge names still scopes by root.
- Hidden sub-notebooks (Settings switches) never send tasks, so they never appear as groups or chips.
- `/api/data` tasks gain `notebook_path_ids` and `notebook_path_titles`. `/api/summary` is unchanged. No settings
  change, no new env, no Dockerfile change. Rollback (section 5) is safe: v2.3.7 ignores the new fields, and the new fold ids
  in `dashPrefs` do nothing there.

Extra smoke checks (after section 4):

- [ ] Tasks > Group by Notebook: Teaching shows its total, then subgroups for the MSM - MSBT paths and UGA, each with its
      own count, and the counts add up to Teaching's total. Tasks directly in Teaching, if any, come first under "Teaching".
- [ ] A root with tasks in one notebook only (no sub-notebooks used) shows its cards with no subgroup header.
- [ ] Fold one subgroup and one root, hard refresh: both stay folded, the rest open. Unfold them again.
- [ ] Chip drill-down (laptop): click Teaching; a second row shows "All of Teaching" and its sub-notebooks with counts.
      Click UGA: the tiles, Today, Board and Tasks show only UGA tasks. Click All: both rows reset and every task is back.
- [ ] Pick a person chip with no UGA tasks while UGA is picked: the UGA chip stays (count 0) and can be cleared.
- [ ] Switch a ZZ Test sub-notebook off in Settings: it disappears from Tasks subgroups and the second chip row; switch
      it back on.
- [ ] Phone: pick Teaching in the notebook menu; the second row wraps under the menus with big enough chips, scrolls
      inside itself if long, and nothing scrolls sideways. Subgroup headers in Tasks are easy to tap.

## v2.4.0 notes: shared parser, new build context, Kanban configuration (deployed 2026-12-11)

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
## v2.4.1 notes: phone swipe survives a reload mid-gesture (deployed 2026-12-11)

- Bug (all versions with card swipes, exposed 2026-12-11 by frequent server syncs): a reload that re-rendered the list
  while a finger was on a card replaced the card under the finger. Touch events stay on the removed node, so the swipe
  handlers never saw the rest of the gesture: no Done edge, no Done, no Undo, no error.
- Fix (`static/app.js`): while a finger is on a card, `render()` waits (like during a drag) and draws on release;
  `touchcancel` now resets the card; a 10 s cap means a lost touchend can never block drawing for good. No server change.
- Extra smoke check (phone): with Sync now pressed (or right after a Task Sync pass), swipe a ZZ card right: Done edge,
  Undo, Undo restores, a second swipe works.

## v2.4.2 notes: clearer Settings names, Settings > Calendar, next Task Sync pass

Dashboard only. Task Sync and `joplin_common/` are not changed (the Task Sync container is not rebuilt or restarted).

- **Renames.** "Notebook configuration and colors" is now "Dashboard: notebooks and colors"; "Kanban configuration"
  is now "Joplin: 00 notes (Kanban)". Same sheets, same files.
- **Settings > Calendar** (the old read-only "Calendar feed" row, now with Edit). Shows connected or not, the
  calendar name from the feed, the last good download, the event count in the next 14 days, the last error. Replace,
  Test and Remove the link from the page. The link is never sent to the browser, logged or returned.
- **Where the link lives.** A link saved from the page goes to `/data/secrets/calendar.json` (folder 0700, file 0600,
  owned by `app`, written atomically). It wins over `GCAL_ICAL_URL`, which stays as the fallback; with neither the
  calendar is off. The link is read on every fetch, so a change applies without a restart. Nothing changes until
  someone saves a link: after this deploy the sheet says "Set in the server env file".
- **Backups:** `secrets/` is owned by the container user (uid 10001, folder 0700, file 0600), so the step 0 `cp -a`
  run as `plex` cannot read it. Once a link has been saved, step 0 prints `cp: cannot open .../secrets/calendar.json
  for reading: Permission denied` (or cannot access the folder) and exits non-zero; every other file is still copied.
  That is expected: the link is not in the backup (paste it again from Google Calendar if ever needed). Check the
  rest of the backup with `ls -la` as usual. Note: `/srv/appdata/joplin-dashboard` itself is mode 777
  (since before v2.4.2); `secrets/` is the only part that is private.
- **Guards on Test link and Save:** https only, host `calendar.google.com` only (`calendar_feed.ALLOWED_HOSTS`),
  10 s, 20 MB, no redirect to another host, 5 tests a minute. The main feed download now has the same 20 MB cap and
  follows redirects only on its own host or the allow-list (15 s budget, as before).
- **Logs:** the existing `/login?key=` filter now also replaces any calendar link (saved, env, tested, or any
  `calendar.google.com/calendar/ical/...` URL or path) with `<calendar feed>`, on the app, werkzeug, urllib3 and
  gunicorn loggers and in tracebacks. New INFO lines: `calendar link replaced (saved in the data folder)`,
  `calendar link removed; ...`, `calendar link tested: ok, N event(s) in 14 days`.
- **Joplin: 00 notes (Kanban)** shows "Changes apply at the next pass, about HH:MM" under "Task Sync last ran HH:MM"
  (from `next_run_at` in `/shared/task-sync-status.json`); after Save, "Saved. Applies at about HH:MM." Missing status,
  or `next_run_at` more than 5 minutes in the past: "Task Sync hasn't reported recently." Read-only.
- New module `calendar_feed.py` (the Dockerfile copies it; a test checks every local import is copied). New endpoints
  `GET /api/calendar`, `POST /api/calendar/test`, `POST /api/calendar/link`, `DELETE /api/calendar/link`, all behind
  the key cookie. `/api/summary` keeps its six fields. No new required env variable.
- **Rollback (section 5):** v2.4.1 ignores `/data/secrets/` and uses `GCAL_ICAL_URL` only. If a link was saved and the
  env file holds an older link, the old image shows the env link's calendar.

Extra smoke checks (after section 4), laptop browser, hard refresh:

- [ ] Settings shows "Dashboard: notebooks and colors" and "Joplin: 00 notes (Kanban)" with the new small text; both
      sheets open with the new headings.
- [ ] Settings > Calendar: Status Connected, Link "Set in the server env file", the calendar name, a last fetch time
      from the last few minutes, and an event count. Today's events on the Schedule match the Board/Today schedule.
- [ ] The link is not in the page source or the settings answer. Run on the laptop (prints `0 0 0`; the private part
      of a Google link is the `private-...` path segment, so look for that and for `calendar/ical`):

      ```bash
      for p in / /api/settings /api/status; do curl -s "https://dash.glithero.icu$p" | grep -ciE 'calendar/ical|private-' ; done | tr '\n' ' '; echo
      ```

      Logged-in only: in the browser DevTools Network tab, the `/api/calendar` answer has `"set": true` and no URL.
- [ ] `docker logs --since 10m joplin-dashboard 2>&1 | grep -ciE 'calendar/ical|private-'` prints 0.
- [ ] Settings > Joplin: 00 notes (Kanban): "Task Sync last ran HH:MM." then "Changes apply at the next pass, about
      HH:MM." The second time equals `next_run_at` in the status file. The file is `0640 10001:10001` (Task Sync's
      user), so `plex` cannot read it; read it through the dashboard container:
      `ssh plex@172.16.5.250 "docker exec joplin-dashboard python -c \"import json; print(json.load(open('/shared/task-sync-status.json'))['next_run_at'])\""`.
- [ ] Phone: Settings rows wrap their new small text and every Edit button is full size; the Calendar sheet is full
      screen, its buttons fit, nothing scrolls sideways.
- [ ] Optional, only with a link you want to keep: paste it in Settings > Calendar, Test link (name and count, nothing
      saved), Save link (Link "Set here", Today's schedule follows), Remove link (back to "Set in the server env file").
      `ssh plex@172.16.5.250 'docker exec joplin-dashboard ls -ln /data/secrets'` shows `-rw------- 1 10001` for
      `calendar.json` (`plex` cannot list the folder itself; that is the point).

## v2.6.0 notes: Cloudflare Access login (dashboard only)

`https://dashboard.medtechcto.com` goes through the Cloudflare Tunnel (cloudflared LXC 101 on pve, origin
`http://172.16.5.250:5050`) behind Cloudflare Access (Google, policy: only `jason@medtechcto.com`). v2.6.0 makes a valid
Access login count as logged in. One container: `joplin-dashboard` (rebuilt: new `cf_access.py`, PyJWT and cryptography).

- **Env file, before the run script.** Append the three non-secret lines to `/srv/appdata/deploy/joplin-dashboard.env`
  without printing the file (check names only with `grep -c '^CF_ACCESS_' ...`):
  `CF_ACCESS_ENABLED=true`, `CF_ACCESS_TEAM_DOMAIN=https://glithero.cloudflareaccess.com`,
  `CF_ACCESS_AUD=29c37b48429fff1d20df019c23216424c84bd6ecfcda1ce899945fec6cab077d`. The run script passes the file with
  `--env-file`, so no script change.
- **Allowlist:** `access_allowed_emails` in `/data/settings.json`; missing = `["jason@medtechcto.com"]`. README
  "Allow another email" has the command. The page never shows or saves it.
- **Outbound:** the container fetches `https://glithero.cloudflareaccess.com/cdn-cgi/access/certs` the first time a token
  arrives and then about hourly. If that fails the log says `Cloudflare Access: could not load keys` and Access logins
  are read-only until it works (key login unaffected).
- **Rollback:** `docker tag joplin-dashboard:prev joplin-dashboard:local` and run the script. The old image ignores the
  three variables and the settings key; Access visitors are then read-only until they open the key link.

Extra smoke checks:

- [ ] `docker logs joplin-dashboard` has no `CF_ACCESS_ENABLED is set but` warning.
- [ ] `curl -s -H 'Cf-Access-Jwt-Assertion: x.y.z' http://172.16.5.250:5050/api/status` shows `"can_write": false` and
      `"access": null` (spoofed header ignored); the log has one `Cloudflare Access login rejected: malformed token` line.
- [ ] dashboard.medtechcto.com (Firefox, signed in): no READ-ONLY badge; Settings > Edit access reads "Logged in",
      "Signed in as jason@medtechcto.com (Google via Cloudflare Access)", Sign out link. A ZZ test task done + Undo works.
- [ ] Sign out goes to Cloudflare's logged-out page; opening the dashboard again asks for Google.
- [ ] dash.glithero.icu and the LAN address: key login as before, no Sign out link.

## v2.5.0 notes: 00 lists follow a change within about a minute (Task Sync, dashboard and headless sync loop change)

Three containers: `joplin-task-sync` (rebuilt), `joplin-dashboard` (rebuilt), `joplin` (headless: new `joplin-sync-run`,
container restarted). `joplin_common/tasksync_settings.py` is new (both images copy `joplin_common/*.py`).

- **Task Sync timing is a file.** `/shared/tasksync-settings.json` (`interval_minutes` default 5, 1 to 60;
  `nudge_enabled` default true; `min_gap_seconds` default 30, 10 to 600), re-read every 5 s, so a change needs no
  restart. A missing file or a bad value uses the default for that value and logs `Task Sync settings: ...` once.
  `TASK_SYNC_INTERVAL` is gone (ignored, warned about); the image HEALTHCHECK now uses `interval_seconds` from the status
  file.
- **Nudge.** Every 5 s Task Sync looks for `/shared/tasksync-now`; if there and nudging is on it deletes it and runs
  one pass, never sooner than `min_gap_seconds` after the last pass ended (it waits, then runs once). One pass at a
  time; triggers during a pass collapse into one more pass after it. A pass that starts for any reason (timer too)
  answers a waiting nudge. With nudging off the file is deleted and ignored.
- **Who writes the trigger.** The dashboard after every task write that reached Joplin (done, defer, date, reassign,
  undo, bulk assign, merge, merge undo). The browser holds a write for the 4 s undo window before sending it, so the
  trigger comes after that window; an undo is a write and nudges again. The headless loop after a successful sync
  that fetched remote items (a desktop edit arrived) and after every Sync now. Settings > Task lists > Update lists now
  writes `manual` in it: that pass runs even with nudging off (a person asked), after the same minimum gap.
- **No ping-pong.** After a pass that wrote notes Task Sync writes `/shared/sync-now` with the text `tasksync` (not
  if a Sync now is already waiting). The loop reports that sync as reason `tasksync`; it uploads and fetches nothing,
  so it does not nudge back. If it did fetch items it does nudge (those items are new to Task Sync).
- **Settings > Task lists** (logged-in): "Lists updated HH:MM:SS . reason . N notes written" from
  `/shared/last-tasksync.json`, Update lists now, interval, nudge on/off, minimum gap. `GET/POST /api/task-sync/lists`,
  `POST /api/task-sync/update-now`.
- **Cost.** A pass takes about a second and only writes notes that changed; at 5 minutes it runs 288 times a day (was 96).
- **Rollback:** the old Task Sync image ignores the new files and runs every 15 minutes (it needs `TASK_SYNC_INTERVAL=900`,
  which the old image sets itself). The old headless script ignores `tasksync-now` and treats a `tasksync` trigger as a
  Sync now. The old dashboard never writes the trigger.

Extra smoke checks:

- [ ] Settings > Task lists shows "Lists updated ..." with a time from the last few minutes; Save with interval 3 and
      the log shows the loop using it within a minute (`docker logs joplin-task-sync`: passes about 3 minutes apart).
- [ ] Mark a task done in the dashboard on the ZZ test note, wait out the 4 s: within about 40 s the 00 - Task List
      shows it done and Settings > Task lists says `nudge`. No second pass follows.
- [ ] Update lists now: a pass with reason `manual` within the minimum gap.
- [ ] `docker logs --since 10m joplin` shows `asked Task Sync for a pass` only after a sync that fetched items or
      Sync now, and a `tasksync` sync after a pass that wrote notes, with no further `asked Task Sync` after it.

## Server sync: change-triggered sync and Sync now (next deploy, not run yet)

Built 2026-12-09, waits for Jason's OK. Two containers change: `joplin` (headless Joplin) gets the new sync loop and a
shared folder, and `joplin-dashboard` gets the same shared folder. Do part A, then the dashboard with the normal steps 0
to 4 below plus the one extra `-v` line, then part C.

| What | Where |
|---|---|
| Sync loop script | Repo `headless-joplin/joplin-sync-run`; server `/srv/appdata/joplin-headless/joplin-sync-run` |
| Shared folder | Server `/srv/appdata/joplin-shared`, mounted at `/shared` in both containers |
| Files in it | `sync-now` (the dashboard writes it, the loop deletes it), `last-sync.json` (the loop writes it after every sync) |
| Headless DB | `/srv/appdata/joplin-headless/data/database.sqlite` (back it up first, A3) |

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
scp ~/Documents/git/joplin-accessories/headless-joplin/joplin-sync-run plex@172.16.5.250:/srv/appdata/joplin-headless/joplin-sync-run
ssh plex@172.16.5.250
chmod 755 /srv/appdata/joplin-headless/joplin-sync-run
sudo install -d -m 2770 -o plex -g 10001 /srv/appdata/joplin-shared
ls -ld /srv/appdata/joplin-shared        # drwxrws--- plex 10001
```

A3. Record the current container and back up the DB. Stop the container first so the SQLite copy is consistent.

```bash
docker inspect joplin > ~/joplin-inspect-$(date +%Y%m%d).json && chmod 600 ~/joplin-inspect-$(date +%Y%m%d).json
docker stop joplin
cp -a /srv/appdata/joplin-headless/data /srv/appdata/joplin-headless/data.bak-$(date +%Y%m%d-%H%M%S)
ls -la /srv/appdata/joplin-headless/ | grep data.bak
```

A4. Keep the old container for rollback and start the new one with the same settings plus two mounts. The name must stay
`joplin` (the dashboard reaches it by that name on the `joplin` network). No ports are published, as before.

```bash
docker rename joplin joplin-old
docker update --restart no joplin-old
docker run -d --name joplin \
  --restart unless-stopped \
  --network joplin_default \
  -e TZ=America/New_York \
  -v /srv/appdata/joplin-headless/data:/home/node/.config/joplin \
  -v /srv/appdata/joplin-headless/joplin-config.json:/run/secrets/joplin-config.json:ro \
  -v /srv/appdata/joplin-headless/joplin-sync-run:/etc/s6-overlay/s6-rc.d/joplin-sync/run:ro \
  -v /srv/appdata/joplin-shared:/shared \
  headless-joplin:local
```

A5. Check it. Compare with the old container: only the two new mounts may differ.

```bash
diff <(docker inspect joplin-old --format '{{json .Config.Env}} {{.HostConfig.RestartPolicy.Name}} {{json .HostConfig.NetworkMode}} {{json .Config.Entrypoint}} {{json .Config.Cmd}}') \
     <(docker inspect joplin     --format '{{json .Config.Env}} {{.HostConfig.RestartPolicy.Name}} {{json .HostConfig.NetworkMode}} {{json .Config.Entrypoint}} {{json .Config.Cmd}}') && echo same-settings
docker inspect joplin --format '{{range .Mounts}}{{.Source}} -> {{.Destination}} ({{if .RW}}rw{{else}}ro{{end}}){{"\n"}}{{end}}'
sleep 20; docker logs --tail 20 joplin 2>&1 | grep -av 'Request:'
cat /srv/appdata/joplin-shared/last-sync.json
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
- [ ] No credentials in the logs: `P=$(jq -r '."sync.5.password"' /srv/appdata/joplin-headless/joplin-config.json); docker logs joplin 2>&1 | grep -acF "$P"; unset P` prints 0.

### D. Rollback

Headless Joplin, back to the old container (its DB is the same folder; restore the backup only if the DB is damaged):

```bash
docker rm -f joplin
docker rename joplin-old joplin
docker update --restart unless-stopped joplin
docker start joplin
# Only if the DB is damaged (replace <stamp> with the A3 backup's name):
#   cd /srv/appdata/joplin-headless && docker stop joplin && mv data data.broken && cp -a data.bak-<stamp> data && docker start joplin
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
ssh plex@172.16.5.250 'cp -a /srv/appdata/joplin-dashboard /srv/appdata/joplin-dashboard.bak-$(date +%Y%m%d)'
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
/srv/appdata/deploy/run-joplin-dashboard.sh      # removes and recreates the container from joplin-dashboard:local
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
- [ ] Settings > Dashboard: notebooks and colors still shows your saved colors and visibility; Branding shows your title.
- [ ] A browser that had Orbit saved comes up in Frost, not blank or unstyled.
- [ ] Old `#plan` bookmark opens the Board.
- [ ] Auto-refresh: change a task in Joplin, leave the page open for the interval (300 s by default); it appears without a reload and the scroll, tab and filters stay. With a sheet or Select mode open nothing moves until it is closed. The `fetched` time in the header advances.
- [ ] Write test on the ZZ test note only: mark one task done, then Undo within 4 seconds; the note line matches the original. Then mark a ZZ task done and let it commit; check the note in Joplin.
- [ ] Without the key (private window): READ-ONLY badge, and `curl -i -X POST https://dash.glithero.icu/api/task/due -H 'content-type: application/json' -d '{}'` returns 403.
- [ ] Settings > Calendar: Status Connected, the calendar name, today's events match the Schedule. The link is not in
      the page source or any API answer.
- [ ] `curl -s https://dash.glithero.icu/api/summary` returns the same fields as before: `overdue`, `due_today`, `due_week`, `meetings_today`, `first_meeting`, `summary`.
- [ ] Home Assistant: `sensor.joplin_dashboard_summary` updates (Developer tools > States), and the 7:00 notification text still reads right.
- [ ] `docker logs --tail 50 joplin-dashboard` shows no tracebacks and no `/login?key=` lines.

Phone over Tailscale (Android Chrome), after closing the old tab or clearing site data for the host:

- [ ] Page loads at the Tailscale name or address on port 5050, and at the dash.glithero.icu address if you use it on the phone.
- [ ] Header: title, date, then the Joplin and Sync tiles with refresh, Sync now and settings in one row (360 px too); the four count tiles fit on one row below; Today's four section pills fit with no clipping.
- [ ] Tap the Joplin or Sync tile: the popover lists host and last fetch, server sync time and reason, Lists time and notes written. Green = OK, amber = stale, red = failed, grey Checking… on a fresh load.
- [ ] Bottom nav (Today, Board, Tasks) works; swipe between Board days works.
- [ ] Board: day pills scroll sideways, the first and last pill are not clipped, the active pill is fully in view; week title reads like `Dec 7 – 13`; the filter sheet has Overdue, Show weekend and Later (no Expand week).
- [ ] Card: swipe right = Done, swipe left = Defer sheet, amber Undo appears for 4 seconds; the ⋯ menu works.
- [ ] Tasks > Reassign > Add a person: the input stays above the keyboard.
- [ ] Settings > Appearance opens as a sheet and scrolls.

## 5. Rollback (server), if anything is wrong

```bash
docker tag joplin-dashboard:prev joplin-dashboard:local
/srv/appdata/deploy/run-joplin-dashboard.sh
docker logs --tail 30 joplin-dashboard
```

Data: the new version only adds files to `/data` and never rewrites old keys in `settings.json`, so the old image reads it fine.
If you need to undo a settings change anyway, restore `/srv/appdata/joplin-dashboard.bak-<date>`.
Browsers keep their own prefs; the old version ignores the new ones.

## 6. After the swap

- If it is staying: tag the deployed commit on the laptop (for example `git tag deploy-YYYYMMDD`) so you know what is live.
- Keep `joplin-dashboard:prev` until you have used the new version for a few days, then `docker rmi joplin-dashboard:prev`.
