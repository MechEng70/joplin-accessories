# Handoff

State at commit `e1669ae` (T19), branch `redesign`. `./check.sh` is green (Python unittest, 64 node tests, no-hard-coded-colors grep, Semgrep). Task detail lives in `docs/design/{TECH-DESIGN,TASKS,WBS}.md`.

## What each round added

- **T1-T10 (round 1):** pure task-line parse and rewrite (`task_parser`, `task_edit`), write-back endpoints with 409 checks, new Today/Board/Plan frontend, settings, notebook colors, 4 s undo queue, swipe on phone.
- **T11-T14 (themes):** design tokens as CSS variables, theme JSON files (`static/themes`, custom ones in `<settings dir>/themes`), strict validation in `themes.py`, contrast checks, Brand Light/Dark and Orbit, glass on bar/menu/sidebar only, Appearance sheet (accent, density, background image/gradient, branding), optional left sidebar on wide screens.
- **Board/Plan fixes:** one Board column per remaining day, weekend rule, Later/No date toggle, pinned Overdue, Plan backlog sections.
- **T15-T16 (owners):** one shared task filter for chips and every view, shared owner ("Jason & Katie") counts under and appears under each named person, whole-word "and" split, read-time alias map (`owner_aliases`), `hidden_owners` (chips only), chip order, person header line.
- **T17 (+ follow-up):** Assign... on Unassigned, Reassign... on owned tasks (shared owner asks which name to replace, or Add a person), single write with undo and 409, bulk "Assign all shown to..." (plan/apply, one note at a time, `owner_changes.jsonl`), Select mode (multi-select, Assign/Reassign/Defer/Done on the selection, one undo for a batch).
- **T18:** Open in Joplin. Desktop `joplin://x-callback-url/openNote?id=<id>` on title and arrow; phone read-only note sheet from `GET /api/note/<id>` with the task line marked and Copy Joplin link.
- **T19:** People tab (person > notebook, Unassigned first, shared owners under each person, Jason-only tasks excluded, hidden owners skipped, phone accordion).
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

1. **T20:** Settings > People: merge names (plan/apply/undo endpoints, preview, progress, skipped list, Undo last merge from `owner_changes.jsonl`) and the hide list. **Stop for review after T20.** Never run a merge on real notes; Jason tests it on the ZZ note first.
2. **T21:** Today: greeting, live clock, clickable KPI strip, Highest-impact card.
3. **T22:** Phone pass: card actions plus the ⋯ menu (Mon, Defer..., Assign..., Open in Joplin), full-screen sheets, KPI scroller (`data-noswipe`), 4 equal tabs, 44px targets, 390px checks in light and dark, screenshots in `docs/design/shots/`.
4. **T23:** README token list and theme how-to, runbook notes, final check.
5. **Deploy:** `docs/dash-redesign-runbook.md` Step 3 (media server).
6. **Later:** Step 4, move Joplin Task Sync onto the server and share `task_parser` / `task_edit` with it.

## Open issues (not fixed yet)

a. **Cards do not refresh after a Select-mode "Assign to..." batch.** Writes succeed (in `owner_changes.jsonl` and in Joplin) but cards stay stale until a manual Refresh. Reload from the server after any batch completes. (`runBulkOwner` calls `exitSelect()` then `load(true)`; find why the view stays stale, likely the server snapshot cache or `overlayPending`/`S.loading` guard.) Add a regression test.
b. **Owner picker should be scoped to the notebook.** People who already own tasks in that root notebook first (union for a mixed selection), "Everyone else (N)..." collapsed, type-ahead search, hidden owners excluded, phone full-screen with search focused. Tests for scoping, union, search, hidden. (`Logic.knownPeople` and `pickPerson` in `static/app.js`.)
c. **Normalize free-text due in its own parens on write.** A line like `(No due date specified.) (Owner: Jason)` should become one parenthetical `(Owner: Jason)`: drop placeholder due text, keep real free text as `due: <text>`. Tests in `test_task_edit.py`. (`task_edit.py`: `parse_due` placeholder words, `edit_body`.)

## Notes

- Straight apostrophes, no em dashes, plain short UI copy. Commits carry the task ID.
- Dev scratch tools (stub Joplin, headless Chrome scripts) were in the session scratchpad and are not in the repo.
