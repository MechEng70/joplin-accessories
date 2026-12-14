# Joplin accessories roadmap

Owner: Jason. Last updated 2026-12-09, after the Task Sync conflict fix.

This file lives at the root of `~/Documents/git/joplin-accessories/docs/` because it spans more than one project (dashboard, Task Sync, email agent). Each project keeps its own HANDOFF.md for build details; this file holds the order of work, the reasons, and the Claude Code prompts.

Working rules that carry over from the redesign:

- Plan, prompt and review here; Claude Code builds in the repo and stops for review after each round.
- Writes to real notes are tested on the "ZZ Dashboard test" note first.
- Every deploy: `rsync --dry-run` from git-tracked files, back up the server first, tag the old image `:prev`, smoke-test, then clean up after two weeks.
- No tokens, keys or settings in git. Secret check before every push and deploy.

## Where things stand

| Piece | Where it runs | State |
|---|---|---|
| Headless Joplin | media server, Docker, syncs to Nextcloud every 5 min | Running |
| Dashboard v2.0.0 | media server, `dash.glithero.icu`, reads/writes headless Joplin | Live since 2026-12-07 |
| Home Assistant 07:00 summary | HA REST sensor on `/api/summary` | Working |
| Joplin Task Sync | laptop, systemd user timer every 15 min, desktop Joplin API | Running, to be moved |
| Email to Joplin | old Python Gmail script, not assistant-like | To be replaced |

---

## Phase 1: Move Task Sync to the server

**Status 2026-12-09.** The conflict rule is done, in the laptop copy (`joplin-task-sync/joplin_task_sync.py`, tests in `test_task_sync.py`, `./check.sh`). Task Sync now keeps a per-line base in state.json and does a three-way merge by tid: source edit only = source wins; list/board edit only = written to the source; both = source wins and the losing list version goes to `conflicts.log`; neither = no write. Whitespace-only differences are no change, and unchanged notes are never rewritten. It also has `--once --dry-run` and backs up state.json and config.json to `backups/` before every real run. Since the same day it also recovers tid markers the Rich Text editor drops (source notes and 00 - Task List), so a Rich Text save with no real change writes nothing, and it redacts tokens in its logs. What remains is the move to the server: items 1, 2, 3 and 5 below, and the parts of the prompt that aren't the conflict rule or the dry-run mode.

**Status 2026-12-10.** Built, tested, not deployed (tasks P1-T1 to P1-T5 in `docs/design/TASK-SYNC-SERVER.md`). The
parser is shared (`joplin_common/`, comma due-date bug fixed); tracking covers every notebook except Trash and the 00
notes follow a views config (`/shared/task-sync-views.json`, any depth, roll-up into ancestors); the dashboard has a
Kanban configuration panel to edit it; Task Sync has a Docker image with a 15-minute loop and a status file. Deploy
steps and rollback: `docs/TASK-SYNC-DEPLOY.md`.

**Status 2026-12-11.** Deployed: Task Sync runs in the `joplin-task-sync` container on the server (15-minute loop),
the laptop timer is disabled, dashboard v2.4.1 is live. Record: `joplin-dashboard/docs/HANDOFF.md`. Done when a week
goes by with no new conflict copies and the lists update with the laptop asleep (check on or after 2026-12-18).

**Why.** Conflict copies happen when the same note changes in two Joplin clients before they sync. Today the laptop's Task Sync writes through desktop Joplin while the dashboard writes through headless Joplin. Running both against the same headless Joplin makes them one client with one database, so they can't conflict with each other. Task Sync also keeps running when the laptop is asleep.

**What changes.**

