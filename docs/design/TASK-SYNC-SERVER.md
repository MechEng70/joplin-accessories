# Phase 1: Task Sync on the server, with per-notebook views

Design, tasks and files for Phase 1 of `docs/ROADMAP.md`. Written 2026-12-10 so a fresh session can pick up any task
cold. Read this whole file first, then the task you are on.

## Findings (before any change)

### Checkbox parsing: Task Sync vs the dashboard

Both tools used the same line rule. `joplin-dashboard/task_parser.py` was a verbatim copy of Task Sync's parser, kept
honest by a parity test that loaded `~/Applications/MeetingGui/joplin_task_sync.py`.

| Piece | Task Sync (laptop) | Dashboard |
|---|---|---|
| Task line | `TASK_RE`: `-`/`*`/`+` bullet, `[ ]`/`[x]`/`[X]`, optional trailing `<!-- tid:xxxxxx -->` | same regex (`task_parser.TASK_RE`), plus `task_edit.LINE_RE` for rewrites |
| Owner | `extract_owners`: `(Owner: X)` first, then `**Name:**`, then `Name:`; splits on `/` and ` and ` | same function, then `task_edit.normalize_owners` splits again on `&`, `+`, `/`, `,`, ` and ` and folds any "Jason" name into Jason |
| Due | `extract_due`: `DUE_RE = Due:\s*([^,;)\n]+)`, **stops at the first comma** | `task_edit.parse_due`: finds `due:` inside the metadata parenthetical, value may contain commas, ends at `, owner:`/`;`; falls back to the first real date in free text |
| Date forms | `_normalize_date`: 8 `strptime` forms | `task_edit.parse_date`: 10 forms (adds `%m/%d/%y`, `%b %d %Y`) plus a date found inside free text |
| Writing due | `update_due_in_text`: `DUE_RE.sub("Due: X")` | `set_due_line`: replaces the whole `due:` span, writes `due: YYYY-MM-DD` |

### The due-date comma bug

`- [ ] Ship the report (Owner: Jason, due: May 14, 2026)`:

- `extract_due` returns `May 14`; `_normalize_date("May 14")` is `None`; the weekly board puts the card in No Due Date
  and the kanban card shows `**Due:** May 14`.
- A board due edit rewrites it as `(Owner: Jason, Due: 2026-12-16, 2026)`: `, 2026` is left dangling.

Failing test (old code): `test_task_sync.DueCommaBugTests` (`extract_due` returns `'May 14'`, `calendar_columns_for`
returns `['No Due Date']`, `update_due_in_text(..., "2026-12-16")` returns `... Due: 2026-12-16, 2026)`).

### How `excluded_notebooks` works today

`config.json` (`{"excluded_notebooks": ["Personal", "Trash"]}`), written by the GTK GUI, holds root notebook titles.

- Sweep: notes whose root is excluded are skipped entirely: no tid injection, no task registration.
- 00 notes: built for every root that is not excluded, one set per root (`TASK_LIST_AT_ROOT`), with sub-notebook
  tasks rolled into the root and labelled by sub-path.
- GUI save deletes the three 00 notes of a newly excluded root.
- Quirk: `run_sync` also rebuilds 00 notes for every root id still in the state maps, and tasks registered before the
  exclusion keep `root_notebook_id`. So a root excluded after it had lists gets its lists back, with its old tasks, on
  the next pass. The new design removes this (views come from one config, deleted notes leave the state maps).

## Design

### Shared module: `joplin_common/` (repo root)

- `joplin_common/task_parser.py` and `joplin_common/task_edit.py`: moved from `joplin-dashboard/` (git mv). One parser.
  - `extract_due` now uses `task_edit`'s due span (commas allowed, placeholders like "Not specified" read as no due).
  - `_normalize_date` uses `task_edit.parse_date`, then a date inside free text, like the dashboard.
  - `extract_owners` splits on the dashboard's separators (`&`, `+`, `/`, `,`, ` and `). The Jason rule stays a
    dashboard display rule (`normalize_owners`), not a parser rule.
  - `strip_rollup_suffix(text)`: removes the roll-up suffix (below).
- `joplin_common/views.py`: the views config and routing, pure (no I/O except the two file helpers).
- `joplin_common/fixtures/task_lines.json`: lines with the owner and due both tools must read from them.
- Tests live next to the code (`joplin_common/test_*.py`) and both tools' `check.sh` run them.
- Import path: each tool folder has a symlink `joplin_common -> ../joplin_common`, so `import joplin_common` works from
  the tool folder (tests, laptop runs) with no path code. Docker images copy the real folder.
