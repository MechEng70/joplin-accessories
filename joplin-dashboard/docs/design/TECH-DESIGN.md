# Round 2: themes, owners, People tab, phone rules

Branch `redesign`. Builds on T1-T10 (see `docs/dash-redesign-runbook.md`). Flask backend, plain JS frontend (`static/app.js`, pure logic in `static/logic.js`), tests via `python -m unittest` and `node --test`, gate is `./check.sh`.

## Decisions already made by the brief
Tokens in CSS custom properties, themes as JSON, three shipped themes, background modes (solid default / gradient / image), glass off by default on phone, owner rewrite at the source in Joplin, one confirm before any bulk write, undo from a log.

## A. Theme system (item 0)

**Tokens.** Flat JSON, keys are CSS custom property names without `--`. Required groups:
- color: `bg`, `panel`, `card`, `ink`, `body`, `mute`, `rule`, `accent`, `accent-ink`, `red`, `amber`, `ok`, `header-bg`, `header-ink`
- type: `font-text`, `font-display`, `font-num`, `display-weight`
- shape: `radius-card`, `radius-panel`, `radius-chip`, `border-w`, `shadow-card`, `shadow-panel`, `glow` (accent glow used on borders/focus)
- glass: `glass-bg` (panel fill, rgba), `glass-blur` (px, used only when glass on), `glass-border`
- background defaults: `bg-solid`, `bg-grad-a`, `bg-grad-b`

Theme file: `{"name": "...", "id": "...", "scheme": "light|dark", "tokens": {...}}`. Built-ins in `static/themes/` (brand-light, brand-dark, orbit). Custom: any `*.json` in `/data/themes/` (env `THEMES_DIR`, default `./data/themes` for laptop).

**Server** (`themes.py`, pure): `validate_theme(obj) -> (theme|None, warnings)`. Checks required keys, value shapes (hex/rgba for colors, length units, safe font stacks, no `url(`, `;`, `{`, `}` in any value so a theme can never inject CSS). `GET /api/themes` returns built-ins + valid custom + `warnings: [{file, problem}]`. Bad file: skipped, warning shown in Appearance, logged, page unaffected.

**Client.** `theme.js` (new, thin DOM) applies tokens with `documentElement.style.setProperty`. Pure helpers go in `logic.js`: `contrast(a,b)`, `readableText(bg)`, `effectiveTokens(theme, prefs)`. No hard-coded colors left in `app.css`/`app.js` (grep check in `check.sh`: fails on `#[0-9a-f]{3,8}` or `rgb(` outside `static/themes/` and the `:root` fallback block).

**Contrast.** Pairs tested against WCAG AA 4.5:1: ink/bg, body/bg, ink/card, body/card, mute/bg (mute must hit 4.5 too), accent-ink/accent. Unit test loads every JSON in `static/themes/` and asserts. For a user-picked background: compute contrast of theme `ink` against the picked color; if below 4.5, the picker shows a warning and text tokens switch to light or dark automatically (`readableText`). Gradient: check both stops. Image: check against theme bg color, since tint blends the image toward it; hint shown when tint < 40%.

**Background.** One fixed `#bgLayer` (position:fixed; inset:0; z-index:-1) holds solid, gradient or image. No `background-attachment: fixed` anywhere (iOS). Image mode adds a tint overlay in the same layer: `linear-gradient(rgb(bg / tint), rgb(bg / tint))` over the image, optional `filter: blur(12px)` on the image child only. Default: solid, theme's `bg-solid`. Nothing is loaded unless the user picks an image.

**Upload.** `POST /api/themes/background` (write auth, same-origin check). Accept jpg/png/webp by magic bytes, not by extension or declared MIME. Max 3 MB (checked while reading, `MAX_CONTENT_LENGTH` for that route). Saved as `/data/themes/bg-<sha256[:16]>.<ext>`; `GET /api/themes/bg/<name>` serves it (name regex `^bg-[0-9a-f]{16}\.(jpg|png|webp)$`, no path traversal). `DELETE /api/themes/background/<name>`. Phone file input uses `accept="image/*"`; jpg/png/webp enforced server side (HEIC is rejected with a clear message).

**Per-device prefs** (localStorage `dashPrefs`): `theme`, `accent`, `bgMode`, `bgSolid`, `bgGradA/B`, `bgImage`, `tint` (70), `blurImg`, `glass` (off|low|high; default low desktop, off phone when unset), `density`, `nav` (tabs|sidebar), plus existing `zoom`, `hide`. Auto theme (follow OS) stays as an option and picks Brand Light/Dark.

