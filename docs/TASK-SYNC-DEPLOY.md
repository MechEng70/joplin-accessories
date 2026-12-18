# Deploy Task Sync to the media server

Phase 1 of `docs/ROADMAP.md`. **Server layout changed in December 2026: see "Server layout" at the top of `joplin-dashboard/docs/DEPLOY.md` (paths under `/srv/appdata`, run scripts in `/srv/appdata/deploy/`, network `joplin_default`); the paths and `docker run` lines below are the original ones.** **Deployed 2026-12-11** (record: `joplin-dashboard/docs/HANDOFF.md`, "Deploy record
(v2.4.0 + Task Sync on the server, then v2.4.1)"). Jason runs each step after review; Claude Code may run them with
Jason watching and stops before section 7 (starting the loop). Design: `docs/design/TASK-SYNC-SERVER.md`.

Task Sync moves from the laptop (systemd user timer, desktop Joplin) to a container next to headless Joplin, so the
dashboard and Task Sync write through one Joplin database and cannot make conflict copies of each other. The dashboard
gets a new Settings panel, Kanban configuration, that decides which notebooks get the 00 notes.

| What | Where |
|---|---|
| Source of truth | Laptop: `~/Documents/git/joplin-accessories` (`joplin-task-sync/`, `joplin_common/`) |
| Code on the server | `/home/plex/apps/joplin-accessories/` on 172.16.5.250 (user `plex`), the same mirror the dashboard builds from |
| Container | `joplin-task-sync`, image `joplin-task-sync:local`, Docker network `joplin`, no ports |
| Secrets (env file) | `/srv/appdata/deploy/joplin-task-sync.env` (server only): `JOPLIN_TOKEN`, the headless Joplin token |
| State, config, logs (`/data`) | `/srv/appdata/joplin-task-sync/` (owner uid 10001, mode 700) |
| Shared folder (`/shared`) | `/srv/appdata/joplin-shared` (already there for Sync now): `task-sync-views.json`, `task-sync-status.json` |
| Laptop copy (rollback) | `~/Applications/MeetingGui/joplin_task_sync.py`, data in `~/.local/share/joplin-task-sync/` |

## Environment variables

The image sets every default; the env file only holds the token. Nothing else is hidden in the env file.

| Variable | Image default | What it does |
|---|---|---|
| `JOPLIN_TOKEN` | (required, env file) | Headless Joplin API token. Secret. Same value as the dashboard's. |
| `JOPLIN_URL` | `http://joplin:80` | Joplin API on the `joplin` network. |
| `TASK_SYNC_DATA` | `/data` | `state.json`, `config.json`, `sync.log`, `conflicts.log`, `backups/`. |
| `TASK_SYNC_VIEWS_FILE` | `/shared/task-sync-views.json` | Which notebooks get the 00 notes. Written by the dashboard panel; built from `config.json` on the first real pass if missing. |
| `TASK_SYNC_STATUS_FILE` | `/shared/task-sync-status.json` | Last pass: times, ok, error, counts. The dashboard panel shows it. |
| `TASK_SYNC_SETTINGS_FILE` | `/shared/tasksync-settings.json` | Timing, re-read every 5 s (v2.5.0): `interval_minutes` (1 to 60, default 5), `nudge_enabled` (default true), `min_gap_seconds` (10 to 600, default 30); read every pass (T40): `quiet_minutes` (0 to 120, default 10, 0 = off), no source-note write to a note edited sooner. Written by Settings > Task lists. Missing or invalid values use the defaults and are logged. |
| `TASK_SYNC_TRIGGER_FILE` | `/shared/tasksync-now` | Existence = run a pass now (after `min_gap_seconds`). The dashboard writes it after every task write; the headless sync loop writes it after a sync that fetched remote items or a Sync now. |
| `TASK_SYNC_LAST_FILE` | `/shared/last-tasksync.json` | After every pass: `finished_at`, `reason` (timer, nudge, manual), `notes_written`, `ok`, `error`. |
| `TASK_SYNC_SYNC_TRIGGER_FILE` | `/shared/sync-now` | Task Sync writes `tasksync` here after a pass that wrote notes, so headless Joplin uploads them. |
| `TASK_SYNC_INTERVAL` | (removed in v2.5.0) | Ignored; a warning is logged if it is set. Use `interval_minutes`. |
| `TZ` | `America/New_York` | Log times and "today" on the boards. |

## What changes for Jason

- Tracking covers every notebook except Trash. `excluded_notebooks` (the GTK GUI) no longer limits it: tasks in
  Personal get tid markers on the first pass. The first pass sweeps every note once (it takes longer than usual).
- The 00 notes follow the views config. With no views file the first real pass builds one from `config.json`: every
  root not in `excluded_notebooks` gets all three views with Include sub-notebooks on. That reproduces today's notes;
  the GTK GUI is not used any more (change views in the dashboard: Settings > Joplin: 00 notes (Kanban), "Kanban configuration" before v2.4.2).
- Due dates with a comma (`due: May 14, 2026`) are read whole: those cards move out of No Due Date on the weekly
  board and show the full date on the kanban board.
- Kanban owner columns split on `&`, `+`, `/`, commas and " and ", like the dashboard: a card for
  `Owner: Jason & Katie` shows in both columns.
- Roll-up copies (a task shown in a notebook above its home) end with `(from <home>)`. Edit text, owner and due in
  the home list or boards; an edit in a roll-up copy is not applied, goes to `conflicts.log` and the copy is rebuilt.
  Ticking a task done works in any copy.

## 0. Before you start (laptop)

```bash
cd ~/Documents/git/joplin-accessories
git status                 # clean, on the commit you reviewed
./check.sh                 # ends with "=== all repo checks passed"
COMMIT=$(git rev-parse --short HEAD); echo "$COMMIT"
```

Deploy the dashboard first (its v2.4.0 adds the Kanban configuration panel and builds from the same mirror):
`joplin-dashboard/docs/DEPLOY.md`, steps 0 to 4, with the v2.4.0 notes there. Until Task Sync's first real pass the
panel says "Task Sync has not written its configuration yet" and saving is off. That is expected.

If the dashboard deploy was skipped, run its step 1 (rsync of the mirror) now: Task Sync builds from the same folder.

## 1. Back up the headless Joplin database (server)

Stop the container first so the SQLite copy is consistent. The dashboard shows "not connected" for those seconds.
Task Sync stops before `joplin` and starts after it is healthy: never stop `joplin` under a running pass (see
"Backup order" in `joplin-dashboard/docs/DEPLOY.md`; before T34 that closed tasks).

```bash
ssh plex@172.16.5.250
docker stop -t 120 joplin-task-sync                         # if it runs; lets a pass finish
docker inspect -f '{{.State.Status}}' joplin-task-sync      # exited (or "No such object" on a first deploy)
docker stop joplin
cp -a /srv/appdata/joplin-headless/data /srv/appdata/joplin-headless/data.bak-$(date +%Y%m%d-%H%M%S)
docker start joplin
docker inspect -f '{{.State.Health.Status}}' joplin         # repeat until healthy
docker start joplin-task-sync                               # if it was running
ls -la /srv/appdata/joplin-headless/ | grep data.bak
```

## 2. Stop the laptop timer (cutover; laptop)

Only on the day of the cutover, after review. The laptop and the server must never both run. Let a running pass finish
first: the timer fires on the quarter hour and a pass takes well under a minute.

```bash
systemctl --user list-timers joplin-task-sync.timer        # note the next run
systemctl --user disable --now joplin-task-sync.timer
systemctl --user is-active joplin-task-sync.service        # "inactive" (no pass running)
tail -3 ~/.local/share/joplin-task-sync/sync.log           # last line "State saved."
```

## 3. Data folder and env file (server)

The container runs as uid 10001 (like the dashboard), so its data folder belongs to 10001. These need sudo: Jason runs
them.

```bash
sudo install -d -m 700 -o 10001 -g 10001 /srv/appdata/joplin-task-sync
ls -ld /srv/appdata/joplin-shared        # drwxrws--- plex 10001 (from the Sync now deploy)
```

Env file: copy the token line from the dashboard's env file without printing it.

```bash
umask 077
grep '^JOPLIN_TOKEN=' /srv/appdata/deploy/joplin-dashboard.env > /srv/appdata/deploy/joplin-task-sync.env
chmod 600 /srv/appdata/deploy/joplin-task-sync.env
grep -c '^JOPLIN_TOKEN=.' /srv/appdata/deploy/joplin-task-sync.env      # 1
```

## 4. Copy state.json and config.json to `/data` (laptop, then server)

After step 2, so the copy is the laptop's last state. The server's first pass must see a `state.json` with
`base_version`, or it runs the base migration again (harmless, but it writes no source note that pass).

```bash
# laptop
jq '.base_version, (.tasks | length)' ~/.local/share/joplin-task-sync/state.json     # 1 and a task count
scp ~/.local/share/joplin-task-sync/state.json ~/.local/share/joplin-task-sync/config.json \
    ~/.local/share/joplin-task-sync/conflicts.log plex@172.16.5.250:/tmp/
# server (sudo: Jason)
cd /tmp && sudo install -m 600 -o 10001 -g 10001 state.json config.json conflicts.log /srv/appdata/joplin-task-sync/
rm /tmp/state.json /tmp/config.json /tmp/conflicts.log
sudo ls -la /srv/appdata/joplin-task-sync/
```

`state.json` holds note ids and task text, no secrets. Do not copy `backups/` or `sync.log`.

## 5. Copy the code (laptop)

Same command as the dashboard's DEPLOY.md step 1: git-tracked files only, dry run first. Skip if the dashboard
deploy just ran it from the same commit.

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

Read the list: `joplin-task-sync/` must show code, `Dockerfile`, tests, `check.sh`, `install.sh` and the
`joplin_common` symlink; nothing named `state.json`, `config.json`, `.env`, `*.log` or `systemctl timers.txt` (untracked).
Then run it without `-n`.

## 6. Build, then a dry run (server)

```bash
docker build -t joplin-task-sync:local -f /home/plex/apps/joplin-accessories/joplin-task-sync/Dockerfile \
  /home/plex/apps/joplin-accessories
docker run --rm --entrypoint python joplin-task-sync:local -c "import joplin_task_sync, joplin_common.views" && echo import-ok
docker run --rm --network joplin_default \
  --env-file /srv/appdata/deploy/joplin-task-sync.env \
  -v /srv/appdata/joplin-task-sync:/data \
  -v /srv/appdata/joplin-shared:/shared \
  joplin-task-sync:local python joplin_task_sync.py --once --dry-run > ~/task-sync-dryrun-$(date +%Y%m%d-%H%M).txt 2>&1
less ~/task-sync-dryrun-*.txt
```

The dry run writes nothing to Joplin, `state.json`, `conflicts.log`, the views file or the status file (it does log to
`/data/sync.log`). What to expect in the plan:

- `No views config at /shared/task-sync-views.json: built one from config.json` and `Full sweep`.
- `Source notes to write`: mostly `<!-- tid:... -->` markers added to task lines in notebooks that were excluded
  (Personal), each line otherwise unchanged. Any other source change (text, owner, due) means a list edit made on the
  laptop since its last pass; read it.
- `Generated notes to write`: kanban and weekly boards where a comma date or a shared owner now reads differently
  (see "What changes"), and the task lists' date in section headings. No new notes in sub-notebooks.
- `Generated notes to delete`: 0, unless a root excluded in `config.json` still has 00 notes (then exactly those).
- `Conflicts to log`: 0.

Stop and ask if anything else shows up.

## 7. Start the loop (server)

```bash
docker run -d --name joplin-task-sync \
  --restart unless-stopped \
  --network joplin_default \
  --stop-timeout 120 \
  --env-file /srv/appdata/deploy/joplin-task-sync.env \
  -v /srv/appdata/joplin-task-sync:/data \
  -v /srv/appdata/joplin-shared:/shared \
  joplin-task-sync:local
docker logs -f joplin-task-sync        # Ctrl+C after "Sync complete." and "State saved."
```

`--stop-timeout 120`: `docker stop` lets the running pass finish before the container exits.

## 8. Watch one full cycle

- [ ] First pass: `Full sweep`, `Wrote the views config to /shared/task-sync-views.json`, `Sync complete.`, no traceback.
- [ ] `docker exec joplin-task-sync cat /shared/task-sync-status.json` shows `"ok": true` and a `finished_at` from the
      last few minutes (the file is 0640, uid 10001: read it through the container).
- [ ] 15 minutes later a second pass, with `Sweep: N notes` (only changed notes) and few or no writes.
- [ ] Joplin (desktop, after it syncs): one notebook's `00 - Task List` shows the same open tasks as the dashboard's
      Tasks tab grouped by that notebook; the kanban and weekly boards open in YesYouKan.
- [ ] A Personal note's task lines have tid markers; Personal has no 00 notes.
- [ ] Dashboard Settings > Kanban configuration: every root except Personal ticked with all four boxes, "Task Sync
      last ran HH:MM". Then the ZZ test: tick Task List on one sub-notebook (for example ZZ Test / Sub, create it if
      needed), Save, wait for the next pass: that sub-notebook gets a `00 - Task List`, its tasks show there as home and
      in the root list with `(from Sub)`. Untick it, Save, next pass: the note is deleted and the root list shows them
      without the suffix. A deleted 00 note counts as gone for good: it goes to the Joplin trash, and emptying the
      trash on any client deletes it everywhere.
