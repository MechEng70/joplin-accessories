---
name: Joplin task architecture
description: How tasks actually work in this Joplin setup — NOT Joplin native todos
type: project
---

Tasks are markdown checkboxes in regular source notes, NOT Joplin todos (is_todo=1).

**Why:** joplin_task_sync.py sweeps source notes for `- [ ] text <!-- tid:abc123 -->` lines and maintains derived views.

**How to apply:** The dashboard must NOT query /notes?is_todo=1. Instead read state.json.

## State file
`~/.local/share/joplin-task-sync/state.json`

```json
{
  "last_run": "ISO timestamp",
  "notebook_task_lists": {"root_nb_id": "task_list_note_id"},
  "tasks": {
    "abc123": {
      "source_note_id": "32-char hex",
      "source_note_title": "Meeting with Jonathan",
      "source_notebook_id": "folder id",
      "sub_notebook_path": "Design",
      "root_notebook_id": "32-char hex",
      "text": "Submit EDS-50007-00 (Owner: Jason, Due: 2026-05-14)",
      "completed": false,
      "kanban_columns": ["Jason"],
      "calendar_columns": ["2026-05-14"]
    }
  }
}
```

## Due date format in text
`Due:\s*([^,;)\n]+)` — may be YYYY-MM-DD, M/D/YYYY, "May 3, 2026", etc.

## Deep links
Use `source_note_id` → `joplin://x-callback-url/openNote?id={source_note_id}`

## Derived notes (not source of truth)
- `00 - Task List` — rebuilt every sync, one per root notebook, title case
- `00 - Kanban Board` — YesYouKan board per root notebook
- `00 - Weekly Board` — date-column board per root notebook

## Fallback if state.json missing
Search Joplin for notes titled "00 - Task List", parse checkbox lines.
Parse source note links from H2 headings: `## [Title](:/note_id)`

## Sync script
`joplin_task_sync.py` — excluded notebooks: Personal, Trash (configurable in config.json at same path as state.json)

## Config file
`~/.local/share/joplin-task-sync/config.json`
`{"excluded_notebooks": ["Personal", "Trash"]}`