**Glass.** `backdrop-filter` only on major panels: header, sidebar, settings panel, sheets, Today hero and KPI strip. Never on cards. `[data-glass=off]` and `prefers-reduced-motion` set `--glass-blur:0px` and use an opaque `--panel` fill so text contrast does not depend on the backdrop. Low = blur 8px, high = 18px.

**Density.** `[data-density=compact]` scales `--pad`, `--gap`, card padding tokens.

**Sidebar.** `>1000px` and `nav=sidebar`: left rail with Today, Board, Tasks; top tabs hidden. CSS-only switch via `data-nav`, so phone can never show it.

## B. Owners (items 1-3, 5-7)

**Bug 1 hypotheses** (to be reproduced with a failing test first, T15): (a) Today only lists tasks due today, so any owner whose tasks are later shows empty; phone Board opens on the Today bucket; (b) Plan shows Backlog + current week only, so tasks due after Sunday appear nowhere; (c) chip counts ignore the notebook filter; (d) `owner_key` collapses "Jason & Katie" to Jason, so Katie loses shared tasks. Fix target: pure function `Logic.partition(tasks, today)` returns every open task in exactly one of overdue / today / tomorrow / week / later / nodate; chip counts and every view use it. Proposed view behavior (needs your OK): Board is complete. Plan gets a "Later" lane after Sunday. Today shows Overdue + due today for the selected owner, with a footer "N later, see Board".

**Owner model.** Server returns `owners` (display names after alias map) and `owners_raw` per task. Split on `&`, `/`, ` and `. Shared owner "Jason & Katie" counts for both. Jason key stays "Jason" (any token equal to Jason). Hidden owners (settings.json `hidden_owners`) are removed from chips only. Alias map (`owner_aliases`, name -> canonical, case-insensitive) applied at read time only.

**Chips.** Everyone, Jason, Unassigned, top 8 others by open count, More...

**Unassigned** is its own owner: no `Owner:` field, or an empty one. Task shape on write: `(Owner: Name, due: ...)`. Assign writes `Owner: Name` first inside the existing parenthetical, or appends `(Owner: Name)` if none, keeping `due:` and tid. Prefix-style owners (`**Name:**`, `Name:`) are read-only sources; they cannot be merged by rewriting and are handled by the alias map instead (flag in preview).

**Write path.** Everything reuses `_task_write_locked` (re-read note, verify line, 409, SQLITE_BUSY retry, write lock). New ops in `task_edit.py`: `set_owner(line, name)`, `replace_owner_token(line, old_names, new)`. Single Assign goes through the pending queue (4 s undo, 409 refresh).

**Bulk.** Server never writes a bulk in one request. Flow:
1. `POST /api/owners/plan` `{from:[...], to}` or `{assign_to, task_ids}` returns `{merge_id, lines, notes, examples[3], items:[{note_id, note_title, count}]}`. No writes.
2. Client confirm sheet. On confirm it loops `POST /api/owners/apply` `{merge_id, note_id}` one note at a time (progress bar). Server re-reads the note, rewrites only matching lines, logs each, returns `{changed, skipped:[{line, reason}]}`.
3. Skipped lines listed at the end.
4. `POST /api/owners/undo` `{merge_id?}` (default: last) replays the log in reverse per note, only where the line still equals `new_line`; otherwise skipped and listed.

Plans are re-derived server-side from `merge_id` + note (plan stored in memory with TTL, or recomputed from the same params; apply never trusts line text from the client).

**Log.** `/data/owner_changes.jsonl`, one JSON per line: `{merge_id, kind: merge|assign|undo, ts, note_id, old_line, new_line}`. Append and fsync per line. Rotation not needed at this size.

**Merge token rule.** Inside `(Owner: A & B, due: ...)` split into tokens, compare case-insensitively and trimmed, replace matching tokens, rejoin with the original separators, drop duplicates ("Katie & Katie Pitz" -> "Katie Pitz"). Open and done lines both, including `- [x]`. Scope is every note the task source reads (same exclusions as today).

## C. Views (items 4, 5, 6, 8)