1. **Shared parser.** The dashboard's `task_parser.py` (owner splitting on `&`, `+`, `/`, commas and " and "; embedded and placeholder due dates; tid markers) becomes the one parser both tools import, so the per-notebook lists and the dashboard always agree. Move it (and `task_edit.py` if Task Sync writes lines) into a small shared module in the repo, with one test suite.
2. **Fix Task Sync's due-date comma bug** found during the redesign (details in the dashboard's `memory/project_task_architecture.md` and HANDOFF). The shared parser should fix it by construction; keep a regression test. Confirmed 2026-12-09 and still open: Task Sync's `DUE_RE` stops at the first comma, so `due: May 14, 2026` reads as `May 14` (no date: the card lands in No Due Date), and rewriting that due leaves `, 2026` dangling (`due: 2026-12-16, 2026`). The dashboard's `parse_due` accepts commas. This is not the `(Owner: Bob; Due: 2026-12-16)` seen in the 2026-12-09 test: that was the typed list text copied to the source as-is. Task Sync now writes list edits to sources as `(Owner: Name, due: YYYY-MM-DD)` and never reformats lines that weren't edited.
3. **Container.** Task Sync runs headless in Docker on the `joplin` network, talking to `http://joplin:80`, looping every 15 minutes, with the same SQLITE_BUSY retry as the dashboard. State, config and logs in a `/data` bind mount.
4. **Conflict rule.** Done 2026-12-09 (see Status). Carry the per-line bases in state.json across to the server copy; the server's first run must not see a state.json without `base_version`, or it will run the migration again (harmless, but it writes no source notes that run).
5. **Cutover.** Stop the laptop timer before the server copy's first run, so the two never overlap.

**Claude Code prompt** (run in `~/Documents/git/joplin-accessories`):

```
Plan first, then build, then stop for my review. Phase 1 of
docs/ROADMAP.md: move Joplin Task Sync to the media server.

1. Read joplin-task-sync and joplin-dashboard first. Report how Task
   Sync parses checkbox lines today vs the dashboard's task_parser.py,
   and describe the due-date comma bug with a failing test.
2. Shared parser: move the dashboard's task_parser.py (and task_edit.py
   if Task Sync needs it) into one shared module in this repo that both
   tools import. Keep the dashboard's existing tests passing; add Task
   Sync tests on the same fixtures, including the comma bug regression.
   Update the dashboard Dockerfile and DEPLOY.md so the shared module is
   in the image (build context and COPY lines), and prove it with a
   local docker build + import check.
3. Package Task Sync for Docker:
   - JOPLIN_URL / JOPLIN_TOKEN from env (server: http://joplin:80 on
     the "joplin" Docker network); state, config and log under /data.
   - Loop every 15 min inside the container (no systemd, no GTK), with
     the dashboard's SQLITE_BUSY retry.
   - Keep the three-way merge, conflicts.log, backups and the
     existing --once --dry-run (all done 2026-12-09, with tests).
     Add only the loop around --once.
4. Write docs/TASK-SYNC-DEPLOY.md in the same style as the dashboard's
   DEPLOY.md: back up the headless Joplin DB first, copy state.json and
   config.json from ~/.local/share/joplin-task-sync/ into the server
   /data before the first run, rsync from git-tracked files with a
   dry run, build, run --once --dry-run on the server, then start the
   loop. Rollback = stop the container and re-enable the laptop timer.
5. Secret check, ./check.sh green, commit. Do NOT deploy and do NOT
   disable the laptop timer; stop for my review.
```

**Cutover checklist** (after review, with Claude Code running each step and stopping before the loop starts):

1. Back up the headless Joplin database (dated `.backup`).
2. `systemctl --user disable --now joplin-task-sync.timer` on the laptop.
3. Copy state and config to the server `/data`.
4. Run `--once --dry-run` on the server and read the output.
5. Start the container. Watch one full cycle, then check one notebook's task list in Joplin and on the dashboard.
6. Leave the laptop timer disabled. Rollback is re-enabling it and stopping the container.

**Done when** the per-notebook task lists update with the laptop asleep, the dashboard and the lists show the same tasks, and a week goes by with no new conflict copies.

