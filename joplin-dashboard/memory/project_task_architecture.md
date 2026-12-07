---
name: Joplin task architecture
description: How tasks work in this Joplin setup (checkbox lines in note bodies, read and written through the Joplin API; not state.json, not native to-dos)
type: project
---

Tasks are markdown checkboxes in regular source notes. Native Joplin to-dos (is_todo=1) are also read, as a minor extra.

**Why:** joplin_task_sync.py sweeps source notes for `- [ ] text (Owner: X, due: Y) <!-- tid:abc123 -->` lines and maintains derived views. The dashboard reads the same lines.

**How to apply:** The dashboard reads notes through the Joplin data API (`/notes` with bodies, cached `TASK_CACHE_SECONDS`, bypassed by `/api/data?refresh=1`). It does NOT read `~/.local/share/joplin-task-sync/state.json` (that was an old design). Skip the notes Task Sync generates: `00 - Task List`, `00 - Weekly Board`, `00 - Kanban Board`, plus excluded root notebooks (Personal, Trash).

## Reading
- Line regex and owner extraction: `task_parser.py` (verbatim copy of the sync script's parser).
- Due dates: `task_edit.parse_due`. Accepts `due:` or `Due:`, and `2026-05-14`, `5/14/2026`, `May 14, 2026`, `14 May 2026`. The value may contain commas. Free text ("before next meeting", "not specified") counts as No date and the card shows the original text. Reading never rewrites a line.
- Owner rule: any owner containing "Jason" (for example "Jason & Eduardo") counts as Jason.
- Task id: the tid marker. Untagged lines get `line-<noteid>-<index>` and are matched by note id + exact line text.

## Writing (one line only)
- `POST /api/task/due {id, source_note_id, text, due|null}` and `POST /api/task/complete {tid, source_note_id, text}`, both behind DASHBOARD_KEY cookie auth.
- The server re-reads the note, finds the line (tid, or exact text), checks the text still equals what the UI showed, rewrites just that line, PUTs the body. A moved or edited line is a 409 and nothing is written. Writes are serialized with a lock.
- Set due: replace what follows `due:`/`Due:` inside the parentheses with `due: YYYY-MM-DD` (lowercase, ISO), or add it. Clear due: remove `, due: ...`, keep Owner. Done: `- [ ]` to `- [x]`.
- The UI holds each change for 4 s (undo window), then writes. Pagehide/visibilitychange flushes the queue with sendBeacon.

## Done today
A checkbox has no completion time. `done_snapshot.json` (next to settings.json, in /data in Docker) stores the checked task ids from the first read after local midnight (TZ). Done today = checked now but not in that snapshot, plus native to-dos completed today.

## Deep links
`joplin://x-callback-url/openNote?id={source_note_id}`

## Derived notes (not source of truth)
- `00 - Task List`: rebuilt every sync, one per root notebook
- `00 - Kanban Board`, `00 - Weekly Board`