- **Open in Joplin.** Card title / ↗ icon. Desktop: `joplin://x-callback-url/openNote?id=<id>`. Phone: read-only sheet from `GET /api/note/<id>` (title, body, line number of the task by tid or text), highlighted line, "Copy Joplin link". Body is rendered as text (escaped), never as HTML.
- **Tasks tab** (replaces People; `#people` redirects to `#tasks`). Every open task that matches the owner and notebook filters (`Logic.filterTasks`, the same filter as the header tiles, chips and Board) and the search box (task text), whatever its date. `Logic.tasksModel(tasks, today, {group, owner, nb, q, me})` returns `{total, sections}`; every list is oldest due first, no date last. Group by is a segmented control, default Due, kept per device (`dashPrefs.tkGroup`):
  - *Due:* Overdue, Today, This week (tomorrow to Sunday), Later (after Sunday), No date. Overdue and Today equal the header tiles; Today + This week equals the This week tile.
  - *Notebook:* one section per notebook, A to Z, with its color dot.
  - *Person:* one section per owner, Jason first then A to Z (Unassigned sorts with the rest). A shared task is under each named owner and counted once in `total` (the chip rule). With an owner chip picked, only that person's section. Hidden owners are not skipped here, so every task is somewhere.
  - Sections fold with a count; folded ids are kept per device (`dashPrefs.tkClosed`, ids `group:key`).
  - Rows are the normal cards: Done circle, text, due chip (red when overdue, always shown), notebook dot and path, owners, Defer, Reassign and the menu. Select mode and Assign all shown act on what is listed (`visible()`, search included). Phone: one column, actions in the menu.
  - Settings > People: the Hide and Merge lists include Jason (`Logic.peopleList` has no self filter).
  - Bulk assign preview: lines whose owner text counts as Unassigned (`task_parser._UNASSIGNED_OWNERS`) are listed as written, grouped by that text (`(no owner)` when the line has none), each with a tick. `/api/owners/plan` returns `placeholders`; `/api/owners/apply` takes `exclude` (list of `note_id:tid`), which can only leave planned lines out.
  - Look-alike names: names of 4+ letters that differ by one inserted, dropped or changed letter (Siva/Shiva), or share the first three letters and differ by two edits (Katie/Katy), get the "looks like" warning in Reassign, Add a person and bulk assign. Any name part counts, so Siva also matches Shiva Kumar.
- **Person header** (Today/Board): "Katie Pitz · 8 open, 2 overdue" when a person chip is active.
- **Today.** Greeting + live clock (1 s tick, paused when tab hidden) + date; KPI strip (Due today, This week, Overdue, Done today, Unassigned) each clickable and applying a view+filter; Highest-impact card for Jason (oldest overdue, then due today, then soonest) with Done and Defer. `Logic.highestImpact(tasks, today)`.

## D. Phone (<700px)
Per brief. Card actions: Done and +1 day inline; ⋯ menu holds Mon, Defer..., Assign..., Open in Joplin. Settings > Appearance, Settings > People, Assign picker and every confirm are full-screen sheets (reuse the notebook-colors sheet component). KPI strip is a horizontal scroller marked `data-noswipe`. Tabs in one row (4 equal). All targets >= 44px. Verified at 390px in Brand Light and Orbit (dark) via Chrome tools, screenshots in `docs/design/shots/`.

## E. Risks
- Bulk writes to real notes. Mitigated: preview first, one note at a time, verify before write, log, undo. Tests use a fake Joplin.
- Theme JSON is user input. Mitigated by value whitelist, no raw CSS.
- Image upload: magic-byte sniff, size cap, hash name, fixed dir, same auth as other writes.
- Backdrop-filter cost on low-end phones: off by default there.
- Cormorant Garamond must be downloaded and vendored (OFL license file alongside, like Inter). Needs network once.

## F. Open questions (defaults used unless you object)
1. Today/Board semantics for non-Jason owners (A, bug 1). Default: as proposed above.
2. Prefix-style owners cannot be merged by rewriting. Default: alias map only, noted in preview.
3. Gate: this repo uses `./check.sh` (no npm, no Prettier/ESLint/Snyk today). Default: keep `check.sh`, add the no-hard-coded-color grep, add `snyk code test` only if the CLI is installed.

## G. Board and Plan are one view (fixes before T21)

The Plan tab is gone. Tabs are Today, Board, Tasks (was People); `#plan` redirects to `#board`, `#people` to `#tasks`. The Board has Plan's week navigation.

**Toolbar.** Left: `‹ This week ›` (‹ disabled on the current week, nothing earlier than the current week can be shown or jumped to), the Overdue toggle, the title "Week of Dec 7 – 13". Right: Jump to date, Expand week, Show weekend, Later. Toggles are per device (`dashPrefs`: `bdOverdue`, `expand`, `weekend`, `bdLater`), the same on every week. Overdue and Expand week default ON (an unset pref means on). On: filled accent with a check. Off: outline. `aria-pressed` on all four.

