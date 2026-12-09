# Deploy to the media server

Follows Step 3 of `docs/dash-redesign-runbook.md`. **Nothing here has been run for the redesign yet.** Jason runs each step
after review. The live site is `https://dash.glithero.icu` (container `joplin-dashboard`, port 5050, Docker network `joplin`).

| What | Where |
|---|---|
| Source of truth | Laptop: `~/Documents/git/joplin-accessories/joplin-dashboard` (branch `redesign`, merged to `main` first) |
| Code on the server | `/home/plex/apps/JoplinDashboard` on 172.16.5.250 (user `plex`) |
| Secrets (env file) | `/home/plex/media/configs/joplin-dashboard.env` (server only, never in the repo or the rsync) |
| Settings and data (`/data`) | `/home/plex/media/configs/joplin-dashboard/` |
| Depends on the dashboard | Home Assistant `sensor.joplin_dashboard_summary` reads `/api/summary` |

## What changed since the running version

- New Python modules the app imports: `themes.py`, `branding.py`, `owner_merge.py`, `owner_bulk.py`. The Dockerfile now copies them. An image built from the old Dockerfile would crash on start.
- New static files: `static/themes/*.json` (Frost, Aurora, Brand Light, Brand Dark), `static/theme.js`, `static/fonts/` (Inter, JetBrains Mono), `static/vendor/Sortable.min.js`. `COPY static ./static` covers all of them. Orbit and Cormorant are gone and nothing references them (a test checks).
- New files the app writes into `/data` on its own: `owner_changes.jsonl`, `done_snapshot.json`, `themes/` (uploaded backgrounds), `branding/` (logo). `/data` is the mounted folder, so they persist.
- The existing `settings.json` keeps working as is (tested with a pre-redesign copy). Per-device prefs in each browser migrate on first load: Orbit becomes Frost, old Plan toggles map to Board.
- No new environment variables are required. The env file stays as it is.

## 0. Before you start (laptop)

```bash
cd ~/Documents/git/joplin-accessories/joplin-dashboard
git status                 # clean, on the commit you reviewed
./check.sh                 # must end with "all checks passed"
```

Back up the live settings first (server):

```bash
ssh plex@172.16.5.250 'cp -a /home/plex/media/configs/joplin-dashboard /home/plex/media/configs/joplin-dashboard.bak-$(date +%Y%m%d)'
```

## 1. Copy the code (laptop)

Send only git-tracked files, minus things the server does not need. rsync ignores `--exclude` for names listed by `--files-from`, so the filter is the `grep -v` on the list; the `--exclude` options are kept as a harmless second guard, in case a local data file is ever tracked by mistake
(the laptop folder holds `settings.json*`, `owner_changes.jsonl`, `done_snapshot.json`, `dashboard.log`, all git-ignored real data).
Run from the `joplin-dashboard` folder on the commit you tagged. Dry run first and read the file list:

```bash
cd ~/Documents/git/joplin-accessories/joplin-dashboard
rsync -avn --files-from=<(git ls-files | grep -vE '^(docs|jstests|memory|scratchpad)/|^\.gitignore$|^\.env|settings\.json|owner_changes\.jsonl|done_snapshot\.json|dashboard\.log') \
  --exclude '.env' --exclude '.env.*' --exclude '.git' --exclude '.gitignore' \
  --exclude '__pycache__' --exclude '.venv' --exclude 'venv' \
  --exclude 'settings.json*' --exclude 'owner_changes.jsonl' --exclude 'done_snapshot.json*' \
  --exclude 'dashboard.log' --exclude 'memory' --exclude 'docs' --exclude 'jstests' \
  --exclude 'scratchpad' --exclude '.pytest_cache' \
  ./ plex@172.16.5.250:/home/plex/apps/JoplinDashboard/
```

The list must show only code, `Dockerfile`, `.dockerignore`, `README.md`, `requirements.txt`, `check.sh`, `launch_dashboard.sh`, the mockup and `static/`.
It must not show `.env`, `settings.json*`, `owner_changes.jsonl`, `done_snapshot.json` or any `.jsonl`. If it does, stop. Then run it for real: the same command without `-n`.

`--files-from` cannot be combined with `--delete` (rsync ignores it), so files removed from the repo stay on the server. The image only
copies named modules and `static/`, so a stale `.py` is harmless; remove stale files in `static/` by hand if the dry run of
`ssh plex@172.16.5.250 'ls -R /home/plex/apps/JoplinDashboard/static'` shows files that are not in `git ls-files static`.

## 2. Keep the current image for rollback (server)

```bash
docker tag joplin-dashboard:local joplin-dashboard:prev
docker images joplin-dashboard      # both :local and :prev listed, same ID
```

Skip nothing here. Rollback depends on `:prev`.

## 3. Build and swap (server)

```bash
docker build -t joplin-dashboard:local /home/plex/apps/JoplinDashboard
docker run --rm --entrypoint python joplin-dashboard:local -c "import joplin_dashboard" && echo import-ok   # stop here if this fails
docker rm -f joplin-dashboard
docker run -d --name joplin-dashboard \
  --restart unless-stopped \
  --network joplin \
  --env-file /home/plex/media/configs/joplin-dashboard.env \
  -v /home/plex/media/configs/joplin-dashboard:/data \
  -p 5050:5050 \
  joplin-dashboard:local
docker logs --tail 30 joplin-dashboard
docker ps --filter name=joplin-dashboard --format '{{.Status}}'     # "healthy" after about a minute
```

The container is down between `docker rm` and `docker run` (a few seconds).

## 4. Smoke tests on `https://dash.glithero.icu`

Laptop browser, hard refresh (Ctrl+Shift+R) first:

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
  -v /home/plex/media/configs/joplin-dashboard:/data -p 5050:5050 \
  joplin-dashboard:prev
docker logs --tail 30 joplin-dashboard
```

Data: the new version only adds files to `/data` and never rewrites old keys in `settings.json`, so the old image reads it fine.
If you need to undo a settings change anyway, restore `/home/plex/media/configs/joplin-dashboard.bak-<date>`.
Browsers keep their own prefs; the old version ignores the new ones.

## 6. After the swap

- If it is staying: tag the deployed commit on the laptop (for example `git tag deploy-YYYYMMDD`) so you know what is live.
- Keep `joplin-dashboard:prev` until you have used the new version for a few days, then `docker rmi joplin-dashboard:prev`.