- Docker build context becomes the repo root (`docker build -f joplin-dashboard/Dockerfile .`). One root
  `.dockerignore` keeps secrets and data out of both builds. The server gets a mirror of the git-tracked files of the
  three folders at `/home/plex/apps/joplin-accessories/`.

### Tracking vs views in Task Sync

- Tracking (sweep, tid injection, task records, merge) covers every notebook except a root titled `Trash`.
  `excluded_notebooks` no longer limits it. The first pass after the upgrade sweeps every note once
  (`state["sweep_scope"] = 2`), so tasks in previously excluded notebooks get tids without waiting for an edit.
- Views come only from the views config (`/shared/task-sync-views.json` on the server), keyed by notebook id:
  `{"<id>": {"task_list": true, "kanban": true, "weekly": false, "include_subnotebooks": true}}`.
  A notebook is *selected* when at least one of the three views is on.
- Home: the nearest selected notebook at or above the note's notebook. No selected ancestor: no home, no 00 notes.
- Roll-up: the task also appears in every selected ancestor above its home whose `include_subnotebooks` is true.
- Each selected notebook gets the views it has switched on, with its home tasks plus its roll-up tasks.
- Roll-up rows end with ` _(from [Home](:/<home view note id>))_` before the tid marker; cards get a
  `**From:** [Home](:/id)` line. The link goes to the home's Task List, else its Kanban, else its Weekly Board.
  `strip_rollup_suffix` removes it whenever a list line is read, and again before any text is written to a source.
- Write-back, keyed by tid, through the existing three-way merge:
  - completion from any copy (list check, Done column) completes the source; never un-completes;
  - text, owner and due edits only from the home copies. The copy kind is decided by where the task was home at the
    last build (`rec["home_id"]`), falling back to the current routing;
  - an edit in a roll-up copy is not applied: one `conflicts.log` entry per copy notebook (`copy_notebook`,
    `home_notebook`), and the copy is rebuilt from the source in the same pass;
  - home Task List vs home Kanban vs home Weekly disagreeing: unchanged rule (`compose_list_version`, then
    `merge_line`).
- Removal: a mapped 00 note whose notebook is no longer selected for that view is deleted (the mapped note plus any
  other note with the same title directly in that notebook, the old GUI cleanup). Tasks re-home on the same pass.
  Deleted means gone: Task Sync's delete sends the note to the Joplin trash, but the trash is not
  a backup. Emptying it on any client (or its auto-empty after `trash.ttlDays`) deletes the note on every client. Treat
  a 00 note removal as permanent; untick and re-tick rebuilds the note from the tasks, but board settings in it are lost.
- Migration: no views file = build one from `config.json`: every root not in `excluded_notebooks` (and not Trash)
  gets all three views and `include_subnotebooks: true`. That reproduces today's 00 notes exactly. A real pass writes
  the file so the dashboard panel can show it.
- Kanban due edits are compared with what the card showed at the last build (`rec["card_due"]`). Records from before
  the fix fall back to the old comma-truncated reading, so a legacy `**Due:** May 14` card is not mistaken for an edit
  that would drop the year.

### Done, reopened and failed reads (T34, 2026-12-16)

Found from the dashboard showing 9 open OrthoPreserve tasks missing from the 00 notes. They were completed in
`state.json` but unticked in their note. The laptop's `sync.log` shows why: on 2026-09-08 18:15 desktop Joplin dropped
mid-pass ("Connection reset by peer"), every source read failed, and the old Phase 3 took any failed read as
"source note unreachable: marking completed" (117 tasks that pass, about 680 over 20 such passes since May). The pass
then crashed and `run_once` saved state in `finally`. A read-only check on the server on 2026-12-16 found 10 such tasks
still unticked (all from that pass). Separately, unticking a line never reopened its task.

- **Failure kinds** (`JoplinClient`): 404 `NoteNotFound` (deleted: close its tasks, as before); other error answers
  `NoteUnreadable` (state unknown: its tasks stay as they were); connection error, reset, timeout or 401/403
  `JoplinUnreachable` (the pass ends). More than `UNREADABLE_MAX` (3) unreadable notes in a pass count as unreachable.
- **A pass that ends early saves nothing:** `run_once` saves state only after a pass that finished. Phase 5 writes the
  source notes before the 00 notes, so if Joplin drops during the writes, every change already in a source note is
  read again by the next pass (`last_run` is not advanced) and no rebuilt list hides a tick that did not land.
