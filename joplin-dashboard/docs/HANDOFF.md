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
- **T20 (+ review fixes):** Settings > People sheet with two tabs. **Merge:** tick 2+ names (chips with counts), "Merge N names..." opens a dialog (final name = radio over the ticked names, preselects the longest, or Other; scope All notebooks or Only in: notebooks, default = current notebook filter), Preview groups by notebook with a checkbox per note (untick to leave out) and a live "N open + M done tasks in K notes" count, one note at a time, 409 skips, `owner_changes.jsonl` log, Undo last merge. **Hide:** `hidden_owners` toggles with search. Endpoints: `/api/owners/merge/plan` (`from`, `to`, optional `notebooks`), shared `/api/owners/apply`, `/api/owners/last-merge`, `/api/owners/undo` (one note per call). `owner_merge.py` is the pure part.
- **Name lists** (Merge, Hide, owner picker): A-Z by default or Most tasks (per device), A-Z jump bar (empty letters dimmed, right edge), search, every name shows `open · total`. `/api/data` now has `owner_stats` (all tasks incl. done) for the totals.
- **Result panel:** after assign-all, merge and undo the confirm sheet stays open through progress and shows "Merged/Restored N of M. Skipped K (...)" with each skipped line and an Open in Joplin link. Before, the sheet closed on Confirm so the result was never seen.
- **Near-duplicate names:** typing a new name in the picker (Assign, Reassign, Add a person) that looks like an owner (case/spacing, same first name, one contains the other, small typo) shows "X looks like Y (n tasks)": Use Y, Use X anyway, Merge... (opens the merge dialog with both ticked, scope = current notebook). Never merges by itself (`Logic.similarOwners`).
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

1. **T20: built, review fixes in, awaiting Jason's second review.** Never run a merge on real notes; test on the ZZ note first.
2. **T21:** Today: greeting, live clock, clickable KPI strip, Highest-impact card.
3. **T22:** Phone pass: card actions plus the ⋯ menu (Mon, Defer..., Assign..., Open in Joplin), full-screen sheets, KPI scroller (`data-noswipe`), 4 equal tabs, 44px targets, 390px checks in light and dark, screenshots in `docs/design/shots/`.
4. **T23:** README token list and theme how-to, runbook notes, final check.
5. **Deploy:** `docs/dash-redesign-runbook.md` Step 3 (media server).
6. **Later:** Step 4, move Joplin Task Sync onto the server and share `task_parser` / `task_edit` with it.

## Open issues

None open. Undo note: the first Undo that restored nothing was most likely Joplin's editor adding a trailing non-breaking space to the merged line (seen in the log), so the exact-line match failed. Undo and merge-apply now match ignoring space differences and keep the line's trailing space. a (cards stale after Select batch), b (owner picker scoped to notebook) and c (due remark in its own parens) are fixed. For a the cause was not reproduced against a live server: the fix patches the cards at once after a batch, queues a forced reload if one is already running, and clears a stuck drag flag. If cards still go stale on the device, check the browser console and `/api/data?refresh=1` output.

## Notes

- Straight apostrophes, no em dashes, plain short UI copy. Commits carry the task ID.
- Dev scratch tools (stub Joplin, headless Chrome scripts) were in the session scratchpad and are not in the repo.