**Later: Joplin: 00 notes (Kanban) panel** ("Kanban configuration" before v2.4.2). A save takes effect at the next Task Sync pass, up to 15 minutes later.
- Done in dashboard v2.4.2: the panel shows "Changes apply at the next pass, about HH:MM" from `next_run_at` in `/shared/task-sync-status.json`, and "Saved. Applies at about HH:MM." after Save.
- v2.5.0 added the Task Sync trigger file (`/shared/tasksync-now`) and Settings > Task lists > Update lists now. Still later: also nudge after Save here.

---

## Phase 2: Cleanup on or after 2026-12-21

From the dashboard's HANDOFF.md, if nothing has looked wrong since the deploy:

- Remove the `joplin-dashboard:prev` image (3ae6aad782e6).
- Remove `/home/plex/media/configs/joplin-dashboard.bak-20261207-214607/` and `database.sqlite.bak-20261207-214607`.
- Remove `/home/plex/apps/JoplinDashboard/_old-20261207/`.
- Same two-week rule for Phase 1's backups after its cutover.

---

## Phase 3: Email-to-Joplin triage agent

**Goal.** Each morning, the previous day's email across the two mailboxes becomes short per-thread summaries, each with a suggested Joplin notebook, that Jason can file ("park") or ignore from the dashboard. It replaces the old Python Gmail script.

**Requirements already set:**

- Mailboxes: fractional MedTech (jason@medtechcto.com) and OrthoPreserve (Gmail). MedHive mail is out of scope: it stays in the MedHive Microsoft 365 tenant and never comes into this system.
- Per-thread summary written like an assistant's note, not a raw dump.
- Notebook routing is suggested and learns from what Jason picks.
- "Park" files the thread note into the chosen notebook. Later mail on a parked thread sometimes appends to the existing note instead of making a new one.
- Same-named documents stay apart across clients (two DRTMs, one per company), so routing keys on client plus document, not on name alone.
- Action items found in email become checkbox lines in Jason's format: `(Owner: Name, due: YYYY-MM-DD)`, so the dashboard and Task Sync pick them up.

**Shape, in build order:**

1. **Read-only digest.** Fetch yesterday's mail with read-only OAuth scopes, summarize per thread, and write one "Email digest YYYY-MM-DD" note into an inbox notebook. No routing yet. This proves access, cost and summary quality.
2. **Park from the dashboard.** A fourth view or a Today section lists digest items with a notebook dropdown (suggested notebook preselected) and Park / Append / Dismiss. Same delayed-commit undo as other writes.
3. **Learning.** Store each park decision (sender, domain, thread subject terms, chosen notebook and note) and use it to rank suggestions. Start with simple rules plus history before reaching for embeddings.
4. **Action items.** Extract proposed tasks into the parked note as checkbox lines, marked for review rather than trusted blindly.

**Decisions needed before building:**

- **Which model summarizes.** Local (Ollama on the laptop or server) keeps client mail off third-party APIs; a hosted model summarizes better. OrthoPreserve and other client mail argue for local or for a provider covered by your agreements. Bedrock stays reserved for Georgia Tech work.
- **Where it runs.** On the media server next to the dashboard, as a scheduled container, with OAuth refresh tokens in a 600-mode env or secrets file outside git.
- **Retention.** Whether digest notes are deleted after parking or kept as a log.

**First prompt** comes after those decisions; it starts with a written plan in docs/design/EMAIL-AGENT.md and a read-only spike against one mailbox.

---

## Phase 4: Housekeeping

- Planning docs: replace WireGuard with Tailscale wherever remote access is described.
- Delete the stray `joplin-task-sync/systemctl timers.txt`.
- Separate session: tidy `~/Applications`, GitHub repos (joplin-accessories had lapsed) and disk usage.

---

## Backlog (not scheduled)

- Board history: show recently done tasks, so going back a week is useful.
- Sync Appearance prefs across devices through settings.json.
- Conflict-copy detector: flag new Joplin conflict copies on the dashboard.
- Due-date picker in Defer that understands "next month" and "after the board call".
- Health check on `/api/summary` in Home Assistant, so a broken contract alerts instead of failing quietly.
