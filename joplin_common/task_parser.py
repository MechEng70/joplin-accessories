"""Task-line parser shared by the dashboard and Joplin Task Sync.

One copy for both tools (joplin_common/), so the per-notebook lists, the boards and
the dashboard always read a line the same way. Pure: no I/O.

- parse_tasks: checkbox lines and their tid markers.
- extract_owners: owner names, split on &, +, /, commas and " and ".
- extract_due / _normalize_date: the due value (commas allowed, "May 14, 2026") and
  its YYYY-MM-DD form, through task_edit's due reader (the dashboard's rule).
- strip_rollup_suffix: removes the "(from <home notebook>)" link Task Sync adds to
  roll-up rows, so it never reaches a source line.
"""

import re
from typing import Optional

from . import task_edit as _te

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
        parts = _te.owner_tokens(raw)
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
    """The due value as written ("May 14, 2026", "5/3/2026", "before the call"), or "".
    Read with task_edit's rule: inside the (Owner: ..., due: ...) parenthetical the value
    may contain commas and ends at ", owner:" / ";" / ")". Placeholders ("Not specified",
    "TBD", "n/a") read as no due."""
    span = _te._find_due(text or "")
    if not span or not span[2]:
        return ""
    value = span[2]
    core = value.strip().rstrip(".!").strip().lower()
    if core in _te.NO_DUE_WORDS or core in _UNASSIGNED_OWNERS:
        return ""
    return value


def _normalize_date(due_str: str) -> Optional[str]:
    """YYYY-MM-DD for a due value, or None. Any form task_edit.parse_date reads
    (2026-05-03, 5/3/2026, May 3, 2026, 3 May 2026, ...), else the first real date
    inside free text ("before May 3, 2026"), the same as the dashboard."""
    if not due_str:
        return None
    d = _te.parse_date(due_str) or _te._date_in_text(due_str)
    return d.isoformat() if d else None


# Task Sync puts this after the text of a roll-up row, before the tid marker:
#   - [ ] text _(from [Home notebook](:/<note id>))_ <!-- tid:abc123 -->
# Tolerates the Rich Text editor's rewrites (*...* emphasis, backslash escapes).
ROLLUP_SUFFIX_RE = re.compile(
    r'\s*[_*]?\\?\(from \\?\[[^\]\n]*?\\?\]\(:/[0-9a-fA-F]{32}\)\\?\)[_*]?\s*$')


def strip_rollup_suffix(text: str) -> str:
    """Task text without a trailing roll-up "(from <home>)" link."""
    return ROLLUP_SUFFIX_RE.sub("", text or "")