- [ ] ZZ test note: edit a task's text in its home list: written to the source. Edit it in a roll-up copy: not
      written, `docker exec joplin-task-sync tail -1 /data/conflicts.log` names the copy and home notebooks, and the
      copy is back to the source text.
- [ ] `docker ps --filter name=joplin-task-sync` reads healthy after the first pass (the start period is 30 minutes).
- [ ] No token in the logs: `docker logs joplin-task-sync 2>&1 | grep -ciE 'token|password|authorization'` and
      `docker exec joplin-task-sync grep -ciE 'token=|password' /data/sync.log` both print 0. Grep for the key
      names, never load the token into a shell variable to search for it.

Done when (ROADMAP): the lists update with the laptop asleep, the dashboard and the lists show the same tasks, and a
week goes by with no new conflict copies.

## 9. Rollback

```bash
# server
docker stop joplin-task-sync && docker update --restart no joplin-task-sync
```

Before re-enabling the laptop timer, put this commit's code on the laptop. The old laptop copy has the comma bug: it
would read a server-built card `**Due:** May 14, 2026` as an edit and write `due: May 14, 2026, 2026` into the source.

```bash
# laptop, from the repo on the deployed commit
cp joplin-task-sync/joplin_task_sync.py ~/Applications/MeetingGui/
rm -rf ~/Applications/MeetingGui/joplin_common && mkdir ~/Applications/MeetingGui/joplin_common
cp joplin_common/*.py ~/Applications/MeetingGui/joplin_common/
```

