# Dash Redesign: Build Locally, Then Move to the Media Server

**Goal.** Rebuild the Joplin dashboard to match the mockup ("Dash Redesign Mockup" artifact, saved as `docs/redesign-mockup.html`). Build and test it on the laptop against desktop Joplin first, then deploy it to the media server behind `dash.glithero.icu`.

**Where things live**

| What | Where |
|---|---|
| Source (master copy) | Laptop: `~/Documents/git/joplin-accessories/joplin-dashboard` |
| Server copy of the code | `/home/plex/apps/JoplinDashboard` on 172.16.5.250 |
| Server secrets | `/home/plex/media/configs/joplin-dashboard.env` |
| Server settings | `/home/plex/media/configs/joplin-dashboard/` (mounted at `/data`) |
| Containers | `joplin` (headless Joplin), `joplin-dashboard`, both on Docker network `joplin` |
| Depends on the dashboard | Home Assistant `sensor.joplin_dashboard_summary` reads `/api/summary` |

---

## Step 0: Prep (laptop, 5 minutes)

```bash
cd ~/Documents/git/joplin-accessories/joplin-dashboard
git status                       # commit or stash anything pending
git checkout -b redesign
mkdir -p docs
cp ~/Downloads/index.html docs/redesign-mockup.html   # the mockup file from the chat
```

Leave the server dashboard running. Nothing in Steps 1 and 2 touches it.

---

## Step 1: Build with Claude Code (laptop)

```bash
cd ~/Documents/git/joplin-accessories/joplin-dashboard
claude
```

Paste this as the first message:

```
Rebuild this dashboard's frontend to match docs/redesign-mockup.html (open it
in a browser; it is a clickable mockup with sample data). Keep the Python
backend. Read the codebase first and give me a short plan before changing code.

KEEP (do not break):
- Env config (JOPLIN_URL, JOPLIN_TOKEN, GCAL_ICAL_URL, TZ, DASHBOARD_KEY,
  SETTINGS_FILE, BIND_HOST, PORT) and laptop-safe defaults.
- DASHBOARD_KEY cookie auth on every write endpoint; READ-ONLY badge otherwise.
- SQLITE_BUSY retry on Joplin reads and writes.
- GET /api/summary with the SAME JSON shape. Home Assistant depends on it.
- Task source: checkbox lines parsed from note bodies, excluding the notes
  Joplin Task Sync generates (00 - Task List, 00 - Weekly Board, 00 - Kanban Board).

VIEWS (tab order Today, Board, Plan; open on Today):
1. Today: agenda of today's calendar events (hanging times) plus today's tasks;
   stats: due today, overdue, done today.
2. Board: time-bucket columns Overdue, Today, Tomorrow, This week, Later,
   No date. Column headers carry the dates (Today = "Sun, Dec 6", This week =
   "Dec 8 – 12", Later = "From Dec 13"). Cards in Today/Tomorrow show no date.
   Drag between columns sets the due date. "Move all to tomorrow" on Overdue.
3. Plan: Backlog (overdue + no date) plus 7 day columns Mon to Sun. Controls on
   the LEFT in this order: [‹] [This week] [›], then "Week of ..." label, then
   "Jump to" date picker on the right. Drag onto a day sets that date; drop on
   Backlog clears it. No week-strip row.

CARD ACTIONS: check circle = done; +1 day; Mon; Defer… menu (+1 day, +2 days,
next Monday, 1st of next month, Someday/no date, date picker). After every
change, show a round amber (#d9822b) undo-icon button (no text) fixed in the bottom-right
corner for 4 seconds; tapping it performs the inverse write. It must not
cover the cards or the Defer menu.

FILTERS:
- Desktop: owner chips (Jason first, then others by count, then Everyone),
  and notebook chips with color dots. Default: Jason.
- Owner rule: any owner containing "Jason" (e.g. "Jason & Eduardo") counts as Jason.
- Phone (<700px): replace chips with two dropdowns in one row: owner (left),
  notebook (right).

PHONE LAYOUT (<700px), as in the mockup:
- Compact header, full-width tab bar.
- Board shows ONE bucket at a time, picked from a pill row with counts.
- Plan is day by day: pill row Backlog, Mon 7 ... Sun 13 with counts; ‹ › step
  a week. Card actions always visible. No drag needed on the phone.
- Board always opens on the Today bucket; Plan always opens on today's date.
- Swipe (horizontal, >60px, quick): on Today, swipe left goes to Board.
  On Board, swipe moves bucket to bucket; swiping right past Overdue goes
  back to Today. On Plan, swipe moves day to day (Backlog, Mon...Sun);
  past Sunday it rolls to next week's Monday. Plan is reached by its tab only.
  Ignore swipes that start on the pill rows, filters or menus, or during a drag.
- The pill rows keep the selected pill centered (smooth scroll), so the next
  day or bucket is always visible; they never jump back to the start on re-render.

WRITE-BACK TO JOPLIN (the important part):
- Task format: "- [ ] text (Owner: Name, due: YYYY-MM-DD) <!-- tid:xxxxxx -->".
- Identify a task by its tid marker; if none, by note id + exact line text.
- Before writing, re-read the note and confirm the line still matches; if not,
  return 409 and the UI reloads with a "changed in Joplin, refreshed" toast.
- Existing notes vary: "Due:" or "due:", and dates like 2026-05-14, 5/14/2026,
  "May 14, 2026", or free text ("before next meeting", "not specified").
  Parse all date forms when reading. Free-text dues count as No date and
  show the original text on the card.
- Set due: replace whatever follows "due:"/"Due:" inside the parentheses with
  "due: YYYY-MM-DD" (lowercase, ISO); add it if missing. Writing normalizes the
  format; reading never rewrites a line by itself.
- memory/project_task_architecture.md is OUT OF DATE (it says to read
  state.json). Tasks now come from note bodies via the API. Update that file.
  Clear due: remove ", due: ..." and keep Owner. Done: "- [ ]" to "- [x]".
- Change only that one line; never rewrite the rest of the note.
- Delayed commit: done/defer/drag update the UI at once but are held in a
  pending queue for the undo window (4 s). Undo cancels the pending change
  (nothing is written). When the window closes, the write goes to Joplin.
  Flush the queue immediately on visibilitychange/pagehide (navigator.sendBeacon)
  so closing the tab never loses a change. A second change to the same task
  inside the window replaces the first.
- Add POST /api/task/due {id, due|null}; reuse /api/task/complete.

HEADER AND SETTINGS (keep every function the current dashboard has):
- Header: title, today's date with due/overdue counts, connection line
  ("● Connected · joplin:80 · fetched HH:MM", plus a READ-ONLY tag when not
  logged in), and two icon buttons: Refresh (circular arrows, spins while
  reloading; bypasses the server's notes cache and re-reads Joplin, and the
  "fetched" time shows when the data was actually read) and Settings (gear).
- Settings panel (gear): text size A− / Reset / A+ (80% to 130%, applied to
  the content, not the header), Hide completed tasks toggle, Theme
  Auto/Light/Dark, Joplin connection status, edit access (logged in or
  read-only), calendar feed status, and the existing notebook color settings
  (settings.json). Per-device choices (text size, theme, hide done) go in
  localStorage; notebook colors stay server-side in settings.json.
- Phone text a step smaller than desktop by default (task text 14px).
- "Notebook colors > Edit" opens the existing notebook settings (show/hide each
  notebook, pick its color) and saves to settings.json. On the phone it opens
  as a full-screen sheet with a Done button; on desktop as a dialog. (The
  mockup's Edit button is a placeholder that does nothing.)

ALSO:
- Switching tabs or filters must never scroll the page. Route tabs with
  history.replaceState, and never give an element an id equal to a tab name
  (the mockup had this bug: #board scrolled to the board div).
- Render or strip markdown (**bold**) in task titles.
- Colors and fonts from medtechcto.com, as in the mockup (navy #0f2a43,
  teal #0c7b7b, amber #d9822b, red #b3271e, Inter, JetBrains Mono for numbers).
  Light and dark mode.
- Frontend in plain JS + SortableJS 1.15.x served from the app (vendored,
  not a CDN), so it works with no internet.
- Tests: due-date line rewrite (set, change, clear, missing), tid matching,
  409 on changed line, owner rule, bucket boundaries in America/New_York.

Work in small commits. Tell me when it runs locally and what to click to test.
```

Answer its questions; it will plan, then build in stages.

---

## Step 2: Test on the laptop

Run it from the repo folder (not the old `~/Applications` copy), then open `http://localhost:5050`:

```bash
cd ~/Documents/git/joplin-accessories/joplin-dashboard
python3 joplin_dashboard.py      # reads .env in this folder; Ctrl+C to stop
```

**Writes from the laptop hit your real notes in desktop Joplin.** Before testing writes, create a throwaway note, `ZZ Dashboard test`, with three tasks:

```
- [ ] Test A (Owner: Jason, due: 2026-12-07)
- [ ] Test B (Owner: Jason, due: 2026-12-20)
- [ ] Test C (Owner: Jason)
```

Then work through this checklist:

- [ ] Opens on Today; agenda shows real meetings; stats look right
- [ ] Board: drag Test A to Later; the note's line now shows a later date
- [ ] Undo puts it back; the note matches the original
- [ ] Defer… > Someday on Test B removes `due:` and keeps `Owner: Jason`
- [ ] Check circle on Test C turns `- [ ]` into `- [x]`
- [ ] Edit Test A in Joplin, then drag it in the dashboard without refreshing: you get the "changed in Joplin" toast, not an overwrite
- [ ] Plan: ‹ › stay put while the label changes; Jump to works; drag to a day sets that date
- [ ] Owner chips: Jason default; "Jason & Eduardo" tasks count as Jason; Everyone shows all
- [ ] `curl -s localhost:5050/api/summary` returns the same fields as before
- [ ] Phone layout: Chrome DevTools (F12, Ctrl+Shift+M, 390px wide) shows dropdown filters, one bucket at a time, day-by-day Plan
- [ ] Dark mode reads well
- [ ] No write works without the key: `curl -i -X POST localhost:5050/api/task/due` with DASHBOARD_KEY set returns 403

When everything passes, delete the test note and commit:

```bash
git add -A && git commit -m "Dashboard redesign: Today/Board/Plan, write-back, mobile"
```

---

## Step 3: Deploy to the media server

**On the server first: keep the current image for rollback.**

```bash
docker tag joplin-dashboard:local joplin-dashboard:prev
```

**Laptop: copy the code.**

```bash
rsync -av --delete \
  --exclude .env --exclude .git --exclude __pycache__ \
  --exclude .venv --exclude venv --exclude settings.json \
  ~/Documents/git/joplin-accessories/joplin-dashboard/ \
  plex@172.16.5.250:/home/plex/apps/JoplinDashboard/
```

**Server: build and swap.**

```bash
docker build -t joplin-dashboard:local /home/plex/apps/JoplinDashboard
docker rm -f joplin-dashboard
docker run -d --name joplin-dashboard \
  --restart unless-stopped \
  --network joplin \
  --env-file /home/plex/media/configs/joplin-dashboard.env \
  -v /home/plex/media/configs/joplin-dashboard:/data \
  -p 5050:5050 \
  joplin-dashboard:local
docker logs --tail 30 joplin-dashboard
```

**Verify.**

- [ ] `https://dash.glithero.icu` loads (allow a few seconds) on laptop and phone
- [ ] Still logged in (no READ-ONLY badge); if not, open `/login?key=<key>` again
- [ ] Mark one real task done on the phone; within ~10 minutes it shows checked in desktop Joplin
- [ ] In Home Assistant, `sensor.joplin_dashboard_summary` still updates (Tools > States)

**Rollback, if anything is wrong.**

```bash
docker rm -f joplin-dashboard
docker run -d --name joplin-dashboard --restart unless-stopped --network joplin \
  --env-file /home/plex/media/configs/joplin-dashboard.env \
  -v /home/plex/media/configs/joplin-dashboard:/data -p 5050:5050 \
  joplin-dashboard:prev
```

---

## Step 4 (later): Move Joplin Task Sync onto the server

Why: Joplin conflicts happen when the same note changes in two places before they sync. Today the laptop's Task Sync and the server dashboard both write notes, through two different Joplin clients. Running Task Sync on the server, against the same headless Joplin the dashboard uses, makes them one client sharing one database, so they can't conflict with each other. It also runs when the laptop is off.

Claude Code prompt (in `~/Documents/git/joplin-accessories` (the Task Sync folder)):

```
Package joplin_task_sync.py to run headless in Docker on my media server:
- Read JOPLIN_URL/JOPLIN_TOKEN from env (server: http://joplin:80 on the
  "joplin" Docker network); state/config/log under /data (bind mount).
- Loop every 15 min inside the container (no systemd), with the same
  SQLITE_BUSY retry as the dashboard.
- Confirm and test the conflict rule: when a source note's checkbox or due
  date changed since the last run, the SOURCE wins and the generated lists are
  rebuilt from it. Generated notes never write back over a newer source edit.
- No GTK in the container. Give me the docker build/run commands.
```

Then stop the laptop timer so only one copy runs:

```bash
systemctl --user disable --now joplin-task-sync.timer
```

Copy `~/.local/share/joplin-task-sync/state.json` and `config.json` into the container's `/data` before its first run, so it doesn't rebuild everything from scratch.

---

## Things that will bite you

- **Sync lag.** A change on the phone reaches desktop Joplin in up to ~10 minutes (server sync 5 min, plus desktop sync). Task Sync's per-notebook lists catch up on their 15-minute timer.
- **Editing the same note in two places.** A drag on the phone while the note is open on the laptop can produce a Joplin conflict copy. The 409 check prevents silent overwrites, not sync conflicts.
- **Browser cache.** If the phone shows the old layout after deploy, hard-refresh or close and reopen the tab.
- **The `/api/summary` contract.** If Claude Code changes its fields, the 7:00 Home Assistant notification breaks quietly.