**Columns** (`Logic.boardColumns(today, wk, opts)`): Overdue | days of the viewed week | Later.
- Overdue: open tasks due before today only. Pinned on every week. A card can be dragged from it into any day, including a day of a later week.
- Days: Mon to Fri, plus Sat and Sun when Show weekend is on or that day has tasks in the current filter. On the current week days before today are left out. Today is labeled Today, tomorrow Tomorrow, others by weekday and date. Today always shows.
- Later has labeled sections: After this week (due after the viewed week, by date), No date, and Before this week (only when a later week is viewed: tasks due between today and that week, so nothing disappears). Cards in Later always show the full due date ("Fri, Dec 11").
- Every task is in exactly one place for any week viewed (`Logic.boardKey(due, today, wk)`, tested over many weeks and dates).

**Drops** write through the same path as before (one task line, 4 s undo, 409 check): onto a day sets that date; onto After this week sets the Monday after the viewed week; onto No date clears the date; Before this week and Overdue take no drops.

**Layout** (`Logic.boardTracks`, `trackTemplate`). Columns are `minmax(168px, 560px)`, left aligned, never stretched past 560px. Expand week ON: every shown day is a full column, empty or not; if they do not fit at 168px the board scrolls sideways. Expand week OFF: empty days (never Today, never one the user opened) collapse to 56px rails only when full columns would not fit, furthest day first; if that is still not enough, columns narrow to a 100px floor so the board does not scroll. Limit: with Show weekend on and 5 or more busy days the floor does not fit below about 1100px, so that case scrolls. Rails stay drop targets and open while a card is dragged over them. Below 900px: phone layout, one column at a time, with the week arrows at the start of the pill row. Columns under 240px move card actions into a ... menu.

**Page text backing.** Text directly on the background (summary line, toolbar, week title, hints, empty states) gets a glass backing whose opacity is `--ga-bg`, computed in `Logic.appearance` (at least 35% on a gradient or glow, raised in 5% steps until the theme text is AA over every backdrop color). User colors and text colors are never changed. If a user-picked color needs more than 60%, Appearance shows what fails ("Summary line, toolbar and hints over the top of your gradient are hard to read.") with Fix it (apply the full backing) and Keep my colors (dismiss, remembered per color set in `dashPrefs.contrast`).

**Initials circles.** `Logic.personHue(name)` hashes the normalized name into 8 palette colors (`--av-1..8`, light-dark pairs in the fallback token block; tests check AA for the initials and 3:1 against card and panel in every theme). Unassigned gets a neutral dashed circle. Used on name pills (People settings, Merge, Hide, Reassign, Everyone else), the owner chips and People headers.

## H. Today view and header tiles (T21, revised)

**Header.** Between the title block and the tabs, on every tab, four compact tiles (number + label): Due today, Overdue (red), Due this week, Unassigned (`Logic.kpis`). They sit in the header so the numbers are always in view; the line under the title is only the date. Phone: one horizontally scrolling row under the title. Click behavior is `Logic.kpiTarget`: on Today the first two scroll to their column, the rest open the Board (current week, with the filter the tile names).

**Summary line.** On Today it starts with the greeting: "Good evening, Jason · 103 open, 2 overdue". Nothing else sits above the columns.

**Columns** (`Logic.todayModel`): Schedule (calendar events only) | Due today | Overdue | Coming up. Counts: Due today = Due today tile = Board Today column; Overdue = Overdue tile = Board Overdue column. A task is never shown twice and every column's count equals its cards. The Highest-impact task stays in its own column (Overdue or Due today), sorted first, with a "Start here" badge and its reason; there is no badge if it is neither. Undated or later tasks are Board only. Wide: 4 columns; mid widths: Due today and Overdue over Schedule and Coming up; phone: one section at a time with a pill row.

**Highest impact** ranks by tier (overdue, due today, later this week, dated later, undated), then days overdue, then number of owners, then due date, then title. Tune it in `Logic.highestImpact`.

## I. Phone layout (T22)

At 700px and below: compact header (title, refresh, gear; tiles in one scroll row; connection shown as a dot), bottom nav with icons and labels (fixed, safe-area aware), one filter row (owner, notebook, ⋯ with Select), a one-line summary. Below 900px the Board is one column at a time: toolbar row `‹ Week of … ›` plus a filter button that opens a sheet (Overdue, Expand week, Show weekend, Later, Jump to date), a pill row (Overdue only when on and non-empty, red). Cards keep Done visible and put the rest behind ⋯; swipe right is Done (amber undo), swipe left opens the Defer menu. Sheets are full height, follow `visualViewport`, and scroll inside. Glass is Off by default and capped at a 12px blur. Tap targets are at least 44px.

## J. v2.4.2: clearer Settings names, Calendar sheet, Task Sync next pass

