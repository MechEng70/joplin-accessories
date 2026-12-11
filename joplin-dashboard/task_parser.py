"""Task-line parser shared with ~/Applications/MeetingGui/joplin_task_sync.py.

Extracted VERBATIM from joplin_task_sync.py so the dashboard and the sync
script agree on what counts as a task, its owner and its due date.
test_task_parser.py checks that this copy still matches the original when
that file is present (laptop); keep them in sync if either changes.
"""

import re
from datetime import datetime
from typing import Optional

# Titles of notes that joplin_task_sync.py generates (derived views, not sources).
TASK_LIST_TITLE = "00 - Task List"
KANBAN_TITLE    = "00 - Kanban Board"
WEEKLY_BOARD_TITLE    = "00 - Weekly Board"

# Task Sync's own default. The dashboard does NOT use it: see notebook_visibility.py (Trash only,
# everything else from the GUI) and EXCLUDED_NOTEBOOKS in .env.example.
EXCLUDED_ROOT_NOTEBOOKS = {"Personal", "Trash"}
EXCLUDED_NOTE_TITLES    = {"Todo", "To Do List", "00 - To Do List"}

TASK_RE = re.compile(
    r'^(?P<indent>\s*)(?P<bullet>[-*+]) \[(?P<checked>[ xX])\] (?P<text>.+?)(?:\s*<!-- tid:(?P<tid>[a-z0-9]{6}) -->)?$'
)

# Owner / due-date extraction patterns.
# Priority: explicit (Owner: X) field > **Name:** bold prefix > Name: plain prefix.
OWNER_EXPLICIT_RE = re.compile(r'\(Owner:\s*([^,;)\n]+)', re.IGNORECASE)
OWNER_BOLD_RE     = re.compile(r'^\*\*([^*]+?):?\*\*')   # handles **Name:** and **Name**:
OWNER_PLAIN_RE    = re.compile(r'^([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)\s*:')
DUE_RE            = re.compile(r'Due:\s*([^,;)\n]+)', re.IGNORECASE)

# Owner values that map to the "Unassigned" column
_UNASSIGNED_OWNERS = {
    "not specified", "not identified", "not mentioned", "n/a",
    "speaker 1", "speaker 2", "speaker 3", "participant",
    "team", "consultant", "not stated", "various",
}

# Regex to match the full owner specification inside a parenthetical,
# stopping before ", Due:" or the closing ")".
# Handles multi-owner fields: (Owner: Speaker 2 drafts, Speaker 1 structures, Due: ...)
OWNER_REPLACE_RE = re.compile(
    r'\(Owner:\s*.+?(?=,\s*[Dd]ue:|\))',
    re.DOTALL,
)


def _is_unassigned_name(name: str) -> bool:
    """
    Return True if this owner name should map to the 'Unassigned' column.
    Handles exact matches AND "Speaker N..." variants produced by meeting
    transcription (e.g. "Speaker 2 drafts", "Speaker 1 structures").
    """
    n = name.lower().strip()
    if n in _UNASSIGNED_OWNERS:
        return True
    # Catch "Speaker 1 something", "Speaker 2 drafts", etc.
    if re.match(r'^speaker\s+\d', n):
        return True
    return False


def parse_tasks(body: str) -> list[dict]:
    out = []
    for i, line in enumerate(body.splitlines()):
        m = TASK_RE.match(line)
        if m:
            out.append({
                "line_index": i,
                "indent":     m.group("indent"),
                "checked":    m.group("checked") in "xX",
                "text":       m.group("text").strip(),
                "tid":        m.group("tid"),
                "raw":        line,
            })
    return out


def extract_owners(text: str) -> list[str]:
    """
    Return a list of owner names parsed from task text.
    Falls back to ["Unassigned"] when no owner can be determined.
    Tasks with multiple owners ("Vipul / Jason") produce one entry per owner
    so the card appears in each person's kanban column.
    """
    # 1. Explicit (Owner: X, ...) field — most reliable source
    m = OWNER_EXPLICIT_RE.search(text)
    if m:
        raw = m.group(1).strip()
        if _is_unassigned_name(raw):
            return ["Unassigned"]
        parts = re.split(r'\s*/\s*|\s+and\s+', raw)
        owners = [
            p.strip() for p in parts
            if p.strip() and not _is_unassigned_name(p.strip())
        ]
        if owners:
            return owners
        return ["Unassigned"]

    # 2. **Name:** bold prefix at line start
    m = OWNER_BOLD_RE.match(text)
    if m:
        name = m.group(1).strip()
        if not _is_unassigned_name(name):
            return [name]

    # 3. Name: plain prefix (single or two-word proper name starting with uppercase)
    m = OWNER_PLAIN_RE.match(text)
    if m:
        name = m.group(1).strip()
        if not _is_unassigned_name(name):
            return [name]

    return ["Unassigned"]


def extract_due(text: str) -> str:
    """Return the Due value from task text, or empty string."""
    m = DUE_RE.search(text)
    if m:
        due = m.group(1).strip()
        if due.lower() not in _UNASSIGNED_OWNERS and due.lower() not in {
            "not specified", "not identified", "not mentioned", "n/a",
        }:
            return due
    return ""


def _normalize_date(due_str: str) -> Optional[str]:
    """
    Parse a due date string in any supported format and return it as a
    canonical YYYY-MM-DD string.  Returns None if the string is empty,
    unparseable, or clearly not a real date ("Not specified", etc.).

    Handles formats produced by the meeting recorder and by manual entry:
        5/3/2026   (M/D/YYYY  — meeting recorder default)
        2026-05-03 (ISO)
        May 3, 2026 / May 3 2026 / May. 3, 2026
    """
    if not due_str:
        return None
    for fmt in (
        "%Y-%m-%d",
        "%m/%d/%Y",
        "%B %d, %Y",
        "%B %d %Y",
        "%b %d, %Y",
        "%b. %d, %Y",
        "%d %B %Y",
        "%d %b %Y",
    ):
        try:
            return datetime.strptime(due_str.strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None
