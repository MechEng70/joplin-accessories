# Handoff

Branch `redesign`. `./check.sh` is green (Python unittest 241 tests, 132 node tests incl. a headless-Chrome overflow test, no-hard-coded-colors grep, Semgrep). Task detail lives in `docs/design/{TECH-DESIGN,TASKS,WBS}.md`.

## What each round added

- **T1-T10 (round 1):** pure task-line parse and rewrite (`task_parser`, `task_edit`), write-back endpoints with 409 checks, new Today/Board/Plan frontend, settings, notebook colors, 4 s undo queue, swipe on phone.
- **T11-T14 (themes):** design tokens as CSS variables, theme JSON files (`static/themes`, custom ones in `<settings dir>/themes`), strict validation in `themes.py`, contrast checks, Brand Light/Dark, Frost and Aurora (glass, replaced Orbit), glass on bar/menu/sidebar only, Appearance sheet (accent, density, background image/gradient, branding), optional left sidebar on wide screens.
- **Board/Plan fixes:** one Board column per remaining day, weekend rule, Later/No date toggle, pinned Overdue, Plan backlog sections.
- **T15-T16 (owners):** one shared task filter for chips and every view, shared owner ("Jason & Katie") counts under and appears under each named person, whole-word "and" split, read-time alias map (`owner_aliases`), `hidden_owners` (chips only), chip order, person header line.
- **T17 (+ follow-up):** Assign... on Unassigned, Reassign... on owned tasks (shared owner asks which name to replace, or Add a person), single write with undo and 409, bulk "Assign all shown to..." (plan/apply, one note at a time, `owner_changes.jsonl`), Select mode (multi-select, Assign/Reassign/Defer/Done on the selection, one undo for a batch).
- **T18:** Open in Joplin. Desktop `joplin://x-callback-url/openNote?id=<id>` on title and arrow; phone read-only note sheet from `GET /api/note/<id>` with the task line marked and Copy Joplin link.
- **T19:** People tab (person > notebook, Unassigned first, shared owners under each person, Jason-only tasks excluded, hidden owners skipped, phone accordion).
- **T20 (+ review fixes):** Settings > People sheet with two tabs. **Merge:** tick 2+ names (chips with counts), "Merge N names..." opens a dialog (final name = radio over the ticked names, preselects the longest, or Other; scope All notebooks or Only in: notebooks, default = current notebook filter), Preview groups by notebook with a checkbox per note (untick to leave out) and a live "N open + M done tasks in K notes" count, one note at a time, 409 skips, `owner_changes.jsonl` log, Undo last merge. **Hide:** `hidden_owners` toggles with search. Endpoints: `/api/owners/merge/plan` (`from`, `to`, optional `notebooks`), shared `/api/owners/apply`, `/api/owners/last-merge`, `/api/owners/undo` (one note per call). `owner_merge.py` is the pure part.
- **Name lists** (Merge, Hide, owner picker): A-Z by default or Most tasks (per device), A-Z jump bar (empty letters dimmed, right edge), search, every name shows `open · total`. `/api/data` now has `owner_stats` (all tasks incl. done) for the totals.
- **Result panel:** after assign-all, merge and undo the confirm sheet stays open through progress and shows "Merged/Restored N of M. Skipped K (...)" with each skipped line and an Open in Joplin link. Before, the sheet closed on Confirm so the result was never seen.
- **Near-duplicate names:** typing a new name in the picker (Assign, Reassign, Add a person) that looks like an owner (case/spacing, same first name, one contains the other, small typo) shows "X looks like Y (n tasks)": Use Y, Use X anyway, Merge... (opens the merge dialog with both ticked, scope = current notebook). Never merges by itself (`Logic.similarOwners`).
- **Review round 3:**
  - **Picker bugs:** the Reassign "which name?" sheet lists the names ON that task (so a task owned by Jason & Katie Pitz offers those two plus Add a person, not Katie): that was by design, not a folding bug. Picker lists now come from the server's per-notebook owner stats (`owner_stats_nb`, done tasks included), so owners with only done tasks (Lexi 0 · 32) show. "Add a person" had passed its internal marker through name validation (the error text you saw); it now opens the Add sheet with a focused empty input (placeholder "Type a name"), validation text only when violated, Enter assigns, Escape cancels, look-alike warnings appear as you type. "Everyone else (N)..." is browse-by-notebook: notebook pills (All notebooks first, current notebook omitted, colored dots), name pills with counts, search and A-Z / Most tasks; N is the real count (`Logic.pickerGroups`, `nbOwners`, `browseNotebooks`).
  - **Name lists** are pills sized to content (16px, 44px min, ellipsis + title on long names, muted count badge, check icon when selected, eye-off icon and dashed outline when hidden, letter headers in A-Z mode, panel height follows content up to 70vh). Merge dialog: "Merge into" and notebooks are pills, scope is a segmented control.
  - **Board:** empty day columns collapse to 56px rails (click to open, open while a card is dragged over, valid drop targets), other columns share the width (`minmax(200px,1fr)`), columns under 240px show a "..." menu (Done stays), below 900px the phone layout (pill row, one bucket) is used, new per-device Overdue toggle at the far left (`Logic.boardTracks`, `trackTemplate`, `boardMode`, `actionsCollapsed`).
  - **Glass (Frost light, Aurora dark; Orbit and its font removed):** new tokens `glass-panel`, `glass-card`, `glass-edge`, `glass-shadow`, `glow-base`, `glow-1..3`, `bg-mode` (all optional, validated in `themes.py`). Glass level sets `--ga-panel/--ga-card` (alpha), `--g-blur`, `--g-sat`, edge, highlight and shadow in `app.css` on columns, cards, filter bar, header, sidebar and menus; settings panel and sheets stay opaque. Off = opaque; Low = 65%/78% alpha, blur 10; High = 42%/60%, blur 22, saturate 1.5, inset top highlight, soft shadow; phone default Off, blur capped at 12. Background mode **Glow** (base + top left / bottom right / center, Reset to theme colors; Frost and Aurora default to it); Gradient pickers are Top and Bottom. Contrast guard in `Logic.appearance`: for every backdrop color (all glows) and the chosen glass level, panel, card and header fills are raised in 5% steps until text is AA (`ga-panel`, `ga-card`, `ga-head`), with a warning when the user picked the colors. Brand Light raises its header fill by default because white text sits on navy. Tests keep `Logic.GLASS` equal to the CSS numbers.
- **Fixes before T21 (round 4):**
  - **Board and Plan are one view.** Tabs: Today, Board, Tasks (was People). `#plan` redirects to `#board`. Toolbar: `‹ This week ›`, Overdue toggle, "Week of Dec 7 – 13", then Jump to date, Expand week, Show weekend, Later. Nothing earlier than the current week. Columns: Overdue (open overdue only, pinned on every week, draggable into any week) | days of the viewed week | Later with sections After this week, No date (drop clears the date) and, on a later week, Before this week. Backlog is gone. Weekend days show when Show weekend is on or the day has tasks (kept, documented in TECH-DESIGN section G). Cards in Later show the full date. Plan code, CSS and tests are removed; its lane test is now the `boardKey` test. Overdue defaults ON; fresh load shows the Overdue column and its count equals the header's overdue count (checked: 2 and 2).
  - **Toggle buttons:** on = filled accent with a check, off = outline, `aria-pressed`, same in every theme. "Assign all shown to..." uses the same style (dashed outline when disabled, still readable).
  - **Column sizing:** `minmax(168px,560px)`, left aligned. Expand week ON (default) = every day a full column, board scrolls sideways if needed. OFF = empty days become rails only when needed (furthest first, never Today), columns narrow to 100px before any scroll. Verified in headless Chrome at 900, 1000, 1200, 1440, 2560px with 2 and 5 busy days, weekend on and off: no horizontal scroll with Expand off, except weekend on with 5 busy days below about 1100px (it scrolls). Real pointer drags (Sortable fallback mode driven by CDP mouse events): Later to a day of next week, back and forward through weeks, the Joplin line changed; day to No date; card onto a rail (rail opens while dragging, due date saved).
  - **Reassign:** several owners: step 1 "Replace which owner?" (current owners marked "current") plus a separate dashed "Add another owner" action ("Keeps the current owners."); step 2 "Reassign <name> to...". One owner: straight to "Reassign <name> to...". Add path title "Add another owner".
  - **Text on the background:** a glass backing (`--ga-bg`) behind summary line, toolbar, week title, hints and empty states, AA over every backdrop color, user colors unchanged. When picked colors need a heavy backing, Appearance names what fails and offers Fix it or Keep my colors (remembered per color set).
  - **Initials circles** with a stable hashed color per person (8 palette tokens, AA-tested per theme), Unassigned dashed neutral, on every name pill, the owner chips and People headers.
  - **Where Appearance settings are stored:** per device in the browser's `localStorage` key `dashPrefs` (theme `th`, glass, nav, density, accent, background mode and colors, image choice, tint, blur, Board toggles `bdOverdue`, `expand`, `weekend`, `bdLater`, name sort, zoom, hide done, contrast choice). Checked: they survive a reload and a full browser restart. They are not synced between devices. Server `settings.json` only holds notebook colors, branding, hidden owners, owner aliases and calendar keywords; uploaded background images live on the server but which one a device uses is in `dashPrefs`. Clearing site data resets a device.
- **T21 (Today) and the Before-this-week follow-up (layout revised after review):**
  - **Header tiles** on every tab, between the title block and the tabs: Due today, Overdue (red), Due this week, Unassigned. They replace the "1 due today · 2 overdue" text, so the line under the title is just the date. At 390px they are one horizontally scrolling row under the title. Counts come from `Logic.kpis` (open tasks, same owner and notebook filter as the Board; Due this week = today through Sunday; Unassigned ignores the owner chip). Clicks (`Logic.kpiTarget`): on Today, Due today and Overdue scroll to that Today column (no tab change; the phone switches to that section); Due this week, Unassigned, and every tile on Board and People open the Board on the current week (Overdue turns the Overdue toggle on, Unassigned sets the owner chip).
  - **Greeting** is on the summary line: "Good evening, Jason · 103 open, 2 overdue" (`Logic.summaryLine`; another person gives "Good evening, Jason · Katie · 8 open, 2 overdue"). Today has no body block above the columns. No live clock.
  - **Today columns**, one meaning each (`Logic.todayModel`): **Schedule** = calendar events only. **Due today** = open tasks due today, header count = the tile = the Board's Today column. **Overdue** = open overdue tasks, oldest first, count = the tile = the Board's Overdue column. **Coming up** = tomorrow and the rest of the next 6 days. Undated and later tasks are not on Today (Board, Later). A task never appears twice on Today.
  - **Highest-impact rule** (`Logic.highestImpact`, constant `IMPACT_TIERS`, edit there to tune). Open tasks in the current filter, ranked by: 1) tier: overdue, due today, due later this week, dated later, no date; 2) inside overdue, more days overdue first; 3) more owners first (shared means more people waiting); 4) earlier due date; 5) title (stable ties). **It stays in its own column** (Overdue or Due today), sorted to the top, with a "Start here" badge and a one-line reason ("Overdue 4 days", "Due today, shared by 3 owners"). If the winner is neither overdue nor due today there is no badge on Today. There is no cross-column pinning: every Today column count equals the cards in it (and the tile and the Board column).
  - Layout: 4 columns above 1200px (Schedule, Due today, Overdue, Coming up); 701 to 1200px Due today and Overdue on top, Schedule and Coming up under; 700px and below one section at a time with a pill row (swipe also moves between sections, past the last one goes to Board). Greeting line and column headings use the same page-text backing as the Board.
  - **Before this week** (Later, on a later week) is collapsed by default: the header shows the count, a click expands it, remembered per device in `dashPrefs.bdBefore`.
- **T22 (phone pass, three tabs):**
  - **Phone breakpoints:** the header, bottom nav, filter row and Today sections switch at 700px; the Board phone layout (one column at a time) switches below 900px.
  - **Header (<=700px):** one row with the smaller title, refresh and gear; the date under the title; the connection status is just a dot (the "Connected · host · fetched" text is the tooltip on the dot and on the refresh button). The four tiles are one compact scroll row below (no scrollbar).
  - **Bottom nav:** Today, Board, People with icons and labels, fixed, `env(safe-area-inset-bottom)` aware (`#bnav`, separate from the header tabs because a backdrop-filter header would trap a fixed child). The old tabs are hidden on phone.
  - **Filter row:** owner and notebook selects on one row plus a ⋯ button holding Select tasks.
  - **Summary line:** one line, 14px, ellipsis; the "Nothing to assign" button is hidden on phone when disabled.
  - **Board toolbar (<900px):** one row `‹ Week of Dec 7 – 13 ›` (tap the title to return to this week) and a filter button. The filter sheet holds Overdue, Expand week, Show weekend, Later and Jump to date; toggles are the same per-device prefs as on desktop (`Logic.boardPref`, `toggleBoardPref`), checked to persist. Expand week has no visible effect on a one-column layout; it is in the sheet as asked and applies when the window is wide.
  - **Day pill row:** Overdue (red, only when the toggle is on and it has tasks) | Today | Tmrw | days | Later, scrollbar hidden. **Bug fixed:** the Overdue pill existed but was hidden under the sticky "This week" control in the pill row and the row was centered on Today. That control is gone from the pill row (week arrows live in the toolbar), and the row now scrolls only as far as needed to show the active pill (`setPills`). `Logic.phoneColumns` decides which columns are pills and swipe targets.
  - **Cards:** at <900px the action row is replaced by a ⋯ menu (+1 day, Next Monday, Defer…, Assign/Reassign…, Open in Joplin); Done stays visible. **Swipe a card right = Done** (with the amber undo), **left = the Defer menu**. Because a swipe that starts on a card now belongs to the card, column-to-column swipe works from anywhere that is not a card (headers, gaps, the area below the cards); the pills and the bottom nav also move between columns.
  - **Tap targets:** buttons, chips, selects and pills are at least 44px; the Done circle is 24px visible with a 44px hit area (`::after`). Checked at 390x844 and 360x780: no horizontal page scroll on Today, Board and People.
  - **Sheets** scroll inside themselves. The sheet height follows `visualViewport` (`--vvh`), the viewport meta has `interactive-widget=resizes-content`, and a focused input in a sheet scrolls into view, so the on-screen keyboard should not cover the Add a person input. I could not test a real keyboard in headless Chrome: please check this once on the phone.
  - **Glass on phone:** default Off, and High is capped at a 12px blur (`@media(max-width:700px)`, `Logic.GLASS_PHONE_BLUR_MAX`); confirmed by tests.
  - **Screenshots:** `docs/screenshots/phone/`, 390x844 and 360x780 (prefix `WxH-`): Today (schedule, today, overdue, coming), Board current and next week, People, card menu, and the sheets Reassign, Add a person, Appearance, People Merge list, Merge dialog, People Hide, Board filters. The data is the stub (not real notes).
  - **Regression:** a stray `}` in `app.css` had silently dropped every rule after it (the initials circles went square). `app.css braces balance` now guards that.
  - Owner filter carries over between tabs on purpose (it resets to Jason only on a reload).