Task Sync code is not touched (nor `joplin_common/`, which its image copies). Home Assistant `/api/summary` keeps its
six fields.

**Renames.** "Notebook configuration and colors" becomes "Dashboard: notebooks and colors" (small text: "Which
notebooks show on the dashboard, their colors, calendar matching"). "Kanban configuration" becomes "Joplin: 00 notes
(Kanban)" (small text: "Which notebooks get 00 Task List, Kanban and Weekly notes in Joplin"). Sheet headings follow;
the sheets' `aria-labelledby` points at the headings, so the dialog names follow too. Current docs and code comments
change; older release notes keep the old names.

**Calendar link: where it lives.** New pure module `calendar_feed.py` (no Flask): URL check, allow-list, secret file
read/write, guarded download, calendar name, redaction. The link is resolved on every use, so a change takes effect at
the next fetch with no restart:

1. `/data/secrets/calendar.json` (`{"url": "..."}`, env `CALENDAR_SECRET_FILE`, default `<settings dir>/secrets/calendar.json`) if it holds a URL,
2. else `GCAL_ICAL_URL` from the env file,
3. else the calendar is off.

Saving writes a temp file in the same folder (created `0600` with `O_EXCL`), fsyncs, renames over the old file, fsyncs
the folder. The folder is created `0700`. Both are owned by the container user because the app creates them.
Saving and removing also clear the download and parse caches, so the next `/api/data` fetches the new link.

**What the browser sees.** Never the URL. `GET /api/calendar` returns `set`, `source` (`file`, `env` or null),
`env_fallback` (env link exists), the calendar name (`X-WR-CALNAME`, unfolded, unescaped, max 200 chars), the last
successful download time, the event count in the 14-day window, and the last error (redacted). It refreshes the
download if the cache is stale, so the sheet is current when opened. The existing `calendar_configured` and
`calendar_source` (host only) keep working from the resolved link.

**Allow-list and guards** (`calendar_feed.ALLOWED_HOSTS = {"calendar.google.com"}`, the one place to change it). A
saved or tested link must be `https`, host in the list, no user/password, port empty or 443, no spaces or control
characters, at most 2048 characters. Download (`calendar_feed.fetch`): `allow_redirects=False`; a redirect is followed
only to `https` on an allowed host, at most 3 hops; 10 s connect/read timeout plus a 10 s total deadline while
streaming; refused when `Content-Length` or the bytes read pass 20 MB. The main feed uses the same download with a
15 s budget (today's value). The env link keeps its old freedom of host (the laptop test harness uses a local http
feed) but redirects stay on its own host or the allow-list.

**Endpoints** (all need the key cookie when `DASHBOARD_KEY` is set; writes also need same-origin, like every write):
- `GET /api/calendar`: status above.
- `POST /api/calendar/test` `{url}`: checks and downloads the pasted link, parses it, returns `{name, events}`
  (14-day window from today). Nothing is saved. Rate limit: 5 tests per minute (in memory, whole server), then 429.
  Errors never echo the pasted link.
- `POST /api/calendar/link` `{url}`: checks the link (no download) and saves it. Returns the status.
- `DELETE /api/calendar/link`: deletes the file; the env link, if any, applies (the status says so).

**Redaction.** `safe_err` and a new logging filter replace the file link, the env link, any
`calendar.google.com/calendar/ical/...` URL and any bare `/calendar/ical/...` path (urllib3 logs paths without the
host) with `<calendar feed>`. The filter sits on the app, werkzeug, urllib3 and gunicorn loggers, and covers
`record.args` and tracebacks. The old `/login?key=` redaction stays in the same filter.

**Settings row and sheet.** The "Calendar feed" row becomes "Calendar" with its status text and an Edit button. The
sheet: status list (Status: Connected / Not connected / Off; Calendar name; Link: Set here / Set in the server env
file / Not set; Last fetch; Events in the next 14 days; Last error), then "Replace calendar link" (write-only text
field, cleared after save), Test link, Save link, and Remove link (only when the link is set here; two taps). A line
says what Remove does: back to the env file link, or calendar off.

**Joplin: 00 notes (Kanban) next pass.** `Logic.kanbanPassLines(status, nowMs, fmtClock)`: line 1 "Task Sync last
ran HH:MM." (or "has not reported a run yet"), line 2 "Changes apply at the next pass, about HH:MM." from
`next_run_at`, or "Task Sync hasn't reported recently." when the status is missing, has no `next_run_at`, or
`next_run_at` is more than 5 minutes in the past. After Save the note reads "Saved. Applies at about HH:MM." or
"Saved. Task Sync hasn't reported recently." Read-only use of `/shared/task-sync-status.json`.
