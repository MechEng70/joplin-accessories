"""meeting_core.actions: keep undated or ownerless checkboxes out of finished notes (v2.3).

Since v2.1 the prompts let an action item go out with no due date, and an unclear owner
became Jason. Task Sync and the dashboard turn every "- [ ]" line into a task, so those
became undated tasks. Now a checkbox needs a stated owner and a real date on or after the
meeting date:

    - [ ] Text (Owner: Name, due: YYYY-MM-DD)

Anything else moves, never dropped, to a plain bullet under

    ## Proposed (needs a date or owner)
    - Text (Owner: Name or not stated)

The prompt asks for this too; enforce() makes sure of it after the model replies. Pure: no
GTK, no storage, no network.
"""

import datetime
import re

PROPOSED_HEADING = "## Proposed (needs a date or owner)"

# Owner values that do not name anyone.
PLACEHOLDER_OWNERS = {
    "", "not stated", "not identified", "not specified", "unknown", "unassigned", "tbd", "tba",
    "none", "n/a", "na", "?", "someone", "anyone", "team", "the team", "all", "everyone",
}
_SPEAKER_RE = re.compile(r"^speaker\s*\d*$", re.I)

_CHECKBOX_RE = re.compile(r"^(?P<indent>\s*)[-*+] \[[ xX]\]\s+(?P<rest>.*\S)\s*$")
_BULLET_RE = re.compile(r"^\s*[-*+]\s+(?P<rest>.*\S)\s*$")
_TAIL_RE = re.compile(r"\s*\((?P<inner>[^()]*)\)\s*$")
_OWNER_RE = re.compile(r"\bowner\s*:\s*(?P<v>[^,;]*)", re.I)
_DUE_RE = re.compile(r"\bdue\s*:\s*(?P<v>[^,;]*)", re.I)
_HEADING_RE = re.compile(r"^#{1,6}\s")
_RULE_RE = re.compile(r"^\s*---\s*$")


def _split_item(rest: str) -> tuple[str, str, str]:
    """(text, owner, due) from the part of a list line after the checkbox or bullet. Owner and due
    come from a trailing "(Owner: ..., due: ...)"; either may be missing ("")."""
    m = _TAIL_RE.search(rest)
    if m and (_OWNER_RE.search(m.group("inner")) or _DUE_RE.search(m.group("inner"))):
        inner = m.group("inner")
        o, d = _OWNER_RE.search(inner), _DUE_RE.search(inner)
        return rest[:m.start()].strip(), (o.group("v").strip() if o else ""), (d.group("v").strip() if d else "")
    return rest.strip(), "", ""


def owner_stated(owner: str) -> bool:
    o = " ".join(owner.split()).strip(" .").lower()
    return bool(o) and o not in PLACEHOLDER_OWNERS and not _SPEAKER_RE.match(o)