- **Phone fixes after the Android review (T22 follow-up) and T23:**
  - Header tiles are a 4-column equal grid at <=700px (no scrolling); label "This week" replaces "Due this week"; "Unassigned" fits at 360px at 10.5px.
  - Today section pills (Schedule, Due today, Overdue, Coming up) are an equal-width 4-column segmented row, count inline.
  - Board day pills: still scroll sideways, now with 20px scroll padding and 10px end spacers (first and last pill not flush), a fade at the edge that has more pills (`.fl`/`.fr`), and the active pill scrolled fully into view.
  - Phone week title is the short range `Dec 7 – 13` (desktop keeps "Week of ..."); Expand week is gone from the phone filter sheet (no effect in one column).
  - **Test:** `jstests/phone_overflow.test.js` starts a stub Joplin and the app on free ports and drives headless Chrome at 360 and 390px: no clipped or off-screen element in the tiles or Today pills, equal widths, no sideways page scroll. Skipped if Chrome is missing. Verified it fails when the grid rule is broken.
  - **Settings migration:** `Logic.migratePrefs` runs in `theme.js` and `app.js` on load: theme `orbit` becomes `frost`; `planWeekend/planLater/planOverdue` map to `weekend/bdLater/bdOverdue` (a Board value already set wins), any other `plan*` key is dropped. Tested with `jstests/fixtures/dashPrefs_pre_redesign.json`. Server `settings.json` needed no migration; `test_settings_migration.py` loads a pre-redesign fixture (`jstests/fixtures/settings_pre_redesign.json`), checks it is served, round-trips unknown keys and keeps branding. `load_settings` now falls back to defaults on a damaged file instead of crashing.
  - **Docs:** README rewritten (setup, .env key names, login flow, themes how-to, per-device prefs vs `settings.json`, LAN and Tailscale phone testing). `docs/DEPLOY.md` is the deploy runbook with smoke tests. The two device screenshots from the review are `docs/screenshots/phone/mobile1.jpg` and `mobile2.jpg` (show only a LAN IP).
  - **Deploy prep found a real bug:** the Dockerfile did not copy `themes.py`, `branding.py`, `owner_merge.py`, `owner_bulk.py`, so the image would not start. Fixed, and the built image was checked (`import joplin_dashboard` ok, all static files present). `.dockerignore` now also excludes all tests, `docs/`, `owner_changes.jsonl`. The runbook's rsync exclude list would also have copied `settings.json.bak-*`, `owner_changes.jsonl` and `done_snapshot.json` (real data) to the server; DEPLOY.md has a corrected list, dry run checked.
  - **Secret check:** no tokens, keys, `.env`, `settings.json*`, `owner_changes.jsonl` or `done_snapshot.json` are tracked or in history; no key-shaped strings in tracked files; the corrected rsync list sends none of them. Only `.env.example` (empty values) is tracked.
- "Assign all shown to..." shows disabled "Nothing to assign" when empty.

## Deploy record (T40: Task Sync quiet period and write audit, dashboard v2.7.3, 2026-12-18)

Task Sync and the dashboard (Settings > Task lists gets the new field); headless unchanged. `main` at `55cfb83`
(branch `t40-quiet-period`, fast-forward), tag `v2.7.3`. Root `./check.sh` green on that commit (Task Sync 327 tests with
15 new in `test_quiet_period.py`, dashboard 492 + 241 node, headless 25, recorder, Semgrep, Snyk 0 issues). Run with
Jason; he ran the sudo backup.

- **Why:** conflict copies rose to about 5 a day. A note made on the laptop (recorder or a Claude chat) synced up, Task
  Sync injected tids within a minute, the laptop edited the note again before it pulled, and Joplin made a conflict copy:
  e88cfc1d (made 13:28:14 EST, tids 13:28:49), 72c353be (made 13:29:11, tids 13:29:50, conflict 13:30:29), cb2e82ed (made
  16:09:00, tids 16:09:35, conflict 16:10:05; the laptop version won and Task Sync then gave the same lines new tids,
  yojznr then of6g4j). Desktop `sync.interval` was 1800 s; Jason is moving it to 5 minutes.
- **What went live:** `quiet_minutes` (default 10, 0 to 120, 0 = off; no settings file on the server yet, so the default
  applies): no source write to a note whose `updated_time` is younger. Held tid injections, ticks and edits land on the
  first pass after; the 00 notes show them at once. A rewritten pending line stays listed as a new task. `sync.log` now
  has `Source write <id> '<title>': <reasons>` for every source write and `Held source write <id> ...` for every held one.
- **Investigation (2026-12-18, 19:30 to 19:50 UTC, 14:30 to 14:50 in `sync.log`, which is EST):** Task Sync wrote one
  source note then (tid injection into "2026-12-18 - Rafael ...", 19:34:27). The other source notes (Tasks, GEBS 506E:
  tasks, HomeLab Tasks, Joplin wrap-up, Guilhem, OrthoPreserve, Equity Status, 2027 Italy Visit, Rafael, DenoGuard Call
  Debrief) were written by the dashboard from Jason's clicks: 15 due changes and 4 done, matched to the second in its
  log and `task_changes.jsonl`; every one changed its line. Task Sync only swept them. The 19:48:23 UTC changes to
  medara Meeting Notes, medara Intro Call Prep and DenoGuard Intro Call Prep were notebook moves made by a Claude chat on
  the laptop through the desktop Web Clipper API (POST /folders, then PUT on five notes), not drags; two of the three
  bodies were unchanged (`parent_id` only). Not explained by any log: e88cfc1d at 19:35:53 UTC and c52931c1 at 19:36:20
  UTC were changed on the server between passes with no Task Sync or dashboard line. The new `Source write` lines will
  show the writer next time.
- **Order (DEPLOY.md "Backup order"):** rsync (10 code and test files), `:prev` tagged for both, both images built and
  import-checked, dashboard settings copied, `docker stop -t 120 joplin-task-sync` (exited 21:45 UTC), then Jason:
  `docker stop joplin`, sudo backup, `docker start joplin` (healthy). Dry run with Task Sync stopped
  (`~/task-sync-dryrun-20261218-2200.txt` on the server): sweep 0 notes, nothing to write, hold, delete, hide, reopen or
  retry; 39 lines re-matched in memory (T38), none written; no `token=` in it. Then `run-joplin-dashboard.sh`, then
  `run-joplin-task-sync.sh`.
- **Live:** `joplin-dashboard:local` = `6392e62d2f54` (v2.7.3 · 55cfb83, healthy, `/api/version` and `/api/summary` 200
  on localhost and dash.glithero.icu, the new field is in the page). `joplin-task-sync:local` = `35948a96df82`, started
  22:03:30 UTC, healthy.
- **Passes watched:** 22:03:30 UTC (timer) and 22:08:30 UTC (timer): `Sweep: 0`, nothing written, `ok`; state has
  `held_notes: {}` and no `tid_pending` task. No note change came in while watching, so no `Source write` line yet.
- **Rollback images:** `joplin-task-sync:prev` = `81052e3af85c`, `joplin-dashboard:prev` = `2988a4bea7a5`. Untagged by
  this deploy and no longer rollback targets: `7477aa1ca1fb` (Task Sync before T37) and `43c2f0810947` (dashboard
  before v2.7.2): `docker rmi` them with the 2026-12-30 clean-up.
- **Backups:** `~/Backups/joplin-20261218-pre-t40.tgz` (mode 600, 103,123,855 bytes: `joplin-shared`,
  `joplin-dashboard`, `joplin-task-sync`, `joplin-headless`, `deploy`), `/srv/appdata/joplin-dashboard.bak-20261218-pre-v2.7.3`,
  `~/task-sync-dryrun-20261218-2200.txt`. Remove on or after 2027-01-01, with both `:prev` images.
- **Rollback:** dashboard: `docker tag joplin-dashboard:prev joplin-dashboard:local`, `run-joplin-dashboard.sh` (the new
  `quiet_minutes` key in the settings file is ignored by the old code). Task Sync: `docker stop -t 120 joplin-task-sync`;
  `docker tag joplin-task-sync:prev joplin-task-sync:local`; `run-joplin-task-sync.sh`. The old image ignores `held_notes`
  and `tid_pending`; a task still pending is then matched by text in memory every pass and its marker is written only with
  the note's next real change (the T38 behaviour). Restore `state.json` from the tgz only if state looks wrong.
- **Still to do (Jason):** set desktop Joplin's sync interval to 5 minutes. Device test: on the laptop add a task line
  to a note; within a minute or two it shows on the 00 list with no tid in the note; about 10 minutes after your last
  edit to that note the tid appears in the note, and `sync.log` shows `Held source write <id>` then
  `Source write <id> '<title>': tid injection [...]`. Watch for new conflict copies over the next few days.

## Deploy record (T39: Joplin token out of the logs, rotated, 2026-12-16)

Server config only; no code or image change. Found during the T37 deploy: headless Joplin's API server logs every request
URL, and the Data API takes the token only as `?token=`. It was in `docker logs joplin` (80,056 lines),
`data/log-clipper.txt` (144,721 lines, 34 MB), `data.bak-20261209-192257` and `data.bak-20261211-074429`, and the two
`~/Backups` tgz files. A Claude session also saw it in a log read, so it was rotated. Run with Jason.

1. **Logging off first** (Task Sync stopped with `-t 120` before each `joplin` restart): `run-joplin-headless.sh` now
   ends `headless-joplin:local joplin server start --quiet` (old script `run-joplin-headless.sh.bak-20261216`), and
   `data/log-clipper.txt` is a link to `/dev/null`. Recreating the container dropped its old Docker log. Checked after a
   real Task Sync pass: 0 `token=` and 0 `Request:` lines; errors still go to the console.
2. **Rotated:** Jason ran a one-off script (mode 700, deleted after) that stopped Task Sync, backed up the three files,
   wrote one new 64-hex token to `api.token` in `joplin-config.json` and `JOPLIN_TOKEN` in `joplin-task-sync.env` and
   `joplin-dashboard.env`, and printed only "All 3 match: yes". Then `joplin` recreated (its `settings.json` took the new
   token, checked by hash), dashboard and Task Sync recreated with their run scripts. Checks: new token HTTP 200 from both
   containers, old token HTTP 403 (from both backed-up env files, in a throwaway container), dashboard healthy and
   `/api/summary` answers, Task Sync passes `ok`. The passes right after wrote only for Jason's own edits (ticks of
   `83q2g6`, `klmoz5`, `3000cg`, a trashed note, a note edit); the next pass swept 0 and wrote nothing. The laptop and the
   recorder use desktop Joplin's own token: unchanged.
3. **Cleared:** `log-clipper.txt` in both `data.bak-*` folders, the moved-aside live `log-clipper.txt.old-20261216`, the
   three `.bak-20261216-pre-rotate` files, `deploy/joplin-dashboard.env.bak-20261214-200031`, the script. Left (Jason):
   the `~/Backups/*.tgz` files (old, now dead token and old logs) for the 2026-12-28 clean-up. The remaining `token=`
   matches in headless folders are 15 `data-requesttoken=""` HTML lines in each `log.txt`, not the API token.
- **DEPLOY.md:** new section "The Joplin API token": where it lives, keep `--quiet` and the `/dev/null` link, and rotate
  again after restoring any backup from before this change.
- **Rollback of the logging change** (not expected): `cp run-joplin-headless.sh.bak-20261216 run-joplin-headless.sh`,
  `rm data/log-clipper.txt`, stop Task Sync, run the script, start Task Sync. That brings the token back into the logs.

## Deploy record (Task Sync T34, T35, T37, 2026-12-16)

Task Sync only (the dashboard and headless images are unchanged). `main` at merge `ffa968c` (T34-T37 from branch
`task-fixes`); no tag (Task Sync has none). Root `./check.sh` green on that commit (Task Sync 311 tests, recorder 204,
dashboard 491 + 241 node, headless 25, Semgrep, Snyk 0 open high). Run with Jason; he ran the sudo backup.

- **What went live:** T34 (untick reopens; a failed read never closes a task: 404 closes, 5xx leaves it, a lost connection
  ends the pass and saves nothing; list and board ticks retried until they reach the source; `--unticked-report`,
  `--reopen`), T35 (weekly board `Later` column), T37 (per-note sweep times: a note that syncs in late is swept).