Bring the server's state and views back so bases and routing are current (sudo on the server: Jason):

```bash
ssh plex@172.16.5.250 'sudo cat /srv/appdata/joplin-task-sync/state.json' > ~/.local/share/joplin-task-sync/state.json
ssh plex@172.16.5.250 'sudo cat /srv/appdata/joplin-shared/task-sync-views.json' > ~/.local/share/joplin-task-sync/task-sync-views.json
chmod 600 ~/.local/share/joplin-task-sync/state.json ~/.local/share/joplin-task-sync/task-sync-views.json
python3 ~/Applications/MeetingGui/joplin_task_sync.py --once --dry-run | less      # read it
systemctl --user enable --now joplin-task-sync.timer
```

On the laptop the views file sits next to `state.json`; the dashboard panel no longer reaches it, so edit it by hand
until the server is back. If the database is damaged, restore the step 1 backup as in the dashboard DEPLOY.md
"Server sync" rollback (stop `joplin`, move `data` aside, copy `data.bak-<stamp>` back, start `joplin`).

## 10. After a good week

- Record the deploy in `joplin-dashboard/docs/HANDOFF.md` (commit, image ids, times) with cleanup dates.
- Cleanup (two weeks): `data.bak-<stamp>` from step 1; the laptop timer and service units
  (`systemctl --user disable joplin-task-sync.timer` is already done; remove the unit files when sure); the old
  `/home/plex/apps/JoplinDashboard` folder (unused since the dashboard builds from the mirror).