- **Reopen:** `src_checked` records whether the source line was last seen ticked. Ticked then unticked = reopened
  (base dropped, so the source text wins). A one-time backfill (`src_checked_backfill`) reads the notes of completed
  tasks and records it; it writes nothing.
- **Pending completions:** a tick from a 00 list or a board's Done column sets `done_pending` until the source write
  lands (Phase 5 clears it). Every pass retries the tick; the sweep never reads such a line as an untick, and marker
  recovery treats it as open so a Rich Text save does not give the line a new tid. Only `complete_from_view` sets it,
  so an old completed record is never ticked into a note.
- **Old mismatches:** a completed task whose line is unticked and was never seen ticked is never reopened by a pass,
  `--reset` or `--full-reset` (which carries completed tids over as `carry_completed`). `--unticked-report` (read only,
  printed, never logged) checks from the note side that every unticked checkbox in every covered note is an open task,
  and lists the ones that are not (completed in state, or no task yet, with a "may be" earlier tid). `--once --reopen
  tid,...` opens chosen ones (`--dry-run` first).

### Notes that reach headless Joplin late (T37, 2026-12-16)

The note-side report found 2 lines with no tid in a note edited hours before the last pass. Joplin sync keeps the
desktop's edit time, so a note that reaches headless Joplin after a pass can carry an `updated_time` older than
`last_run`, and the sweep (`updated_time > last_run`) never read it. Now the Phase 0 listing returns each live note's
`updated_time`, and `state["note_times"]` keeps the time each note had when it was last swept. A pass sweeps every note
that is new or whose time differs, older or newer (the 00 notes never). The times are merged at the end of a finished
pass only, so a dropped connection marks nothing swept. A note Task Sync writes gets the time Joplin answers with (or
reads back), so our own writes do not cause a repeat sweep; a failed write is swept again. State from before T37 has no
times: the first pass sweeps every note once, which the T34 rules make safe (no old completed task reopened, no date
cleared). `--reset` clears the times.

### Quiet period for source notes, and the write audit (T40, 2026-12-18)

Conflict copies rose to about 5 a day. A note made on the laptop (recorder or a Claude chat) synced up, Task Sync
injected tids within a minute, the laptop edited the note again before it pulled that write (desktop sync interval was
30 minutes), and Joplin made a conflict copy (cb2e82ed, 72c353be, e88cfc1d on 2026-12-18).

- **Quiet period.** `quiet_minutes` in `/shared/tasksync-settings.json` (0 to 120, default 10, 0 = off; Settings > Task
  lists). Task Sync never writes a source note whose `updated_time` is younger than that, whoever made the edit (the
  laptop, the dashboard, Task Sync itself). `write_body` returns False and the write is held: the body stays in memory
  for the pass, the note goes into `state["held_notes"]` and is read again every pass, even with an unchanged time,
  until the write lands. The 00 notes are not gated.
- **Tid injection held.** New lines get tids in memory and show on the 00 notes at once; their records carry
  `tid_pending`. Each pass matches the untagged lines by text (the T38 recovery). The first pass after the quiet period
  writes the markers once; Phase 5 clears `tid_pending` when the marker is in the note. A pending tid whose line no
  longer matches (rewritten or removed) is dropped from state, never marked completed; a rewritten line gets a tid of
  its own, so an unticked line is never hidden. A marker the editor strips after it landed is never written back.
- **Tick or edit from a view held.** A completion keeps `done_pending` (the task stays off the lists) and the T34 retry
  ticks the line after the quiet period. A text, owner or due edit (list edit, kanban or weekly drag) shows on the
  lists; its base, `kanban_columns`, `calendar_columns` and `card_due` are not advanced, so the next pass sees the same
  edit and writes it once the note is quiet.
- **Audit.** Every source write is logged as `Source write <note id> '<title>': <reasons>` (`tid injection [tids]`,
  `completion [tid] from <view>`, `completion retry [tid]`, `edit [tid] from <views>`), each held write as `Held source
  write <note id> ...` with the note's age, a failed write with its reasons. The dry run lists both.

### Weekly board Later column (T35, 2026-12-16)

No Due Date holds only tasks with no usable date. Dated tasks past the last day column go to `Later`, after it, soonest
first (they used to sit in No Due Date). A drag into Later changes no date; Later to a day sets that date; Later to No
Due Date clears it (`due: Not specified`, the existing clear). `calendar_columns` is `["Later"]` for those tasks, so the
first pass after the upgrade, which reads the old board with the cards in No Due Date and state saying No Due Date,
sees no drag.

### Container

- `joplin-task-sync/Dockerfile` (context: repo root), `python:3.13-slim`, user uid 10001 (same as the dashboard),
  `CMD python joplin_task_sync.py --loop`.