- **Order (DEPLOY.md "Backup order"):** rsync (code and tests only), `joplin-task-sync:prev` tagged, new image built,
  then `docker stop -t 120 joplin-task-sync` (exited), `docker stop joplin`, sudo backup, `docker start joplin`
  (healthy). Dry run with Task Sync stopped (`~/task-sync-dryrun-20261216-2244.txt` on the server), checked again with
  the planned bodies in a read-only container: 1 source note (tids on 3 lines in fbedc07b: 2 open, 1 ticked), 7 00 notes
  (2 new tasks; 31 + 9 dated cards from No Due Date to Later; 3 boards get an empty Later), nothing reopened, retried,
  deleted or in conflict. No note changed before the swap (headless fetched 0), so it was not re-run. Then
  `/srv/appdata/deploy/run-joplin-task-sync.sh`.
- **Live:** `joplin-task-sync:local` = `81052e3af85c`, started 22:48:07 UTC, healthy.
- **Passes watched:** 1st (timer, 22:48:07 UTC): one-time backfill of the tick state of 2,029 completed tasks, first
  per-note sweep of 571 notes, wrote the 8 planned notes, `ok`. 2nd (nudge, 22:48:39): `Sweep: 0 note(s)`, nothing
  written. Every later pass so far the same. Headless counts Task Sync's own upload as "fetched 8" and nudges once; that
  pass does nothing, and the chain stops (next headless sync fetched 0).