def due_valid(due: str, meeting_date: str) -> bool:
    """A real YYYY-MM-DD date, not before the meeting date."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due or ""):
        return False
    try:
        d = datetime.date.fromisoformat(due)
        return d >= datetime.date.fromisoformat(meeting_date)
    except ValueError:
        return False


def _proposed_line(text: str, owner: str, due: str) -> str:
    who = " ".join(owner.split()) if owner_stated(owner) else "not stated"
    return f"- {text} (Owner: {who}" + (f", due: {due}" if due else "") + ")"


def _blocks(body: str) -> list[dict]:
    """The note as blocks: each starts at a heading or a "---" rule (head), or at the top (head
    None), with the lines up to the next one."""
    blocks = [{"head": None, "lines": []}]
    for line in body.split("\n"):
        if _HEADING_RE.match(line) or _RULE_RE.match(line):
            blocks.append({"head": line, "lines": []})
        else:
            blocks[-1]["lines"].append(line)
    return blocks


def _has_items(lines: list[str]) -> bool:
    return any(l.strip() and l.strip().rstrip(".").lower() != "none" for l in lines)


def _insert_before_trailing_blanks(lines: list[str], new: list[str]) -> None:
    at = len(lines)
    while at > 0 and not lines[at - 1].strip():
        at -= 1
    lines[at:at] = new


def enforce(body: str, meeting_date: str) -> tuple[str, dict]:
    """Every checkbox with a stated owner and a valid due date stays where it is, in the
    standard form. Every other checkbox becomes a plain bullet under PROPOSED_HEADING: the
    model's own Proposed section if there is one, else a new one right after the section the
    first such item came from. A checkbox inside Proposed loses its box. A section emptied by
    the move says None. Nothing is dropped. Returns (body, {"tasks": n, "proposed": m})."""
    blocks = _blocks(body)
    proposed = next((b for b in blocks if (b["head"] or "").strip().lower().startswith("## proposed")), None)
    moved: list[str] = []
    first_from = None
    for b in blocks:
        new_lines, moved_here = [], False
        for line in b["lines"]:
            m = _CHECKBOX_RE.match(line)
            if not m:
                new_lines.append(line)
                continue
            text, owner, due = _split_item(m.group("rest"))
            if b is proposed:
                new_lines.append(_proposed_line(text, owner, due))
            elif owner_stated(owner) and due_valid(due, meeting_date):
                new_lines.append(f"{m.group('indent')}- [ ] {text} "
                                 f"(Owner: {' '.join(owner.split())}, due: {due})")
            else:
                moved.append(_proposed_line(text, owner, due))
                moved_here = True
        if moved_here:
            if first_from is None:
                first_from = b
            if not _has_items(new_lines) and not any(l.strip().rstrip(".").lower() == "none"
                                                     for l in new_lines):
                lead = 0
                while lead < len(new_lines) and not new_lines[lead].strip():
                    lead += 1
                new_lines.insert(lead if lead < len(new_lines) else 0, "None")
        b["lines"] = new_lines

    if moved:
        if proposed is not None:
            _insert_before_trailing_blanks(proposed["lines"], moved)
        else:
            new_block = {"head": PROPOSED_HEADING, "lines": [*moved, ""]}
            at = blocks.index(first_from) + 1
            prev = blocks[at - 1]["lines"]
            if prev and prev[-1].strip():
                prev.append("")
            blocks.insert(at, new_block)

    out: list[str] = []
    for b in blocks:
        if b["head"] is not None:
            out.append(b["head"])
        out.extend(b["lines"])
    new = "\n".join(out)
    return new, counts(new)


def counts(body: str) -> dict:
    """{"tasks": checkbox lines, "proposed": bullets under PROPOSED_HEADING}."""
    tasks = proposed = 0
    in_proposed = False
    for line in body.split("\n"):
        if _HEADING_RE.match(line) or _RULE_RE.match(line):
            in_proposed = line.strip().lower().startswith("## proposed")
            continue
        if _CHECKBOX_RE.match(line):
            tasks += 1
        elif in_proposed and _BULLET_RE.match(line):
            proposed += 1
    return {"tasks": tasks, "proposed": proposed}


def counts_label(c: dict) -> str:
    """'4 tasks, 6 proposed' (singular for 1)."""
    t, p = c.get("tasks", 0), c.get("proposed", 0)
    return f"{t} task{'' if t == 1 else 's'}, {p} proposed"


_ITEM_SECTION_RE = re.compile(r"^## (Action Items|Recommended Next Steps|Proposed)\b", re.M | re.I)


def save_step_label(body: str) -> str | None:
    """What the save step shows, e.g. '4 tasks, 6 proposed'. None for a note with no item
    sections and no checkboxes (a transcript, a LinkedIn draft)."""
    c = counts(body)
    if not c["tasks"] and not c["proposed"] and not _ITEM_SECTION_RE.search(body):
        return None
    return counts_label(c)