- Env: `JOPLIN_URL` (`http://joplin:80`), `JOPLIN_TOKEN` (env file), `TASK_SYNC_DATA=/data`,
  `TASK_SYNC_VIEWS_FILE=/shared/task-sync-views.json`, `TASK_SYNC_STATUS_FILE=/shared/task-sync-status.json`,
  `TASK_SYNC_INTERVAL=900`, `TZ`.
- `--loop`: one pass exactly as `--once` (backup, lock, load, run, save), then wait. SIGTERM finishes the current pass.
  Every Joplin call retries on SQLITE_BUSY / "database is locked" (0.5 s, 1 s, 2 s), like the dashboard.
- After every real pass: `/shared/task-sync-status.json` (`started_at`, `finished_at`, `ok`, `error`, counts),
  mode 0640 (both containers run as uid 10001).

### Dashboard "Kanban configuration" panel

- Settings row "Kanban configuration", sheet with the notebook tree (roots and sub-notebooks, indented) and four
  checkboxes per row: Task List, Kanban, Weekly, Include sub-notebooks.
- Each row shows where its tasks go: `home: <notebook>` or `no 00 notes`, and `also in: A, B` for roll-ups. Computed
  live in `logic.js` (`kanbanRouting`), same rules as `joplin_common/views.py`, tested on one shared fixture.
- `GET /api/task-sync/views` (notebooks, views, whether the file exists, Task Sync status) and
  `POST /api/task-sync/views` (behind `require_write_auth`), atomic write (temp file, rename), mode 0640.
- Before Task Sync has written the file, the panel shows the tree but does not save (saving an empty config would
  delete every 00 note).
- Footer: "Applies on the next Task Sync pass (up to 15 min)." and the last run time from the status file.
- Separate from Settings > Notebook configuration and colors (dashboard visibility; "Notebook colors" before v2.3.7).

## Tasks

| ID | Task | Done when |
|---|---|---|
| P1-T1 | Shared module: move `task_parser.py`, `task_edit.py` to `joplin_common/`, symlinks, imports, comma fix, owner split, fixtures and tests both sides, Dockerfile context and COPY, root `.dockerignore`, DEPLOY.md | Both `check.sh` green; local `docker build` + import check |
| P1-T2 | `joplin_common/views.py` + Task Sync tracking/views split, routing, roll-up, write-back rules, removal, migration, suffix | Tests in item 7 of the prompt pass |
| P1-T3 | Task Sync container: env paths, `--loop`, SQLITE_BUSY retry, status file, Dockerfile | Local image runs `--help`, imports, loop test |
| P1-T4 | Dashboard panel: endpoints, sheet, `kanbanRouting`, tests | Python + node tests; panel renders |
| P1-T5 | `docs/TASK-SYNC-DEPLOY.md`, dashboard DEPLOY.md v2.4.0 notes, ROADMAP status | Reviewed by Jason |

## Files (WBS)

- P1-T1: + `joplin_common/{__init__,task_parser,task_edit}.py`, + `joplin_common/test_task_edit.py` (moved),
  + `joplin_common/test_task_parser.py`, + `joplin_common/fixtures/task_lines.json`, + symlinks in both tools,
  `joplin-dashboard/{joplin_dashboard,owner_merge}.py`, `joplin-dashboard/test_*.py` imports,
  `joplin-dashboard/Dockerfile`, + `.dockerignore`, - `joplin-dashboard/.dockerignore`, `joplin-dashboard/check.sh`,
  `joplin-task-sync/joplin_task_sync.py`, `joplin-task-sync/test_task_sync.py`, `joplin-task-sync/check.sh`,
  `joplin-dashboard/docs/DEPLOY.md`
- P1-T2: + `joplin_common/views.py`, + `joplin_common/test_views.py`, + `joplin_common/fixtures/routing.json`,
  `joplin-task-sync/joplin_task_sync.py`, `joplin-task-sync/fake_joplin.py`, + `joplin-task-sync/test_views_sync.py`
- P1-T3: `joplin-task-sync/joplin_task_sync.py`, + `joplin-task-sync/Dockerfile`, `joplin-task-sync/install.sh`
- P1-T4: `joplin-dashboard/joplin_dashboard.py`, `static/{index.html,app.js,logic.js,app.css}`,
  + `joplin-dashboard/test_task_sync_views.py`, `jstests/logic.test.js`
- P1-T5: + `docs/TASK-SYNC-DEPLOY.md`, `joplin-dashboard/docs/DEPLOY.md`, `docs/ROADMAP.md`