- **Reopened (Jason's choice):** the 10 tasks closed by the 2026-09-08 failed pass and still unticked: `52nxlj 56ly30
  5eprat if17up 400y9i ih4w2q pvkvp0 1r35lu 1az9pm e1o7r0`. `--once --dry-run --reopen` listed only those (4 lists
  gain lines, no source write), then the real run (22:50:42 UTC, 4 lists written). Next pass wrote nothing.
- **Report after:** `--unticked-report`: 549 notes, 134 unticked lines, 134 open tasks; 0 completed but unticked, 0 lines
  with no open task.
- **Backup:** `~/Backups/joplin-20261216-pre-t37.tgz` on the server, mode 600, 101,655,477 bytes (`joplin-shared`,
  `joplin-dashboard`, `joplin-task-sync`, `joplin-headless`, `deploy`). Remove on or after 2026-12-30 with
  `joplin-task-sync:prev` and `~/task-sync-dryrun-20261216-2244.txt`.
- **Rollback:** `docker stop -t 120 joplin-task-sync`; restore `joplin-task-sync/state.json` from the backup (sudo, the
  folder is uid 10001, mode 700); `docker tag joplin-task-sync:prev joplin-task-sync:local`;
  `/srv/appdata/deploy/run-joplin-task-sync.sh`. The old image would read the new state keys and ignore them, but the
  backup's state is the safe one. The 10 reopened tasks would be completed again in that state.
- **Found during the deploy (not fixed):** headless Joplin's log (`docker logs joplin`) prints every API request URL,
  token included (T39). 100 tid markers in 9 notes are re-matched in memory on every pass and never written back (T38).
- **Still to do (Jason):** in desktop Joplin, after it syncs: the CatchUp and OrthoPreserve lists show the 10 again; a
  weekly board has a `Later` column after the last day; dragging a card into Later leaves its date alone.

## Deploy record (v2.7.2, 2026-12-16)

T33, commit `fc36d27`, annotated tag `v2.7.2` (pushed with `main`). Root `./check.sh` green before the tag. Dashboard only.

- **Bug:** on the phone behind Cloudflare Access with an ended session, the page loaded but every `/api/*` fetch was
  redirected to the Access login (a CORS failure in `fetch`). The tile stayed on "Checking…", Settings had nothing, no Sync
  now. **Reproduced** in `jstests/signed_out.test.js` (a fake Access proxy: redirect to another origin, 403 HTML, HTML 200,
  never answering) against v2.7.1: stuck on Checking. Fixed.
- **What changed:** `Logic.classifyFetch` reads a redirect, a thrown CORS failure (probed with `redirect: manual`), HTML
  instead of JSON and a 401/403 HTML page as **signed out**; 5xx HTML and timeouts as unreachable. A fetch never hangs past
  15 s. Signed out: one wide red tile "Signed out, tap to sign in" (also the desktop line), and a tap does a full navigation
  to the page (Access then shows the Google login; a `#hash` is dropped). After 10 s of Checking: "Can't reach server"
  (amber; red once an error is known) with the reason and a Retry in the popover. Settings: Joplin, Edit access and
  Calendar read "Signed out" or "Can't reach" with a note, plus a Sign in or Retry row. A good answer clears it.
- **Item 4 confirmed:** `/` and all HTML are `Cache-Control: no-cache` (live check and `CacheTests`), so a reload always
  goes through Access. Only `app.js?v=<commit>` style URLs are immutable.
- **Live:** `joplin-dashboard:local` = `2988a4bea7a5`, v2.7.2 `fc36d27`, built 11:29 -05:00. Healthy within 20 s.
- **Rollback image:** `joplin-dashboard:prev` = `43c2f0810947` (v2.7.1). `f59327c7d2ae` (v2.7.0) lost its tag; not a rollback
  target. Rollback: `docker tag joplin-dashboard:prev joplin-dashboard:local && /srv/appdata/deploy/run-joplin-dashboard.sh`.
- **Backup:** newest `/srv/appdata/joplin-dashboard.bak-*-pre-v2.7.2`. Remove on or after 2026-12-30 with the v2.7.0 and
  v2.7.1 backups and `joplin-dashboard:prev`.
- **Checked by Claude:** `/api/version` v2.7.2 `fc36d27`; `/` no-cache with the `app-build` meta and `app.js?v=fc36d27`; the
  served `app.js` contains the new code; `/api/summary` same six fields; no traceback or `login?key` in the log. Not
  checked: a real expired Access session on the phone (only the proxy model).
- **Still to do (Jason):** the phone page that was stuck is an old page; one normal reload loads v2.7.2. To see the new state
  for real, sign out of Access (dashboard.medtechcto.com/cdn-cgi/access/logout) in another tab, then reload: the tile should
  read "Signed out, tap to sign in".

## Deploy record (v2.7.1, 2026-12-16)

T32, commit `50712ac`, annotated tag `v2.7.1` (pushed with `main`). Root `./check.sh` green before the tag. Dashboard only.

- **What changed:** new versions load on a normal reload. `/` and other HTML are `Cache-Control: no-cache`; scripts and
  styles are requested as `?v=<commit>` and served `immutable` only when `v` is the running build's commit (any other
  `?v=` or none revalidates, so a dev run is never cached hard). No service worker exists and none was added. The page
  carries its build in `<meta name="app-build">`; when `/api/version` names another commit (checked at start, on tab
  return, every 5 min) a "New version available, tap to reload" bar appears above the bottom nav.
- **Live:** `joplin-dashboard:local` = `43c2f0810947`, v2.7.1 `50712ac`, built 11:12 -05:00. Healthy within 20 s.
- **Rollback image:** `joplin-dashboard:prev` = `f59327c7d2ae` (v2.7.0). `75bc9f84b9cb` (v2.6.0) lost its tag; not a rollback
  target. Rollback: `docker tag joplin-dashboard:prev joplin-dashboard:local && /srv/appdata/deploy/run-joplin-dashboard.sh`.
- **Backup:** `/srv/appdata/joplin-dashboard.bak-<stamp>-pre-v2.7.1` (newest `pre-v2.7.1` in `/srv/appdata`). Remove on or
  after 2026-12-30 with the v2.7.0 backup.
- **Checked by Claude:** `/api/version` v2.7.1 `50712ac` on dash.glithero.icu; `/` is no-cache with `app.js?v=50712ac` and
  the `app-build` meta; `app.js?v=50712ac` is immutable; no traceback or `login?key` in the log.
- **Note for the phone:** pages loaded before this deploy have no bar (they predate it). One normal reload loads v2.7.1;
  from then on a deploy shows the bar. If Cloudflare caches `.js` or `.css` at the edge, the `?v=` URLs bypass that.

## Deploy record (v2.7.0, 2026-12-16)

T31, commit `151f94a`, annotated tag `v2.7.0` (pushed with `main`). Root `./check.sh` green before the tag (dashboard 232 node
tests incl. Chrome, Python suite, Task Sync, headless, Semgrep, Snyk 0 high, Snyk Code gate passed). Dashboard only; Task Sync
and headless untouched.

- **What changed:** phone header row 3 is the Joplin and Sync tiles plus refresh, Sync now and settings (checked at 360 and
  412 px); tiles tinted ok / stale / failed / grey Checking... with a glyph and words; tap opens a popover (Joplin host and
  last fetch, server sync time and reason, Lists time and notes written, errors). Desktop keeps one detailed line with the
  same labels and glyphs and the same popover. `/api/sync-status` now also returns `tasksync` (Task Sync's last pass). Six
  optional theme tokens `st-*` (all four shipped themes set them; AA checked per theme). Appearance storage unchanged.
- **Live:** `joplin-dashboard:local` = `f59327c7d2ae`, v2.7.0 `151f94a`, built 10:44 -05:00. Healthy within 20 s.
- **Rollback image:** `joplin-dashboard:prev` = `75bc9f84b9cb` (v2.6.0). Untagged now and not rollback targets: `a0b14683b854`
  (v2.5.0), `275efcd10a07` (v2.4.2); `docker image prune` can take them. Rollback:
  `docker tag joplin-dashboard:prev joplin-dashboard:local && /srv/appdata/deploy/run-joplin-dashboard.sh`.
- **Backup:** `/srv/appdata/joplin-dashboard.bak-20261216-154441-pre-v2.7.0` (data folder). Remove on or after 2026-12-30,
  with `joplin-dashboard:prev`.
- **Checked by Claude:** `/api/version` v2.7.0 `151f94a` on the LAN and dash.glithero.icu; `/api/sync-status` returns
  `tasksync` with its five fields; `/api/summary` same six fields; unauthenticated POST 403; new `tJoplin` markup served; no
  traceback and no `login?key` in the log.
- **Still to do (Jason, phone on dashboard.medtechcto.com):** hard refresh; tiles show green Joplin and Sync HH:MM at 360 px
  with all five items in one row; tap each tile for the popover; ZZ test is not needed (no write path changed).
- **Note:** a stale sync reads amber with "!" (not a check or cross); that glyph keeps amber distinct from red without color.

## Deploy record (v2.6.0, 2026-12-14)

T30, commit `d2cc185`, annotated tag `v2.6.0` (pushed with `main`). Root `./check.sh` green before the tag (dashboard 484
Python + 226 node tests incl. Chrome, Task Sync 250, headless 25, Semgrep, Snyk 0 high in both requirement files, Snyk Code
gate passed). Dashboard only; Task Sync and headless untouched.

- **Live:** `joplin-dashboard:local` = `75bc9f84b9cb`, v2.6.0 `d2cc185`, built 15:00 -05:00. Healthy within seconds. PyJWT
  2.15.1, cryptography 51.0.1 in the image.
- **Rollback image:** `joplin-dashboard:prev` = `a0b14683b854` (v2.5.0). The older `:prev` `275efcd10a07` (v2.4.2) lost its
  tag and is no longer a rollback target (`docker image prune` can take it). Rollback:
  `docker tag joplin-dashboard:prev joplin-dashboard:local && /srv/appdata/deploy/run-joplin-dashboard.sh` (the old image
  ignores the new variables; Access visitors are then read-only).
- **Env file:** appended `CF_ACCESS_ENABLED=true`, `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD` to
  `/srv/appdata/deploy/joplin-dashboard.env` (still 600 plex); only names were listed. The run script already passes it
  with `--env-file`.
- **Backups:** `/srv/appdata/joplin-dashboard.bak-20261214-200031-pre-v2.6.0` (data folder; no `secrets/` there, the calendar
  comes from the env file) and `/srv/appdata/deploy/joplin-dashboard.env.bak-20261214-200031` (600). Remove both on or
  after 2026-12-28, with the v2.5.0 leftovers and `joplin-dashboard:prev`.
- **Checked by Claude:** `/api/version` v2.6.0 `d2cc185` on the LAN and dash.glithero.icu; `/api/summary` same six fields;
  spoofed `Cf-Access-Jwt-Assertion` (garbage, and an `alg: none` token claiming jason@medtechcto.com) gives
  `can_write: false`, `access: null`, logged as `Cloudflare Access login rejected: malformed token` / `wrong algorithm`;
  `POST /api/settings` with a spoofed header 403; in the container the verifier is on (issuer
  `https://glithero.cloudflareaccess.com`, AUD `29c37b48...`) and loads 2 keys from the certs URL; no traceback, no `key=` in
  the log; dashboard.medtechcto.com without a login redirects to the Access login.
- **Still to do (Jason, Firefox on dashboard.medtechcto.com):** no READ-ONLY badge; Settings > Edit access "Logged in" with
  "Signed in as jason@medtechcto.com (Google via Cloudflare Access)" and Sign out; a ZZ test task done + Undo saves (this also
  proves the tunnel keeps the Host header, which the same-origin check needs); Sign out ends the Access session;
  dash.glithero.icu and the LAN unchanged (key login, no Sign out).
- **Found, not changed:** `/srv/appdata/joplin-dashboard.env` (an older copy outside `deploy/`, dated Dec 11) and its
  `.bak-20261210` are mode 777/775, so any user on the server can read the secrets in them; the data folders
  `/srv/appdata/joplin-dashboard*` are 777. Not used by the run script. Jason to decide: delete the stray env files or
  `chmod 600` them.

## v2.6.0 (2026-12-14): Cloudflare Access login (T30)

- dashboard.medtechcto.com (Cloudflare Tunnel + Access, Google) counts as logged in: `cf_access.py` checks the
  `Cf-Access-Jwt-Assertion` header (fallback `CF_Authorization` cookie) on every request: RS256 against the team JWKS
  (cached an hour, refetched on an unknown kid at most once a minute), iss, aud, exp/nbf (30 s leeway). `access_identity()`
  in `joplin_dashboard.py` caches the result per request; `can_write()` = no key set, or key cookie, or allowed Access email.
- Allowlist `access_allowed_emails` in `settings.json` (default `jason@medtechcto.com`), not served by `GET /api/settings`
  and kept as is by `POST /api/settings`. Other emails: read-only. Key login, same-origin check and `/api/summary` unchanged.
- `/api/status` and `/api/data` carry `access: {email, allowed, logout}` or null; Settings > Edit access shows
  "Signed in as ... (Google via Cloudflare Access)" and Sign out (`/cdn-cgi/access/logout`).
- Env: `CF_ACCESS_ENABLED` (off by default), `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`. PyJWT 2.15.1 and cryptography
  51.0.1 pinned in `requirements.txt`. Tests: `test_cf_access.py` (local RSA keys), one JS test for the Settings row.
- A device with the key cookie stays able to edit even if its Access email is not allowed (the key login is unchanged).

## Deploy record (v2.5.0, 2026-12-14)

T29, commit `2c7f886`, annotated tag `v2.5.0` (pushed with `main`). Root `./check.sh` green before the tag (Semgrep, Snyk 0 open
high, all unit and Chrome tests). Run with Jason watching; he ran the sudo backup. Server layout is now `/srv/appdata`
(see the "Server layout" section of `docs/DEPLOY.md`): the old paths in earlier records no longer exist.

- **Live, in order (each checked healthy, logs read, before the next):**
  1. `joplin-dashboard:local` = `a0b14683b854`, v2.5.0 `2c7f886` (built 13:35 -05:00). Healthy in under a minute.
  2. `joplin-task-sync:local` = `7477aa1ca1fb`. Stopped with `docker stop -t 120` first. First pass (timer) 13:36:49, then
     nudge passes 30 s apart while Jason was editing tasks (they match his dashboard writes). Healthy.
  3. `joplin` (headless) container recreated with the new `joplin-sync-run`; image unchanged `headless-joplin:local` =
     `78d9d64c61c2`. Startup sync ok 13:38:33, healthy.
- **Rollback images (`:prev`, tagged before any rebuild):** `joplin-dashboard:prev` = `275efcd10a07`,
  `joplin-task-sync:prev` = `bff0e3de411b`, `headless-joplin:prev` = `78d9d64c61c2` (same as local; the headless change is the
  script). Old script: `/srv/appdata/joplin-headless/joplin-sync-run.bak-20261214`. To roll back one container:
  `docker tag X:prev X:local` and run `/srv/appdata/deploy/run-<name>.sh` (headless: copy the `.bak` script back first).
  The old Task Sync image runs every 15 min and ignores the new files.
- **Backup:** `~/Backups/joplin-20261214-pre-v2.5.0.tgz` on the server, mode 600, 99,977,331 bytes, holds `joplin-shared`,
  `joplin-dashboard`, `joplin-task-sync`, `joplin-headless` and `deploy`. Remove on or after 2026-12-28 together with the
  `:prev` images once v2.5.0 has been used for a while, and `joplin-sync-run.bak-20261214`.
- **Run scripts:** rebuilt read-only from `docker inspect` into `/srv/appdata/deploy/run-*.sh` (700) and `*.env` (600); only
  variable names were shown. Differences from the old docs: network `joplin_default`; Task Sync has no `--stop-timeout`
  (use `docker stop -t 120` before the script); headless also mounts the named volume `joplin_sync` at `/sync`.
- **Checked by Claude:** `/api/version` v2.5.0 `2c7f886`; `/api/summary` intact; `GET /api/task-sync/lists` and
  `POST /api/task-sync/update-now` without the key 403; `/shared` holds `last-tasksync.json` (reason nudge, ok);
  no traceback or `login?key=` in the dashboard log; no stuck `tasksync-now` or `sync-now`; no ping-pong seen (passes
  followed real edits only). Not yet seen: a headless sync that fetched items causing a nudge (needs a desktop edit).
- **Still to do (Jason, browser):** Settings > Task lists shows "Lists updated HH:MM:SS . reason . N notes written";
  Update lists now gives a `manual` pass within a minute; save interval 3 and see passes 3 minutes apart; mark a ZZ test
  task done and see the 00 - Task List follow in about 40 s; edit a task in desktop Joplin and see the lists follow after
  the headless sync (`docker logs joplin | grep "asked Task Sync"`); phone check of the new sheet.
- **Known:** the first Task Sync pass after the restart re-matched a few tasks and rewrote 3 notes; Jason was editing at the
  time, so that is not a loop. If passes ever repeat with nobody editing, look at `docker logs joplin-task-sync` for `Pass (nudge)`.

## Deploy record (run scripts stop gracefully, 2026-12-14)

No code or image change; server scripts only. v2.5.0 smoke test passed first (Settings > Task lists status, desktop note nudged
Task Sync at 13:45:03 before the 13:48 timer pass, dashboard writes update the 00 lists).

- `/srv/appdata/deploy/run-joplin-task-sync.sh` now runs `docker stop -t 120` then `docker rm` (was `docker rm -f`, which killed a
  running pass). `run-joplin-headless.sh` the same with `-t 60`. Both ignore "no such container" so a first run still works; if a
  stop fails the plain `rm` fails and `set -e` aborts before anything is recreated. Originals kept as
  `run-joplin-*.sh.bak-20261214` in the same folder (remove with the other v2.5.0 leftovers on or after 2026-12-28).
- **Tested on the server (Task Sync):** touched `/shared/tasksync-now`, a nudge pass started 13:47:33, the script ran while it was
  mid-pass. Log: `Signal 15: stopping after the current pass`, the pass kept going (re-matches, rebuild views of all lists), then
  `Sync complete`, `State saved`, `Loop stopped`. New container up and healthy. Not tested: the headless script mid-sync (same
  pattern, would restart the live sync loop; first real use is the next headless change).
- `docs/DEPLOY.md`: manual "docker stop first" step removed.

## v2.5.0 (2026-12-14): task lists follow a change (deployed 2026-12-14)

- Task Sync timing from `/shared/tasksync-settings.json` (interval 5 min default, nudge on, 30 s gap), re-read every 5 s;
  nudge trigger `/shared/tasksync-now`; dashboard and headless loop write it; `last-tasksync.json`; Settings > Task lists.
  Details: `docs/DEPLOY.md` "v2.5.0 notes".

## Deploy record (v2.4.2, 2026-12-11)

- **Live:** `joplin-dashboard:local` = `fd3bf21f799f`, v2.4.2 `f3d3286` (built 2026-12-11 11:24 -05:00), started
  11:36, healthy within about a minute. Dashboard only: Task Sync was not rebuilt or restarted (up and healthy).
- **Rollback image:** `joplin-dashboard:prev` = `063254743e1b` (v2.4.1). Settings backup:
  `/home/plex/media/configs/joplin-dashboard.bak-20261211-111549`.
- **Rsync:** 14 files, dashboard only (no `joplin-task-sync/`, no `joplin_common/` change), no secrets or data.
- **Checked by Claude:** `/api/version` v2.4.2 f3d3286; `/api/summary` six fields (4 meetings today); `/api/data`
  4 events today, no calendar error; link not in `/`, `/api/settings`, `/api/status`, `/api/data`; `/api/calendar`
  and `POST /api/calendar/link` without the key 403; renamed rows and the Calendar row in the page; no link,
  traceback or `login?key=` in `docker logs`; no `/data/secrets` yet (env link in use, as expected); Task Sync status
  readable by the dashboard (`next_run_at` 11:46).
- **Found:** `/shared/task-sync-status.json` is `0640 10001:10001`, so `plex` cannot read it (smoke command in
  DEPLOY.md now uses `docker exec joplin-dashboard`). `/home/plex/media/configs/joplin-dashboard` is mode 777 (since
  before v2.4.2); the app creates `secrets/` 0700 when a link is first saved, and `plex` backups cannot read it.
- **Still to do (Jason, browser):** both renames in Settings and the sheet headings; Settings > Calendar shows
  Connected, "Set in the server env file", the calendar name and today's events matching the Board/Schedule; the
  link is not in the page source; Joplin: 00 notes (Kanban) shows "Changes apply at the next pass, about HH:MM" equal
  to `next_run_at`; phone check of the Settings rows and the Calendar sheet. Optional: save a link to try Set here /
  Remove link. Keep `:prev` a few days, then `docker rmi joplin-dashboard:prev`.

## v2.4.2 (2026-12-11): clearer Settings names, Settings > Calendar, next Task Sync pass (deployed 2026-12-11)

- Renamed Settings rows and sheets: "Dashboard: notebooks and colors" and "Joplin: 00 notes (Kanban)".
- Settings > Calendar: status (connected, calendar name, where the link comes from, last fetch, events in 14 days,
  last error), write-only Replace / Test / Remove. Link in `/data/secrets/calendar.json` (0600) wins over
  `GCAL_ICAL_URL`; neither = off. Read per fetch, no restart. `calendar_feed.py` holds the allow-list, guards and
  redaction. Details: `docs/design/TECH-DESIGN.md` section J, `docs/DEPLOY.md` v2.4.2 notes.
- 00 notes sheet: "Changes apply at the next pass, about HH:MM" from Task Sync's `next_run_at`; stale (over 5 min)
  or missing says "Task Sync hasn't reported recently". Task Sync not changed.

## Deploy record (v2.4.0 + Task Sync on the server, then v2.4.1, 2026-12-11)

Phase 1 cutover, run with Jason watching; he ran every sudo step. `phase1-task-sync` merged into `main` (`--no-ff`,
`9e1ebb8`), tag `v2.4.0` on the merge; `v2.4.1` (`3c1211b`) is the phone swipe fix below. Both tags annotated and
pushed with `main`. `./check.sh` (root) green before the merge, on the v2.4.1 tree and on `c815798` (370 dashboard +
211 Task Sync + 17 headless Python, 217 node incl. the Chrome phone tests, Semgrep, Snyk 0 open high). The server mirror
`/home/plex/apps/joplin-accessories/` was created this morning (first rsync); its `static/app.js` has the sha256 of
tag v2.4.1. At the v2.4.1 build `HEAD` was one commit past the tag (`check.sh --monitor` and a docs line); no file in
the image differed.

- **Dashboard v2.4.0:** built with `APP_VERSION=v2.4.0 APP_COMMIT=9e1ebb8`, import and `version.json` checked,
  swapped 07:42, healthy in about a minute. Footer read v2.4.0 on Jason's phone.
- **Task Sync** (`docs/TASK-SYNC-DEPLOY.md` steps 1 to 8):
  - Headless DB backup `/home/plex/media/configs/joplin-headless/data.bak-20261211-074429` (132M, `joplin` stopped
    for the copy).
  - Laptop timer disabled 07:45 (`systemctl --user disable --now joplin-task-sync.timer`; desktop Joplin was closed,
    so the 07:34 pass had only logged "Cannot reach Joplin"; last good laptop pass 2026-12-10 22:00).
  - `/data` (`/home/plex/media/configs/joplin-task-sync/`, 10001, 700) holds the laptop's `state.json` (base_version
    1, 4543 tasks), `config.json` and `conflicts.log`. `config.json` has `"excluded_notebooks": []`: Jason chose to
    keep it, so Personal is in the views and has 00 notes; he sets views in the Kanban configuration panel from now on.
  - Env file `/home/plex/media/configs/joplin-task-sync.env` (600, token line copied from the dashboard's, never
    printed).
  - Image `joplin-task-sync:local` = `971e0b50fce2`. Dry run (`~/task-sync-dryrun-20261211-0750.txt` on the server):
    19 writes, 3 deletes, 0 conflicts. Source writes were tid markers only (2 notes). The 3 deletes were PapEasy's
    empty 00 notes (PapEasy is a sub-notebook since v2.3.7's move, its old root-level boards empty since Dec 9);
    Jason approved. They went to the Joplin trash; desktop's Empty trash at 10:21 deleted them for good (below).
  - Container `joplin-task-sync` started 07:52 (`--restart unless-stopped --stop-timeout 120`). Pass 1: full sweep,
    565 notes, 19 written, 3 deleted, views config written (9 roots). Pass 2 08:07: 20 notes, 4 writes (a new task in
    the `Joplin` note picked up with the laptop out of the loop). Healthy by 08:07. Every pass `"ok": true`.
  - Leak check by key name: `token|password|authorization` in `docker logs` and `/data/sync.log`: 0. (The guide's
    old check loaded the token into a shell variable; replaced.)
- **ZZ tests:** Task List ticked on a new ZZ Test / ZZ Sub through `POST /api/task-sync/views` (from inside the
  dashboard container with its own key). 08:22 pass created ZZ Sub's `00 - Task List`; the ZZ Test root list showed
  the task with `_(from [ZZ Sub](…))_`. An edit to that roll-up copy: 08:37 pass logged `edit in a roll-up copy: not
  applied` in `conflicts.log` (tid `a1cj8n`, copy ZZ Test), rebuilt the copy, source untouched. Cleanup 09:45: ZZ Sub unticked through the panel API (views back to the 9
  roots), both test notes to the Joplin trash (emptied 10:21, below); the 09:52 pass deleted ZZ Sub's `00 - Task List` but
  left the three tasks on the ZZ Test 00 notes (the trash bug below). After the fix, the 10:16 pass hid them (ZZ Test
  list: "No active tasks"); the empty ZZ Sub notebook was deleted 10:18. ZZ Test is back to `ZZ Dashboard` and its
  00 notes.
- **Phone swipe race (found on v2.4.0, fixed in v2.4.1):** on Jason's phone a swipe right on a ZZ card showed no Done
  edge, and after a swipe + Undo further swipes did nothing until a reload. No write reached the server (lines
  checked, queue is page memory only). Cause: a reload (the page re-reads after every server sync) re-rendered the
  list while a finger was on a card; touch events stay on the removed node, so the swipe never finished. Not a
  regression: a sync-race probe failed 3-4 swipes in 40 on every tag from v2.3.6 to v2.4.0, always with a redraw
  mid-gesture; frequent syncs after the cutover exposed it. Fix: `render()` waits while a card gesture is under way
  and draws on release, `touchcancel` resets the card, 10 s cap. Tests: swipe right on every tab and chip with Undo
  and a second swipe; reload mid-swipe; touchcancel. Probe after the fix: 0 in 60. **The lasting freeze was not
  reproduced** (after a lost swipe the next one always worked in headless Chrome). If it ever recurs: phone on USB,
  `chrome://inspect` on the laptop, read its console and state live.
- **Task Sync trash bug (found during the ZZ cleanup, fixed `c815798`):** Joplin's notes listing leaves trashed
  notes out, so the sweep never re-read a trashed (or deleted) source note: its tasks stayed active and on the 00
  notes for good, while the dashboard (same listing) dropped them, so the two disagreed. A tick on such a stale copy
  even wrote `[x]` into the trashed note. Present since the laptop version; at fix time the only ghosts were the 3 ZZ
  tasks (state vs live note ids). Fix: each pass lists the live note ids (`fields=id`, every page); tasks whose source
  note is not live get `source_gone` (not `completed`) and leave the 00 notes; a restored note clears it and is
  re-read the same pass, same tids. Guards: detection runs only on a complete listing (a failed page skips it and
  warns); a pass that would hide tasks from more than 5 notes or more than 10% of active tasks hides nothing and puts
  `warning` in the status file (new keys `gone_hidden`, `warning`); a trashed 00 note counts as gone and is rebuilt
  fresh, trashed search hits are ignored; the dry run lists "Tasks to hide". 10 new tests (`test_gone_notes.py`),
  Task Sync suite 211. Server dry run (`~/task-sync-dryrun-20261211-1012.txt`): only the 3 ZZ tasks, 3 ZZ Test boards,
  0 source writes, 0 deletes. Loop restarted 10:16 on the new image; first pass the same, `"ok": true`.
- **Trash emptied 10:21, not a Task Sync or headless setting:** desktop Joplin showed an empty trash. Task Sync's
  `DELETE notes/<id>` (no `permanent=1`) does trash on headless 3.7.1 (the notes answered `GET` with `deleted_time`),
  and the trashed state synced to desktop (desktop log 10:19 `updateLocal` for the ZZ notes and ZZ Sub). Desktop
  (`profile-8qwskij1`) then logged `DeleteAction: emptyTrash/notes` at 10:21:19 (7 notes: PapEasy's three 00 notes,
  ZZ Sub's `00 - Task List`, both ZZ test notes, and `Meeting Notes - 2026-12-11 09:56`) and `emptyTrash/folders`
  (ZZ Sub), then `deleteRemote` for each; headless logged `deleteLocal: remote has been deleted` at 10:21-10:23.
  That is the Empty trash command, not auto-empty: desktop `trash.ttlDays` is 10 (its 07:34 auto-delete found
  nothing) and headless has no trash settings (defaults). Docs now say a 00 note deletion is permanent in practice.
- **Panel ticks apply at the next pass:** CatchUp ticked and BeeKeeping unticked in saves at 10:18 and 10:22; the last
  pass was 10:16, so neither showed before the 10:31 pass. That pass created CatchUp's `00 - Task List` (40 tasks
  homed there), deleted BeeKeeping's three 00 notes, `"ok": true`. Not a bug; ROADMAP has the panel follow-ups.
- **Dashboard v2.4.1:** rsync sent only `static/app.js`; built `APP_VERSION=v2.4.1 APP_COMMIT=3c1211b`, import,
  `version.json` and the fix in the image checked; swapped 09:41, healthy in about a minute. Smoke: `/api/version`
  `v2.4.1 · 3c1211b · built 2026-12-11 09:39`, `/api/data` 0.49 s, writes and `/api/task-sync/views` 403 without the
  key, no traceback or key line. Jason's phone retest passed: several swipes right (Done) and left (Defer) in a row on
  all three ZZ cards, no missed gesture, no freeze.
- **Images (server):** dashboard `:local` = `063254743e1b` (v2.4.1), `:prev` = `777e18f693d0` (v2.4.0). Lost their
  tag, no longer rollback targets: `bb91a2ad7d9c` (v2.3.6), `9f53d3be5bbd` (v2.3.8). Task Sync `:local` =
  `2886ed3bf3de` (`c815798`, running), `:prev` = `971e0b50fce2` (v2.4.0, the first deploy).
- **Snyk:** `snyk monitor --all-projects` fails here (the laptop-only pip projects have no venv). `./check.sh
  --monitor` now monitors the two server images' requirement files, the same list `snyk test` uses; run after this
  push, both snapshots uploaded.
- **Backups and cleanup on or after 2026-12-25 (server):** `joplin-headless/data.bak-20261211-074429`;
  `joplin-dashboard.bak-20261211` and `joplin-dashboard.bak-20261211-0937`; `~/task-sync-dryrun-20261211-0750.txt`;
  the old `/home/plex/apps/JoplinDashboard`. Laptop: the timer and service unit files (timer already disabled).
  `~/task-sync-dryrun-20261211-1012.txt`. `docker rmi joplin-dashboard:prev` and `joplin-task-sync:prev` after a few
  days on the new images.
- **Still to do:** Jason: Settings > Kanban configuration shows 9 roots ticked and "Task Sync last ran"; desktop Joplin
  after it syncs: a 00 - Task List matches the dashboard, boards open in YesYouKan. Throwaway trash test (below).
  ROADMAP "done when": a week with no new conflict copies and the lists updating with the laptop asleep.
- **Log noise, not a bug:** every pass logs the same 7 `Re-matched` lines (`Meeting Notes - 2026-12-09 14:14`,
  `Tasks`): tid markers recovered in memory only, written with the next real change to those notes (laptop log has
  690 such lines since Dec 10).
- Rollback: dashboard `docs/DEPLOY.md` section 5 with `joplin-dashboard:prev` (v2.4.0). Task Sync, to the first
  deploy's code: `docker stop joplin-task-sync && docker rm joplin-task-sync`, then the step 7 `docker run` with
  `joplin-task-sync:prev` (the old code ignores `source_gone`: hidden tasks would show again). Back to the laptop:
  `docs/TASK-SYNC-DEPLOY.md` section 9 (put this commit's code on the laptop first, bring the server's state and
  views back, re-enable the timer).

## Deploy record (v2.3.8, includes v2.3.7, 2026-12-10)

Live at `https://dash.glithero.icu`. Dashboard only. Deployed from branch `v2.3.7` (worktree
`~/Documents/git/joplin-accessories-v2.3.7`, branched from `9417b1e`) because the main checkout holds uncommitted
Phase 1 work. Tags `v2.3.7` (`46a3dfd`) and `v2.3.8` (`6876d50`), annotated and pushed with the branch. **`main` does
not have them yet:** Jason merges after Phase 1 commits (`git merge refs/heads/v2.3.7`; the branch and tag share a name,
so use the full ref). `./check.sh` green on the tag (340 Python, 211 node incl. the Chrome phone tests, Semgrep). Jason
reviewed the rsync dry run (41 files, no data files) before the real run. Built with `APP_VERSION=v2.3.8
APP_COMMIT=6876d50`; import and `version.json` checked; Jason approved the swap. Swapped 21:46, healthy after about a
minute; no traceback, no `/login?key=` line.

- **Code check:** all 41 rsynced files in `/home/plex/apps/JoplinDashboard` and 14 key files in the running container
  have the same sha256 as tag `v2.3.8`. No stale files in the server's `static/`.
- **Smoke (read-only, no key):** `/api/version` = `v2.3.8 · 6876d50 · built 2026-12-10 21:44`; `/api/status`
  `calendar_configured: true`; `/api/data` 0.50 s, 269 tasks, all with `notebook_path_ids` / `notebook_path_titles`.
  Teaching splits into `MSM - MSBT / MSBT` (32 open) and `UGA` (1). `POST /api/task/due` and `POST /api/settings`
  without the cookie 403. `/api/summary` has the same six keys; Home Assistant's sensor values equal it (its last poll
  was 21:33, before the swap).
- **Settings healing (server):** compared with the backup, the only change to `notebooks` is the PapEasy
  (`dc84066f7d0843298044e3b9727a7c10`) root entry, removed; every kept root has the same color. PapEasy's sub entry
  (path `00 - fractional MedTech / 99 Past Engagements / PapEasy`) kept its own switch, off (it was off before too, so
  nothing on screen changed) and gained `former_color`. `calendar_keywords` and `calendar_domains` equal the backup; no
  `_live` key saved. `GET /api/settings` `_live`: 9 roots, 83 sub-notebooks; no hidden stale root entries.
- **Images (server):** running `joplin-dashboard:local` = `9f53d3be5bbd` (v2.3.8). Rollback `joplin-dashboard:prev` =
  `bb91a2ad7d9c` (v2.3.6). The v2.3.5 image `8b3aa9307905` lost its tag.
- **Backups and cleanup (server):** settings backup `/home/plex/media/configs/joplin-dashboard.bak-20261210-214112`:
  remove on or after **2026-12-24** (with `bak-20261210-205837` from v2.3.6).
- **Still to do:** Jason's visual checks on the laptop (v2.3.7 and v2.3.8 lists in `docs/DEPLOY.md`) and phone (list in the
  chat of 2026-12-10); confirm the Home Assistant sensor updates on its next poll; merge `v2.3.7` into `main` after
  Phase 1.
- Rollback: `docs/DEPLOY.md` section 5 with `joplin-dashboard:prev`. v2.3.6 works with the healed settings as they are.

## v2.3.8 (2026-12-10): sub-notebooks in Tasks > Notebook and the notebook chips (deployed 2026-12-10)

- Tasks > Notebook: root header with total, foldable subgroups per notebook path below the root, root's own tasks
  first; one subgroup shows no header. Folds per device in `dashPrefs.tkClosed`.
- Second chip row under a picked root: sub-notebooks at every level with open tasks for the person filter; filters every
  view to that subtree. In-memory like the root chip. Shown on the phone under the notebook menu.
- Details and smoke checks: `docs/DEPLOY.md` "v2.3.8 notes".

## v2.3.7 (2026-12-10): Settings notebook sheet follows moved notebooks, collapsible roots (deployed 2026-12-10)

- `nv.reconcile_root_moves`: demoted roots leave `notebooks` (existing sub switch wins, color kept as `former_color`);
  promoted sub-notebooks get a root entry. The sheet lists only live notebooks (`_live` from `GET /api/settings`).
- Renamed "Notebook configuration and colors"; roots collapse, open state per device in `dashPrefs.nbOpen`.
- Details and smoke checks: `docs/DEPLOY.md` "v2.3.7 notes".

## Deploy record (v2.3.6, 2026-12-10)

Live at `https://dash.glithero.icu`. Dashboard only. `notebook-visibility` fast-forwarded into `main`; tag `v2.3.6`
(annotated, pushed) is commit `438ce86`. `./check.sh` green on the tag (318 Python, 199 node, Semgrep). rsync dry run
listed `Dockerfile`, `README.md`, `check.sh`, `joplin_dashboard.py`, `notebook_visibility.py`, `task_parser.py`,
`test_dashboard.py`, `test_notebook_visibility.py`, `static/` (`app.css`, `app.js`, `index.html`, `logic.js`); Jason
reviewed it before the real run. Built with `APP_VERSION=v2.3.6 APP_COMMIT=438ce86`; import (incl.
`notebook_visibility`) and `version.json` checked before the swap. Swapped 21:03:16, healthy after about a minute; no
traceback, no `/login?key=` line.

- **Env file:** Jason re-created the container at about 20:51 (before this deploy) to add `EXCLUDED_NOTEBOOKS=Trash` to
  `/home/plex/media/configs/joplin-dashboard.env`, on purpose. It equals the new default; leave it. From 20:51 until
  the swap, v2.3.5 showed all of Personal, Health and Finance included.
- **Code check:** while deploying, another session was editing this working tree (moving `task_edit.py` /
  `task_parser.py` into `joplin_common/`, uncommitted). Checked after the swap: all 39 rsynced files in
  `/home/plex/apps/JoplinDashboard` and the 14 key files in the running container have the same sha256 as tag `v2.3.6`.
  None of that work is deployed.
- **Smoke (read-only, no key):** `/api/version` = `v2.3.6 · 438ce86 · built 2026-12-10 21:02`; `/api/status`
  `calendar_configured: true`; `/api/data` 0.50 s and 0.55 s; 286 tasks, 3 events today; 0 tasks from Personal / Health
  or Personal / Finance; Personal shows only House (3) and HomeLab (2); PapEasy (root off) 0. `POST /api/task/revert`
  and `POST /api/settings` without the cookie 403. `/api/summary` has the same six keys.
- **Settings migration (server):** `subnotebooks` added (83 entries); `notebooks` (root colors and switches) identical to
  the backup; no key removed. At 21:04:25 someone with the key saved Settings > Notebook colors from the GUI: it added
  one Teaching calendar keyword and turned off fractional MedTech / 99 Past Engagements (and its 8 children) and three
  BeeKeeping sub-notebooks (Classes, Henry County BeeKeepers, Inspections). Personal / Health and Personal / Finance are
  off (default). The sub-notebook save path works end to end.
- **Done today 23:** 17 are untagged lines in one fractional MedTech note and 6 tagged Georgia Tech OTL tasks; none from
  Personal. Not caused by this release (untagged `line-` IDs not in the midnight snapshot count as done today).
- **Images (server):** running `joplin-dashboard:local` = `bb91a2ad7d9c` (v2.3.6). Rollback `joplin-dashboard:prev` =
  `8b3aa9307905` (v2.3.5). The v2.3.4 image `6fbe7e39796a` lost its tag.
- **Backups and cleanup (server):** settings backup `/home/plex/media/configs/joplin-dashboard.bak-20261210-205837`:
  remove on or after **2026-12-24**.
- **Still to do:** phone checks (list in the chat of 2026-12-10); in Task Sync's GUI re-check Personal so Personal tasks
  get `tid` markers.
- Rollback: `docs/DEPLOY.md` section 5 with `joplin-dashboard:prev`. The old image ignores `subnotebooks`, but with the
  env file's `Trash` it would show all of Personal, Health and Finance included.

## v2.3.6 (2026-12-10): notebook visibility from the GUI only (deployed 2026-12-10)

- Hard exclusion is `Trash` only (`EXCLUDED_NOTEBOOKS`, default changed from `Personal,Trash`). Env override still works,
  now documented in `.env.example` and the env table at the top of `docs/DEPLOY.md`.
- Settings > Notebook colors: sub-notebooks indented under their root with their own switch (`settings.json`
  `subnotebooks`, filled on first load; colors stay on roots). A task shows only if every notebook on its path is on.
  New sub-notebooks start on, except under Personal / Health and Personal / Finance. Logic: `notebook_visibility.py`;
  rows: `Logic.notebookRows`. People counts and merge scope follow the same switches.
- Personal root is `enabled: true` in the laptop `settings.json`, so expect Personal tasks (without Health and Finance)
  after deploy. Turn it off in the GUI if not wanted.
- **Task Sync (not changed in this round):** its exclusion list is separate and set in its own GUI. Re-check Personal
  there so Personal tasks get `tid` markers; until then they appear on the dashboard with `line-` IDs.
- Deploy steps: `docs/DEPLOY.md` "v2.3.6 notes" (env file check first) then steps 0 to 4 and the extra checks.

## Deploy record (v2.3.5, 2026-12-09)

Live at `https://dash.glithero.icu`. Dashboard only. Tag `v2.3.5` (annotated, pushed) is commit `9800cc0`. rsync dry run
listed only `joplin_dashboard.py` and `test_dashboard.py`; checksum matched. Built with `APP_VERSION=v2.3.5
APP_COMMIT=9800cc0`; import and `version.json` checked before the swap. Healthy after about a minute; no traceback, no
`/login?key=` line.

- **Smoke (read-only, no key):** `/api/version` = `v2.3.5 · 9800cc0 · built 2026-12-09 22:11`; `/api/status` unchanged;
  `/api/data` 6.1 s on the first call after the start, then 0.50 s and 0.53 s; 7 events today, no calendar error;
  `POST /api/task/revert` without the cookie 403. In the container, a forced real re-download (new bytes from Google)
  took 1.6 s, which is the download alone: no re-parse (a cold parse is 4.7 s there). No write on the live site.
- **Images (server):** running `joplin-dashboard:local` = `8b3aa9307905` (v2.3.5). Rollback `joplin-dashboard:prev` =
  `6fbe7e39796a` (v2.3.4). The v2.3.3 image `15a1862c98d6` lost its tag.
- **Backups and cleanup (server):** settings backup `/home/plex/media/configs/joplin-dashboard.bak-20261209-2211`: remove
  on or after **2026-12-23**, with the other two 2026-12-09 backups (`-2138`, `-2157`).
- Rollback: `docs/DEPLOY.md` section 5 with `joplin-dashboard:prev`.

## v2.3.5 (2026-12-09): calendar cache keyed on content, not bytes

Checked on the server whether the Google iCal feed changes between downloads with no calendar edits (URL never
printed). It does: two downloads 60 s apart had the same length but different bytes (1599 events both times). The
events come back in a different order and with fresh `DTSTAMP`, `CREATED` and `LAST-MODIFIED` lines; with those lines
removed and the events sorted, the two downloads are identical. So v2.3.4's cache (keyed on the raw bytes) would have
re-parsed (about 2.8 s) after every 5 minute download.

- Fix: `_feed_digest` hashes the events with those three lines removed, sorted, plus everything outside the events.
  Costs 0.19 s on the live feed. Real edits (title, time, location, a new event) still change the digest (tested).
- Tests: reordered feed with new stamps does not re-parse; digest changes on title, time, location and added event.
- Checked on the real feed locally: raw bytes differ, digest identical.

## Deploy record (v2.3.4, 2026-12-09)

Live at `https://dash.glithero.icu`. Dashboard only; the `joplin` container was not touched. Tag `v2.3.4` (annotated,
pushed) is commit `46d7bb5`. rsync dry run listed only `joplin_dashboard.py`, `test_dashboard.py`, `static/app.css`,
`static/app.js`; checksums matched. Built with `APP_VERSION=v2.3.4 APP_COMMIT=46d7bb5`; import and `version.json`
checked before the swap. Healthy after about a minute; no traceback, no `/login?key=` line in the logs.

- **Smoke (read-only, no key):** `/api/version` = `v2.3.4 · 46d7bb5 · built 2026-12-09 21:57`; `/api/status` unchanged
  (`calendar_source` "Google Calendar (iCal)"); `/api/data` 5.4 s on the first call after the start (download and
  parse), then 0.56 s and 0.50 s end to end over the internet (was about 3.5 s every call); 7 events today, no calendar
  error; `/api/summary` same fields; `POST /api/task/revert` without the cookie 403; served `app.js` and `app.css` match
  the repo. Live Today pills at 360 and 412 px (Pixel 7 style emulation, no key, non-GET blocked): none cut, no page
  errors. Live counts are one digit today, so the full "Coming up" shows; the two-digit case is covered by
  `jstests/phone_overflow.test.js`. No write was made on the live site.
- **Images (server):** running `joplin-dashboard:local` = `6fbe7e39796a` (v2.3.4). Rollback `joplin-dashboard:prev` =
  `15a1862c98d6` (v2.3.3). The v2.3.2 image `cd554cb9a1fa` lost its tag when `:prev` moved: not a rollback target any
  more (rebuild from tag `v2.3.2` if ever needed).
- **Backups and cleanup (server):** settings backup `/home/plex/media/configs/joplin-dashboard.bak-20261209-2157`: remove
  on or after **2026-12-23**, with the other 2026-12-23 items (including `.bak-20261209-2138`).
- Rollback: `docs/DEPLOY.md` section 5 with `joplin-dashboard:prev` (keeps the `/shared` mount).

## v2.3.4 (2026-12-09): calendar parse cache, Today pills, screenshots kept local

Jason retested v2.3.3 on the phone: all passed.

- **Phone screenshots stay local.** `.gitignore` ignores `docs/screenshots/phone/*` except the committed stub-data set
  (`360x780-*`, `390x844-*`, `mobile1.jpg`, `mobile2.jpg`). The before/after set from v2.3.3 shows real client task
  titles and is only on the laptop.
- **Calendar cache.** `_calendar_events` keeps the parsed feed until the downloaded bytes change (sha256 of the
  download) and the expanded events until the feed or the day changes. Download still every `CAL_CACHE_SECONDS`. Colors
  are still matched on every read. Tests: hit, re-download with the same bytes (no re-parse), changed feed (re-parse,
  new events show), new day (re-expand only), colors follow settings. Measured locally on the real feed: cold 3.9 s,
  warm 0.24 s per build.
- **Today pills.** "Coming up" becomes "Next" only when a pill would be cut (`fitPills`, re-checked on resize and after
  fonts load), so all four fit with two-digit counts at 360 px; 390 px keeps "Coming up". The overflow test now runs with
  12 in every pill (stub iCal feed for Schedule) and checks the label per width.

## Deploy record (v2.3.3, 2026-12-09)

Live at `https://dash.glithero.icu`. Dashboard only; the `joplin` container was not touched. Tag `v2.3.3` (annotated,
pushed) is commit `2f68189`. rsync dry run listed only code (`.dockerignore`, `joplin_dashboard.py`, the test modules,
`static/app.css`, `app.js`, `index.html`, `logic.js`); checksums matched after the real run. Built with
`APP_VERSION=v2.3.3 APP_COMMIT=2f68189`; `import joplin_dashboard` ok and `version.json` checked before the swap. Healthy
after about a minute; logs show no traceback and no `/login?key=` line.

- **Smoke (read-only, no key):** `/api/version` = `v2.3.3 · 2f68189 · built 2026-12-09 21:38`; `/api/status` =
  `can_write false, auth_required true, calendar_configured true, calendar_source "Google Calendar (iCal)", joplin_host
  joplin:80`; `/api/data` 200, connected, 7 events today; `/api/summary` same fields as before; `POST /api/task/due` and
  `POST /api/task/revert` without the cookie return 403; served `app.js`, `app.css`, `logic.js` match the repo. Pixel 7
  emulation of the live page without the key (all non-GET requests blocked): title "fractional MedTech" not cut, "Synced
  21:39 · 1 min" on one line, Settings: Joplin Connected, Edit access Read-only (correct with no key), Calendar OK
  "Google Calendar (iCal) · 7 meetings today", card actions disabled with "Log in to edit", footer v2.3.3, no console
  errors, no failed requests. No write was made on the live site.
- **Not checked by me (needs your phone and key):** logged-in phone flow on the live site: icon row, Set date sheet,
  Undo above the nav, Settings scrolling with the address bar shown. Test on the ZZ note only.
- **Speed:** `/api/data` takes about 3.5 s per call: the iCal download is now cached (1.5 s to 0), but parsing the 5.8 MB
  feed takes about 2.7 s each time. Settings no longer depends on it (`/api/status`). Follow-up: cache the parsed calendar.
- **Images (server):** running `joplin-dashboard:local` = `15a1862c98d6` (v2.3.3). Rollback `joplin-dashboard:prev` =
  `cd554cb9a1fa` (v2.3.2). The v2.3.1 image `78e772d74e60` lost its tag when `:prev` moved: not a rollback target any
  more (rebuild from tag `v2.3.1` if ever needed).
- **Backups and cleanup (server):** settings backup `/home/plex/media/configs/joplin-dashboard.bak-20261209-2138`: remove
  on or after **2026-12-23**, with the other 2026-12-23 items. `task_changes.jsonl` appears in `/data` on the first write.
- **Screenshots:** the before/after set in `docs/screenshots/phone/` (before-*, after-*) is on the laptop, not committed:
  they show real task titles. Commit them only if you want them in the repo.
- **SBME task:** not changed. Still `due: 2026-12-15` from the 20:54:26 write.
- Rollback: `docs/DEPLOY.md` section 5 with `joplin-dashboard:prev` (keeps the `/shared` mount).

## v2.3.3 (2026-12-09): phone fixes (status, ghost tap, undo, card actions, scrolling, header)

Reported from Android Chrome on v2.3.2 (screenshots 20:54 and 20:56). Before/after screenshots: `docs/screenshots/phone/before-*` and `after-*`
(numbered by item). Tests: `jstests/phone_touch.test.js` (headless Chrome, touch events only, stub Joplin), new `logic.test.js`
cases, `SessionFactsTests`, `CalendarCacheTests` and `TaskRevertTests` in `test_dashboard.py`.

**Item 0, status contradictions (investigated first).**
- Server: nothing failed. Joplin logs 20:45-21:00 show no errors; full reads at 20:49:19, 20:56:03 and 20:58:49 succeeded;
  syncs at 20:50, 20:55:11 and 20:55:16 were ok. The dashboard itself logged nothing (gunicorn has no access log, and
  `/api/data` failures were not logged).
- The cookie was not lost: at 20:54:23 the phone opened a note view (`/api/note`), which needs the auth cookie.
- Cause: the page showed "unknown" as negative. Before the first `/api/data` answer (live it takes about 5 s, almost all
  of it the Google iCal download), Settings said Joplin "Not connected", Edit access "Read-only", Calendar feed
  "GCAL_ICAL_URL is not set", hid Sync now, and the dot was red. The 20:56:03 full read fits a page reload or tab restore.
  A first load that failed did the same, because the failure answer carried no `can_write`.
  Reproduced locally: `before-0-settings-while-loading.png`.
- Fix: `GET /api/status` (no Joplin, no calendar) gives write access, Joplin host and calendar source in milliseconds; a
  failed `/api/data` also carries them; the page keeps the last access the server stated (`Logic.accessFrom`), so a Joplin
  error never makes it read-only; unknown reads "Checking…" (`Logic.settingsRows`); loading dot is grey, not red. The
  calendar row names the source ("Google Calendar (iCal) · 7 meetings today", never the URL). The iCal download is cached
  `CAL_CACHE_SECONDS` (300; a failed download is not cached), so loads no longer wait about 5 s. `/api/data` failures are
  logged.
- Port discovery (v2.3.2) does not touch the server: `rediscover_joplin()` returns at once unless `JOPLIN_URL` is
  localhost. The live host is `joplin:80`.

**Item 1, ghost tap.**
- What was written: the only Joplin write after v2.3.2 went live was at 20:54:26 (GET and PUT on note "Tasks"
  `f94ff8dc…`). The SBME line (tid `cr7gyc`) now reads `due: 2026-12-15`. No second write followed, so no undo reached the
  server. `owner_changes.jsonl` only logs owner writes (last entry 16:21). The date was not touched in this round.
- Cause: in Coming up (and the Tasks tab), `.coming .card:hover .acts, .coming .card:focus-within .acts {display:flex}`
  applied on touch. The finger on ⋯ gave the card `:hover`/`:focus-within`, the "+1 day · Mon · Defer…" row appeared
  where ⋯ was, and the click that follows touchend was hit-tested after the layout shift, onto "+1 day". The SBME task
  (due Dec 14) was in Coming up. Reproduced with one touch tap in emulation (`before-1-pixel7-*`).
- Why Undo did not work: on the phone the Undo button sat under the bottom nav (z-index 30 vs 40). The tap opened Tasks.
  Error notes were under the nav too. Reproduced (`before-1-pixel7-undo-under-nav.png`).
- Fixes: hover reveal only with `(hover:hover) and (pointer:fine)`; one tap guard for every popup (menu, Settings, all
  sheets): a click inside counts only when its press started 300 ms or more after the popup opened
  (`Logic.tapAllowed`); menus open beside their button, never over it (`Logic.menuPlace`); Undo and notes sit above the
  nav; errors are announced and stay 8 s; a failed write puts the card back.
- Undo after the write: every change carries a change id. The server logs every task write and revert to
  `task_changes.jsonl` next to `settings.json` (and one line per write in `docker logs`). `POST /api/task/revert
  {change_id}` puts the old line back only where the line still reads as the change left it (409 otherwise, nothing
  written); twice is a no-op; native to-dos too. Undo stays on screen 8 s after the write, also for changes sent by
  beacon when the tab was hidden. A failed undo says "Undo failed: …".

**Item 2, card actions on the phone.** Icon row under each card (44 px, aria labels, long-press tooltip): +1 day, Set
date (sheet with Tomorrow, Mon, Next week, No date and the phone's date picker), Reassign or Assign (same flow), ⋯ (Next
Monday, Defer…, Open in Joplin). Done is the circle as before. Same 4 s held write and Undo. Swipes unchanged. Read-only:
the controls are dimmed and disabled with "Log in to edit"; a swipe says so.

**Item 3, Settings and sheets.** Settings scrolls inside itself between the header and the bottom nav, sized to the
visible viewport (`--vvh` from `visualViewport`, `dvh` fallback), and the page behind is locked while Settings or a
sheet is open. Every sheet checked at 360x780 with overflowing content (test). At 780 px tall the old panel happened to
fit, so it does not reproduce there (emulation has no address bar and 100vh equals the viewport); at 360x640 the old
panel ran 33 px under the nav and its footer could not be reached (`before-3-360x640-*`), fixed (`after-3-360x640-*`).
What it looks like with Android's address bar and font scaling is not verified in emulation.

**Item 4, header.** Phone status is one line, "Synced 21:31 · 5 s" (`Logic.syncStatusShort`, full text in the
tooltip). The title gets the full width; the icon buttons sit beside it only when it then fits, else on their own row
(`fitHeader`).

Also seen, not changed: at 360 px the "Coming up 10" pill truncates to "Coming up…" with two-digit counts.

## Deploy record (v2.3.2, 2026-12-09)

Live at `https://dash.glithero.icu`. Dashboard only; the `joplin` container was not touched. Tag `v2.3.2` (annotated,
pushed) is commit `43f1f71`. rsync sent the Dockerfile, `joplin_dashboard.py`, `test_dashboard.py` and three static files
(checksums matched). Built with `APP_VERSION=v2.3.2 APP_COMMIT=43f1f71`; `version.json` in the image checked before
the swap. Healthy after about a minute; logs clean; `/api/data` 200; `/api/version` returns `v2.3.2 · 43f1f71 · built
2026-12-09 19:53`. Jason confirmed the version shows correctly on the page.

- **Images (server):** running `joplin-dashboard:local` = `cd554cb9a1fa` (v2.3.2). Rollback `joplin-dashboard:prev` =
  `78e772d74e60` (v2.3.1). The v2.3.0 image `1406c2839158` lost its tag when `:prev` moved to v2.3.1: it is not a
  rollback target any more (rebuild from tag `v2.3.0` if ever needed).
- **Backups and cleanup (server):** settings backup `/home/plex/media/configs/joplin-dashboard.bak-20261209-1953`: remove
  on or after **2026-12-23**, with the other 2026-12-23 items.
- **Laptop:** Task Sync installed into `~/Applications/MeetingGui` with port discovery; previous copies kept as
  `joplin_task_sync.py.bak-20261209-195238` and `joplin_task_sync_gui.py.bak-20261209-195238`.
- Rollback: `docs/DEPLOY.md` section 5 with `joplin-dashboard:prev` (keeps the `/shared` mount).

## v2.3.2 (2026-12-09): version shown, Joplin port discovery

- **Version:** `docker build --build-arg APP_VERSION=<tag> --build-arg APP_COMMIT=<short sha> --build-arg
  APP_BUILT=<ISO time>` writes `/app/version.json` in the image (Dockerfile; no git at runtime). `load_version()`
  cleans it (tag must look like `vX.Y.Z`, else `dev`; commit hex or nothing; build time shown in TZ) and
  `GET /api/version` returns `version`, `commit`, `built`, `label` and nothing else. The page shows `label`
  ("v2.3.2 · 84584d9 · built 2026-12-09 19:36") small and muted at the foot of the Settings panel and as the title's
  tooltip. Without a tag: `dev · <commit>`; outside Docker: `dev`. DEPLOY.md step 0 gets TAG/COMMIT from git, step 3
  passes them, the smoke test checks them.
- **Joplin port discovery (laptop only):** when `JOPLIN_URL` is on localhost and a call is refused or the token is
  rejected (another Joplin instance holding the port), `rediscover_joplin()` checks the configured URL, then ports
  41184-41194: a port counts only if `/ping` answers `JoplinClipperServer` (the token is sent only after that) and
  `/folders` accepts the token. At most one scan per 30 s; the call is retried once on the new address and the
  address is logged (never the token). The server's `http://joplin:80` never scans. Task Sync has the same rule
  (`find_joplin` / `connect_joplin` in `joplin_task_sync.py`, also used by the GUI); it logs the address every run.
- **Open in Joplin:** already `joplin://x-callback-url/openNote?id=<id>` (app.js `joplinLink`, `/api/note` link);
  unchanged.

## Deploy record (v2.3.1, 2026-12-09)

Live at `https://dash.glithero.icu`. Dashboard only; the `joplin` container was not touched. Tag `v2.3.1` (annotated,
pushed) is commit `84584d9`. Only `static/app.js` and `static/logic.js` changed (rsync dry run, checksums matched).
Healthy after about a minute; logs clean; the live `logic.js` has `syncAge`.

- **Images (server):** running `joplin-dashboard:local` = `78e772d74e60` (v2.3.1). Rollback `joplin-dashboard:prev` =
  `1406c2839158` (v2.3.0). The v2.2.0 image `4212f51fb3e7` lost its tag when `:prev` moved to v2.3.0: it is not a
  rollback target any more (rebuild from tag `v2.2.0` if ever needed).
- **Backups and cleanup (server):** settings backup `/home/plex/media/configs/joplin-dashboard.bak-20261209-1936`: remove
  on or after **2026-12-23**, with the other 2026-12-23 items.
- Rollback: `docs/DEPLOY.md` section 5 with `joplin-dashboard:prev`, keeping the `-v .../joplin-shared:/shared` line.

## v2.3.1 (2026-12-09): server sync time with seconds and age

The status line reads `Server synced 19:31:19 · 12 s ago` (or `Server sync failed HH:MM:SS · ...`). The age is
`Logic.syncAge`: `N s ago` under a minute, then `N min ago`, `N h ago`, `N d ago`, never negative; the page repaints it
every 5 s while visible (`renderSync`), between the 15 s status polls. Dashboard only; the joplin container is unchanged.

## Deploy record (v2.3.0, 2026-12-09, server sync; smoke test passed)

Deployed by Claude per `docs/DEPLOY.md` "Server sync" A to C after Jason's OK. Tag `v2.3.0` (annotated, pushed) is
commit `9264169`. Jason rotated the Nextcloud app password first (new value in `joplin-config.json`, never read).

- **Headless Joplin:** new container `joplin` started 19:23 with the same env, network, entrypoint, command and no ports
  (checked by diff against `joplin-old`) plus the two mounts. First sync 19:23:31 to 19:23:34 `ok: true` with the new
  password; ETag polling runs (no warning). A Sync now trigger written as the dashboard user was taken in about 4 s and
  ran `starting (manual)` / `finished (manual, ok=true)`.
  - `joplin-old`: removed after the smoke test. Its empty anonymous `/sync` volume is left dangling (harmless).
  - DB backup: `/home/plex/media/configs/joplin-headless/data.bak-20261209-192257` (taken with the container stopped,
    `cmp` identical). Remove on or after **2026-12-23**.
  - Old container settings file `/home/plex/joplin-inspect-20261209-192257.json`: removed with `joplin-old`.
  - The image declares a `/sync` volume; the new container got a new anonymous one. Both old and new are empty (the
    sync target is Nextcloud), nothing to carry over.
  - Shared folder `/home/plex/media/configs/joplin-shared` (`drwxrws--- plex 10001`, created by Jason with sudo).
- **Dashboard:** `joplin-dashboard:local` = `1406c2839158` (v2.3.0), healthy after about a minute. Rollback
  `joplin-dashboard:prev` = `4212f51fb3e7` (v2.2.0). Settings backup
  `/home/plex/media/configs/joplin-dashboard.bak-20261209-1925`: remove on or after **2026-12-23**, with
  `docker rmi joplin-dashboard:prev`.
- **Checks run:** `/api/sync-status` `available: true`; `POST /api/sync-now` without login 403; `/api/summary` fields
  unchanged; logs: 0 lines with `password`, `sync.5.` or `user:pass@` in `joplin`, 0 `key=`/`token=` in the dashboard
  (the 8 `token=` lines in `joplin` are the known upstream clipper request lines).
- **Smoke test (Jason):** passed: header status, Sync now, private window without the button, and a ZZ edit in
  desktop Joplin appeared on its own in about 30 to 50 s with `starting (change)` in the joplin log (covers A6).
  `joplin-old` and its inspect file were removed afterwards.

## Server sync round (built 2026-12-09, deployed as v2.3.0)

Goal: an edit synced from desktop or phone Joplin shows on the dashboard in about 30 s with no manual step, plus a
Sync now button and visible server sync status. Before: the headless Joplin synced blind every 300 s and nothing showed
when.

- **Manual check first (done):** the Nextcloud Joplin folder's ETag (PROPFIND Depth 0) changed when desktop Joplin
  synced a ZZ note edit (desktop edit 18:36:03, desktop sync 18:36:18 to 18:36:23, ETag changed by 18:36:26), and it did
  not change during the headless Joplin's own download-only sync at 18:37:58 (it stayed the same for the 2.5 minutes
  watched). So no-op syncs do not retrigger. The test edit was reverted (body identical to before).
- **Sync loop:** `headless-joplin/joplin-sync-run` (bash, runs as `node` under s6), mounted read-only over the image's
  `joplin-sync/run`. Trigger file every 5 s, ETag every 15 s, safety sync every `sync.interval` (300 s; 0 still means off,
  like the image). One sync at a time; a trigger or ETag change during a sync gets one more sync right after (the ETag is
  read before and after each sync; follow-ups capped at 3 in a row). E2EE decrypt step kept from the image. Only for
  `sync.target` 5 (WebDAV/Nextcloud); other targets get the timer only. Same `net.ignoreTlsErrors` (`-k`) and login as
  Joplin. The curl login line is built by jq from the config files and piped to curl, so the password is never in a
  variable, argument or log line, even under `bash -x` (tested); Joplin output is passed through a redactor (`token=`,
  `user:pass@`, `password=`). After each sync it writes `/shared/last-sync.json` (`finished_at`, `started_at`, `reason`
  change/timer/manual/startup, `ok`, `fetched`, `updated`, `counts`, `summary`, `error`) atomically, mode 644.
- **Dashboard:** `GET /api/sync-status` (anyone; cleans and caps the file's values; `available: false` when absent),
  `POST /api/sync-now` (write guard: login cookie and same Origin; writes `/shared/sync-now`; 503 when the folder is
  missing). Header: `· Server synced HH:MM`, amber dot and bold when older than 10 min or the last sync failed
  (`Server sync failed HH:MM`, error in the tooltip). Sync now button (cloud icon) next to Refresh, only when logged in,
  not read-only and the server reports status: shows `Syncing…`, polls every 2 s, done when a sync that started after the
  request has finished and the trigger is gone, then re-reads data and notes `Server synced` or the error; 60 s timeout
  message. Auto-refresh: `/api/sync-status` every 15 s (and on tab show); data is re-read only when `finished_at` is later
  than the sync the screen came from, through the same `AR` busy rules. While the status is available the old
  `refresh_seconds` timer steps aside (the server syncs at least every 5 min, so data is never older than that);
  `refresh_seconds: 0` still turns auto-refresh off; without the shared folder the old timer works as before. Pure parts
  in `logic.js`: `syncStatusView`, `syncAdvanced`, `syncNowStep`, `syncNowMessage`, `autoRefreshMs`.
- **Also fixed:** `ParserParityTests` had been red since Task Sync commit ab9b9ee (Task Sync now reads `*`/`+` bullets
  and `[X]`, which Joplin's Rich Text editor can save). `task_parser.TASK_RE`, `task_edit.LINE_RE` and the merge
  done-count now accept the same, and edits keep the line's own bullet and mark (tests added).
- **Tests:** `headless-joplin/check.sh` (17 tests: fake `joplin`, scripted ETags, fake `curl`; change triggers, no change
  does not, trigger file, safety net, no overlap, follow-up after a change or trigger during a sync, cap, status file ok
  and error, missing shared folder, config merge, interval 0, other targets, password never in argv/logs/trace). Dashboard
  `check.sh`: Python 267 tests (9 sync, 2 Rich Text line, 4 editor), node 178 tests (7 sync logic, plus a headless-Chrome test: header status, Sync now with a fake loop answering the trigger, re-read and amber after a new failed sync; a mutation that stops the re-read makes it fail). The overflow test's flaky temp-folder cleanup (Chrome still writing its profile) no longer fails the run. A smoke run of the loop in
  the live container with a fake `joplin` (files under its `/tmp`, removed after) read the real ETag; no real sync and no
  deploy.
- **Latency:** desktop syncs about 15 s after an edit; the server checks every 15 s and syncs in 2 to 3 s; the page checks
  every 15 s. Typical about 30 s, worst about 50 s. The phone depends on when the phone app syncs.
- **Deploy:** `docs/DEPLOY.md`, section "Server sync". Deployed as v2.3.0, see the deploy record above.

## Tasks tab round (built, awaiting review, not deployed)

Triggered by: bulk assign to Jason looked like it removed Jason from People/Hide/Merge. Diagnosis: nothing was removed; the lists always left out `ME` (`o !== me`). Settings were untouched (`hidden_owners` and `owner_aliases` are absent on the server). The 88-line batch changed only the owner text; the log is the record of the overwritten placeholders ("Speaker 1/2", "Not identified", "Consultant", no owner).

- People tab replaced by **Tasks** (Due | Notebook | Person, search, folding sections). `#people` redirects to `#tasks`. Details in TECH-DESIGN.md. `Logic.peopleGroups` is gone; `Logic.tasksModel`, `dueGroup`, `searchTasks`, `viewFromHash`, `taskGroup`, `toggleClosed` are new.
- Hide and Merge lists include Jason (`Logic.peopleList(tasks, hidden, extra, stats)`; the `me` argument was dropped).
- Bulk assign preview shows the owner text it overwrites, grouped, with ticks (`owner_bulk.group_placeholders`, `task_edit.owner_text`, `exclude` on apply). Unticked lines are not written or logged.
- Look-alike rule tightened (`alikeTokens` in `similarOwners`).
- Also fixed: the "Nothing to assign" chip showed on every owner (`#bulkAssign[hidden]` had no rule).
- Siva: the live data has no "Shiva" owner; "Siva" already had 21 tasks. The 16:37 reassign (note "Meeting Notes - 2026-12-04 14:30", notebook Causality, tid `smnupp`) used the existing spelling. Nothing to merge unless Jason says otherwise.
- Not run on the server. Deploy steps: `docs/DEPLOY.md`.

## Schedule states (Today)

`Logic.scheduleModel(events, nowH)` (pure, fixed-clock tests) and `renderSchedule()` in app.js. Past (end <= now): 55% opacity. Current (start <= now < end, every overlap): opaque fill `color-mix(accent 12%, card)` with a Now badge and "ends in N min". Next (first timed event starting after now, shown even when something is current): accent outline and "Next · in N min" ("1 h 20 min" past an hour). Now line: thin accent line with the time, between events at the current moment or across the current event at its proportional height; at the bottom after the last event; none when there are only all-day events. All-day events and blocks of 6 hours or more (`LONG_BLOCK_H`) never get the Current fill or Next; they show "All day" / "Ongoing". Repaints every minute (15 s check, skipped while the tab is hidden, catches up on show). Phone: the Schedule section scrolls the current or next event into view once per visit. Contrast: the fill is opaque, so glass levels do not change it; a test checks ink and body text on it and the badge pair in all four themes.

## Deploy record (v2.2.0, 2026-12-09)

Live at `https://dash.glithero.icu`. Deployed after Jason's local checks (Schedule states confirmed; auto-refresh to be checked on the server by watching the "fetched" time advance). Tag `v2.2.0` (annotated, pushed) is commit `2f0a990` on `main`. Container reached `healthy` after about a minute; logs clean; `/api/data` returns `refresh_seconds: 300`. Smoke test: Jason.

- **Images (server):** running `joplin-dashboard:local` = `4212f51fb3e7` (v2.2.0). Rollback `joplin-dashboard:prev` = `6783693c42fb` (v2.1.0). The v2.0.0 image `d7df136a3ea3` was untagged by this swap and is no longer listed. To go back further, rebuild from tag `v2.0.0`.
- **Backups and cleanup (server):**
  - `joplin-dashboard.bak-20261209-b/` (settings, taken before this deploy) and `joplin-dashboard.bak-20261209/`: remove on or after **2026-12-23**.
  - `joplin-dashboard.bak-20261207-214607/`, `/home/plex/media/configs/joplin-headless/data/database.sqlite.bak-20261207-214607` and `/home/plex/apps/JoplinDashboard/_old-20261207`: remove on or after **2026-12-21**.
  - `docker rmi joplin-dashboard:prev` after a few days of v2.2.0, with the 2026-12-23 cleanup.
- Rollback: the `docker run` in `docs/DEPLOY.md` section 5 with `joplin-dashboard:prev`. Settings are unchanged by this release (the new `refresh_seconds` key is optional).
- Auto-refresh details are in the section below.

## Deploy record (v2.1.0, 2026-12-09)

Live at `https://dash.glithero.icu`. Smoke tests passed (Jason): Tasks tab, Hide/Merge lists, look-alike warnings, Schedule states. No rollback. Tag `v2.1.0` (annotated, pushed) is commit `e59f671`.

- **Images (server) at that deploy:** `:local` = `6783693c42fb` (v2.1.0), `:prev` = `d7df136a3ea3` (v2.0.0). Superseded by the v2.2.0 record above. The pre-redesign v1 image `3ae6aad782e6` is gone: `docker images -a` on 2026-12-09 shows no image with that ID, tagged or untagged (the `prev` tag was moved to v2.0.0 at this deploy, and nothing kept v1). Going back to v1 would mean rebuilding it from the git history before v2.0.0.
- **Backups and cleanup (server):**
  - `/home/plex/media/configs/joplin-dashboard.bak-20261209/` (settings, taken before this deploy): remove on or after **2026-12-23**.
  - `/home/plex/media/configs/joplin-dashboard.bak-20261207-214607/`, `/home/plex/media/configs/joplin-headless/data/database.sqlite.bak-20261207-214607` and `/home/plex/apps/JoplinDashboard/_old-20261207`: remove on or after **2026-12-21**.
  - Image `joplin-dashboard:prev` (v2.0.0): `docker rmi joplin-dashboard:prev` after a few days of v2.1.0, with the 2026-12-23 cleanup.

## Auto-refresh (v2.2.0, deployed)

The page re-fetches tasks and calendar (`/api/data?refresh=1`) every `refresh_seconds` from `settings.json` (default 300; 0 turns it off; kept between 30 and 3600; junk means 300). The server sends the value with the data (`refresh_seconds`), so editing the file needs no redeploy, only a page load. To edit by hand on the server: `/home/plex/media/configs/joplin-dashboard/settings.json`; the notebook-colors editor keeps the key when it saves.

- Logic is `Logic.createAutoRefresh` (pure, injected clock and timers); the page wires it as `AR` in `app.js`. A check runs every 5 s; a refresh is due one interval after the last attempt.
- Skipped, and run on the first check after it ends: a load under way, the undo countdown (held change or Undo button), a drag, Select mode, any sheet, the settings panel or a menu.
- Hidden tab: no refresh. On return it refreshes at once if the last good data is older than the interval.
- Only the data changes: filters, tab, Group by, folded sections and the Board week are not touched.
- Failure: `Logic.loadResult` keeps the last good data on screen; the dot goes amber with "Refresh failed · last good HH:MM" (`Logic.connStatus`), the banner shows the reason, and the retry is one interval later. A manual Refresh restarts the cycle.
- Local test: put `"refresh_seconds": 30` in the local `settings.json`, open the page, change a task in Joplin, wait about 35 s. Stop Joplin to see the amber dot; start it again and the next cycle clears it.

## Deploy record (v2.0.0, 2026-12-07)

Live at `https://dash.glithero.icu`. Smoke tests passed on desktop and phone (Jason): ZZ done and undo, writes reached Joplin through the headless sync, Firefox without the cookie shows READ-ONLY, Home Assistant `sensor.joplin_dashboard_summary` updating, docker logs clean. No rollback.

- **Git:** `redesign` fast-forwarded into `main`; tag `v2.0.0` on `f3701b1`. Later commits on `main` only change `docs/DEPLOY.md` (rsync filter fixes). `redesign` branch kept.
- **Images (server) at that deploy:** `:local` = `d7df136a3ea3`, `:prev` = `3ae6aad782e6` (the pre-redesign build). Superseded by the v2.1.0 record above.
- **Container:** same as before: network `joplin`, `--env-file /home/plex/media/configs/joplin-dashboard.env`, `-v /home/plex/media/configs/joplin-dashboard:/data`, `-p 5050:5050`, `unless-stopped`.
- **Backups (server), keep until 2026-12-21:**
  - `/home/plex/media/configs/joplin-dashboard.bak-20261207-214607/` (settings.json)
  - `/home/plex/media/configs/joplin-headless/data/database.sqlite.bak-20261207-214607` (23,113,728 bytes, integrity ok, 555 notes; made with Python's sqlite3 backup API because the host has no `sqlite3` CLI)
  - Image `joplin-dashboard:prev`.
  - On or after 2026-12-21: `docker rmi joplin-dashboard:prev`, delete the two backups above, and `rm -r /home/plex/apps/JoplinDashboard/_old-20261207` if nothing was missed.
- **Old files moved aside (not deleted):** `/home/plex/apps/JoplinDashboard/_old-20261207/` holds `dashboard.html`, `settings.json`, `settings.json.bak-20260723`, `memory/`. The container mounts only `/data` and has none of them in `/app`; live settings are `/data/settings.json`.
- **Deploy lessons (already in `docs/DEPLOY.md`):** `rsync --files-from` ignores `--exclude` and `--delete`, so the file list is filtered with `grep -v` using exact names; the first attempt dropped `done_snapshot.py` because the pattern was too loose, and the build failed before the swap.
- The server's `/data` now also has `done_snapshot.json` (written by the app).

## Test on your phone over the LAN

The default bind stays 127.0.0.1. For a phone test on the same Wi-Fi, run the server in the foreground with an explicit bind (stop the normal one first so the port is free):

```
cd joplin-dashboard
BIND_HOST=0.0.0.0 PORT=5050 .venv/bin/python joplin_dashboard.py
```

On Fedora open the port for the session only: `sudo firewall-cmd --add-port=5050/tcp` (it is gone after a reload or reboot; do not use `--permanent`). Find the PC's LAN address with `hostname -I`. On the phone open `http://<LAN-IP>:5050/` to read; to edit, open `http://<LAN-IP>:5050/login?key=<DASHBOARD_KEY>` once (it sets the cookie, then use the plain URL). The key is in a plain-HTTP URL, so only do this on a network you trust, and stop the server when you are done. Writes need the same host name in the page and the request, so always use the same `<LAN-IP>` URL, not localhost, on the phone.

## Run locally

```
cd joplin-dashboard
./launch_dashboard.sh          # creates .venv and installs requirements on first run, serves on port 5050
./check.sh                     # full gate
```

Needs `.env` (see `.env.example`: `JOPLIN_TOKEN`, `JOPLIN_URL`, optional `DASHBOARD_KEY`, `GCAL_ICAL_URL`, `PORT`). Open `http://localhost:5050`. With `DASHBOARD_KEY` set, open the key link once per device to get write access.

Files next to `settings.json` (all git-ignored or local, never commit them):

- `settings.json`: notebook colors, branding, hidden owners, owner aliases. Path from `SETTINGS_FILE`.
- `owner_changes.jsonl`: append-only log of every owner write (single and bulk), used later for merge undo. Path from `OWNER_LOG`.
- `done_snapshot.json`: "done today" snapshot.
- Also `themes/`, `branding/`, uploaded background (`THEMES_DIR`, `BRANDING_DIR`).

## Testing rule

Every write test (manual or e2e) goes against the "ZZ Dashboard test" note in the ZZ Test notebook, never real notes. Automated tests use `FakeJoplin`. No merge is ever run on real notes.

## Remaining plan

1. **T20 and the Board/Plan round: built, awaiting Jason's review.** Never run a merge on real notes; test on the ZZ note first.
2. **T21: built, awaiting review.**
3. **T22: reviewed on Android, with the fixes above.**
4. **T23: built, awaiting review.**
5. **Deploy:** `docs/DEPLOY.md` (from runbook Step 3). Not run; waits for Jason's go.
6. **Later:** Step 4, move Joplin Task Sync onto the server and share `task_parser` / `task_edit` with it.

## Open issues

- The headless Joplin's `docker logs` show Web Clipper API request lines that include `token=` (the dashboard's Joplin
  API token). Logs stay on the server, but treat `docker logs joplin` output as sensitive until this is addressed
  (upstream logging, not changed in the server sync round).

Older: Undo note: the first Undo that restored nothing was most likely Joplin's editor adding a trailing non-breaking space to the merged line (seen in the log), so the exact-line match failed. Undo and merge-apply now match ignoring space differences and keep the line's trailing space. a (cards stale after Select batch), b (owner picker scoped to notebook) and c (due remark in its own parens) are fixed. For a the cause was not reproduced against a live server: the fix patches the cards at once after a batch, queues a forced reload if one is already running, and clears a stuck drag flag. If cards still go stale on the device, check the browser console and `/api/data?refresh=1` output.

## Notes

- Straight apostrophes, no em dashes, plain short UI copy. Commits carry the task ID.
- Dev scratch tools (stub Joplin, headless Chrome scripts) were in the session scratchpad and are not in the repo.
