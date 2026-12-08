# Handoff

Branch `redesign`. `./check.sh` is green (Python unittest, 112 node tests, no-hard-coded-colors grep, Semgrep). Task detail lives in `docs/design/{TECH-DESIGN,TASKS,WBS}.md`.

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
  - **Board and Plan are one view.** Tabs: Today, Board, People. `#plan` redirects to `#board`. Toolbar: `‹ This week ›`, Overdue toggle, "Week of Dec 7 – 13", then Jump to date, Expand week, Show weekend, Later. Nothing earlier than the current week. Columns: Overdue (open overdue only, pinned on every week, draggable into any week) | days of the viewed week | Later with sections After this week, No date (drop clears the date) and, on a later week, Before this week. Backlog is gone. Weekend days show when Show weekend is on or the day has tasks (kept, documented in TECH-DESIGN section G). Cards in Later show the full date. Plan code, CSS and tests are removed; its lane test is now the `boardKey` test. Overdue defaults ON; fresh load shows the Overdue column and its count equals the header's overdue count (checked: 2 and 2).
  - **Toggle buttons:** on = filled accent with a check, off = outline, `aria-pressed`, same in every theme. "Assign all shown to..." uses the same style (dashed outline when disabled, still readable).
  - **Column sizing:** `minmax(168px,560px)`, left aligned. Expand week ON (default) = every day a full column, board scrolls sideways if needed. OFF = empty days become rails only when needed (furthest first, never Today), columns narrow to 100px before any scroll. Verified in headless Chrome at 900, 1000, 1200, 1440, 2560px with 2 and 5 busy days, weekend on and off: no horizontal scroll with Expand off, except weekend on with 5 busy days below about 1100px (it scrolls). Real pointer drags (Sortable fallback mode driven by CDP mouse events): Later to a day of next week, back and forward through weeks, the Joplin line changed; day to No date; card onto a rail (rail opens while dragging, due date saved).
  - **Reassign:** several owners: step 1 "Replace which owner?" (current owners marked "current") plus a separate dashed "Add another owner" action ("Keeps the current owners."); step 2 "Reassign <name> to...". One owner: straight to "Reassign <name> to...". Add path title "Add another owner".
  - **Text on the background:** a glass backing (`--ga-bg`) behind summary line, toolbar, week title, hints and empty states, AA over every backdrop color, user colors unchanged. When picked colors need a heavy backing, Appearance names what fails and offers Fix it or Keep my colors (remembered per color set).
  - **Initials circles** with a stable hashed color per person (8 palette tokens, AA-tested per theme), Unassigned dashed neutral, on every name pill, the owner chips and People headers.
  - **Where Appearance settings are stored:** per device in the browser's `localStorage` key `dashPrefs` (theme `th`, glass, nav, density, accent, background mode and colors, image choice, tint, blur, Board toggles `bdOverdue`, `expand`, `weekend`, `bdLater`, name sort, zoom, hide done, contrast choice). Checked: they survive a reload and a full browser restart. They are not synced between devices. Server `settings.json` only holds notebook colors, branding, hidden owners, owner aliases and calendar keywords; uploaded background images live on the server but which one a device uses is in `dashPrefs`. Clearing site data resets a device.
- **T21 (Today) and the Before-this-week follow-up:**
  - Today has a greeting ("Good morning/afternoon/evening, Jason" by the hour in the dashboard time zone) with the date, a KPI strip and a Highest-impact card. The old 3-number stats block is gone. No live clock (not in the latest brief).
  - **KPIs** (`Logic.kpis`, open tasks, same owner and notebook filter as the Board): Due today, Overdue, Due this week (today through Sunday, so the sum of the Board's current-week day columns), Unassigned (counts under the notebook filter only, since the owner chip would hide it). Each opens the Board on the current week: Due today and Due this week on Today, Overdue switches the Overdue toggle on and shows that column on the phone, Unassigned sets the owner chip to Unassigned. Tests compare every KPI with the Board counts for six filter combinations.
  - **Highest-impact rule** (`Logic.highestImpact`, constant `IMPACT_TIERS`, edit there to tune). Open tasks in the current filter, ranked by: 1) tier: overdue, due today, due later this week, dated later, no date; 2) inside overdue, more days overdue first; 3) more owners first (shared means more people waiting); 4) earlier due date; 5) title, so ties are stable. The card shows one reason line: "Overdue 4 days", "Due today, shared by 3 owners", "Next due this week", "Nothing due sooner", or "Nothing is dated, so the first by title". It is hidden when nothing is open.
  - Greeting, date and KPI cards follow the same backing and glass rules as the Board; KPIs are a 2x2 grid at 390px.
  - **Before this week** (Later, on a later week) is collapsed by default: the header shows the count, a click expands it, remembered per device in `dashPrefs.bdBefore`.
- "Assign all shown to..." shows disabled "Nothing to assign" when empty.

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
3. **T22:** Phone pass for three tabs (Today, Board, People): card actions plus the ⋯ menu (Mon, Defer..., Assign..., Open in Joplin), full-screen sheets, KPI strip, 3 equal tabs, Board pill row with week arrows, 44px targets, 390px checks in light and dark, screenshots in `docs/design/shots/`.
4. **T23:** README token list and theme how-to, runbook notes, final check.
5. **Deploy:** `docs/dash-redesign-runbook.md` Step 3 (media server).
6. **Later:** Step 4, move Joplin Task Sync onto the server and share `task_parser` / `task_edit` with it.

## Open issues

None open. Undo note: the first Undo that restored nothing was most likely Joplin's editor adding a trailing non-breaking space to the merged line (seen in the log), so the exact-line match failed. Undo and merge-apply now match ignoring space differences and keep the line's trailing space. a (cards stale after Select batch), b (owner picker scoped to notebook) and c (due remark in its own parens) are fixed. For a the cause was not reproduced against a live server: the fix patches the cards at once after a batch, queues a forced reload if one is already running, and clears a stuck drag flag. If cards still go stale on the device, check the browser console and `/api/data?refresh=1` output.

## Notes

- Straight apostrophes, no em dashes, plain short UI copy. Commits carry the task ID.
- Dev scratch tools (stub Joplin, headless Chrome scripts) were in the session scratchpad and are not in the repo.
