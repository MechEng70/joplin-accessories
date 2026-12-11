"""Pure helpers for reading and rewriting one task line.

No Flask, no HTTP, no storage. Everything works on strings so it can be tested
without Joplin. A task line looks like:

    - [ ] text (Owner: Name, due: YYYY-MM-DD) <!-- tid:abc123 -->

Rules:
- Reading never rewrites anything.
- Writing changes exactly one line and leaves every other character alone
  (indent, line ending, tid marker, text).
"""

import re
from datetime import date, datetime
from typing import Optional

LINE_RE = re.compile(
    r'^(?P<head>\s*[-*+] \[)(?P<mark>[ xX])(?P<mid>\] )'
    r'(?P<body>.+?)(?P<tail>\s*<!-- tid:(?P<tid>[a-z0-9]{6}) -->)?$'
)

DATE_FORMATS = (
    "%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y",
    "%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b. %d, %Y", "%b %d %Y",
    "%d %B %Y", "%d %b %Y",
)

_META_KEY_RE = re.compile(r'\b(?:owner|due)\s*:', re.I)
_DUE_KEY_RE = re.compile(r'\bdue\s*:\s*', re.I)
_DUE_END_RE = re.compile(r',\s*(?:owner|priority|status)\s*:|;', re.I)
_DUE_ANYWHERE_RE = re.compile(r'\bdue\s*:\s*([^,;)\n]+)', re.I)


class TaskLineError(Exception):
    """The line is not where or what the caller saw. Maps to HTTP 409."""


# ── Dates ─────────────────────────────────────────────────────────────────────

def parse_date(text) -> Optional[date]:
    """A calendar date from any supported form, or None."""
    s = (text or "").strip().replace("Sept ", "Sep ").replace("Sept. ", "Sep. ")
    if not s:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


# ── Line splitting ────────────────────────────────────────────────────────────

def _split_eol(line):
    content = line.splitlines()[0] if line else ""
    return content, line[len(content):]


def split_line(line):
    """(content, eol, match) for a task line; match is None for any other line."""
    content, eol = _split_eol(line)
    return content, eol, LINE_RE.match(content)


# ── Due-date location inside a task body ──────────────────────────────────────

def _meta_group(body):
    """The last '(...)' that holds Owner: or Due:, or None."""
    last = None
    for m in re.finditer(r'\([^()]*\)', body):
        if _META_KEY_RE.search(m.group(0)):
            last = m
    return last


def _find_due(body):
    """(start, end, value) of the 'due: value' span in body, or None.
    Prefers the metadata parenthetical; falls back to 'Due: x' anywhere
    (older notes). The value may contain commas ("May 14, 2026")."""
    g = _meta_group(body)
    if g:
        inner = g.group(0)[1:-1]
        base = g.start() + 1
        k = _DUE_KEY_RE.search(inner)
        if k:
            rest = inner[k.end():]
            e = _DUE_END_RE.search(rest)
            raw = rest[:e.start()] if e else rest
            end = base + k.end() + len(raw.rstrip())
            return base + k.start(), end, raw.strip()
    m = _DUE_ANYWHERE_RE.search(body)
    if m:
        raw = m.group(1)
        return m.start(), m.end(1) - (len(raw) - len(raw.rstrip())), raw.strip()
    return None


# Due values that say nothing. They read as no date and are not shown on the card.
NO_DUE_WORDS = {"not specified", "not mentioned", "not identified", "tbd", "n/a", "none", "unknown"}

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_DATE_IN_TEXT_RES = (
    re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}\b"),
    re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b"),
    re.compile(rf"\b{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}\b", re.I),
    re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH},?\s+\d{{4}}\b", re.I),
)


def _date_in_text(value):
    """First real date found anywhere in free text, in order of appearance, or None.
    The date wins over any weekday words around it."""
    found = []
    for rx in _DATE_IN_TEXT_RES:
        for m in rx.finditer(value):
            piece = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", m.group(0))
            d = parse_date(piece)
            if d:
                found.append((m.start(), d))
    return min(found)[1] if found else None


def parse_due(text):
    """(date or None, free_text or None) for a task's text.
    A date form gives (date, None). Anything else after 'due:' (for example
    'before next meeting' or 'not specified') gives (None, that text)."""
    span = _find_due(text or "")
    if not span:
        return None, None
    value = span[2]
    if not value:
        return None, None
    d = parse_date(value) or _date_in_text(value)
    if d:
        return d, None
    if value.strip().rstrip(".!").strip().lower() in NO_DUE_WORDS:
        return None, None
    return None, value


# ── Owners ────────────────────────────────────────────────────────────────────

def owner_key(name):
    """Any owner containing 'Jason' (for example 'Jason & Eduardo') is Jason."""
    return "Jason" if "jason" in (name or "").lower() else name


_OWNER_SPLIT_RE = re.compile(r"\s*(?:&|\+|/|,)\s*|\s+and\s+", re.I)  # "and" only as a separate word


def owner_tokens(owner):
    """Names inside one owner value: 'Jason & Katie' -> ['Jason', 'Katie']."""
    return [t.strip() for t in _OWNER_SPLIT_RE.split(owner or "") if t.strip()]


def normalize_owners(owners):
    """One entry per named person, so a shared task counts for and shows under each of them.
    Any name containing 'Jason' is Jason. Order kept, duplicates dropped."""
    seen, out = set(), []
    for o in owners or ["Unassigned"]:
        for tok in owner_tokens(o) or ["Unassigned"]:
            k = owner_key(tok)
            if k not in seen:
                seen.add(k)
                out.append(k)
    return out


def apply_aliases(owners, aliases):
    """Map names through the alias table (case-insensitive, one pass, no chains).
    Read-time only: the notes are not touched. Order kept, duplicates dropped."""
    if not isinstance(aliases, dict) or not aliases:
        return list(owners)
    table = {}
    for k, v in aliases.items():
        if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip() \
                and v.strip().lower() != "unassigned":
            table[k.strip().lower()] = v.strip()
    seen, out = set(), []
    for o in owners:
        name = table.get(o.strip().lower(), o)
        if name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out


# ── Rewrites (one line in, one line out) ──────────────────────────────────────

def _rebuild(m, mark, body, eol):
    return f"{m.group('head')}{mark}{m.group('mid')}{body}{m.group('tail') or ''}{eol}"


def set_due_line(line, iso):
    """Set due to iso (YYYY-MM-DD): replace whatever follows due:/Due: with
    'due: iso', or add it. Normalizes the date format, lowercases the key."""
    content, eol, m = split_line(line)
    if not m:
        raise TaskLineError("not a task line")
    body = m.group("body")
    span = _find_due(body)
    if span:
        s, e, _ = span
        body = f"{body[:s]}due: {iso}{body[e:]}"
    else:
        g = _meta_group(body)
        if g:
            inner = g.group(0)[1:-1]
            pos = g.start() + 1 + len(inner.rstrip())
            body = f"{body[:pos]}, due: {iso}{body[pos:]}"
        else:
            stripped = body.rstrip()
            body = f"{stripped} (due: {iso}){body[len(stripped):]}"
    return _rebuild(m, m.group("mark"), body, eol)


def clear_due_line(line):
    """Remove ', due: ...' and keep Owner. No due on the line: unchanged."""
    content, eol, m = split_line(line)
    if not m:
        raise TaskLineError("not a task line")
    body = m.group("body")
    span = _find_due(body)
    if not span:
        return line
    s, e, _ = span
    before, after = body[:s], body[e:]
    in_paren = _meta_group(body) is not None and _meta_group(body).start() < s < _meta_group(body).end()
    comma = re.search(r',\s*$', before)
    if comma:
        before = before[:comma.start()]
    else:
        lead = re.match(r'\s*,\s*', after)
        if lead:
            after = after[lead.end():]
    body = before + after
    if in_paren:
        body = re.sub(r'\s*\(\s*\)', '', body, count=1)
    return _rebuild(m, m.group("mark"), body, eol)


# ── Owner ─────────────────────────────────────────────────────────────────────

_OWNER_KEY_RE = re.compile(r'\bowner\s*:\s*', re.I)
_OWNER_END_RE = re.compile(r',\s*(?:due|priority|status)\s*:|;', re.I)
MAX_OWNER_NAME = 60


def clean_owner_name(name):
    """A name safe to write as 'Owner: <name>'. Raises ValueError (message is safe to show)."""
    from . import task_parser as tp
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Name is empty")
    n = name.strip()
    if len(n) > MAX_OWNER_NAME:
        raise ValueError(f"Name is too long (max {MAX_OWNER_NAME} characters)")
    if re.search(r'[,;()<>\x00-\x1f]', n) or '<!--' in n or '-->' in n:
        raise ValueError("Name cannot contain commas, semicolons, brackets or line breaks")
    if tp._is_unassigned_name(n) or n.lower() == "unassigned":
        raise ValueError("That name counts as unassigned")
    return n


def set_owner_line(line, name):
    """Write 'Owner: name' into one task line, keeping due: and the tid marker.
    Replaces the whole owner value (empty, placeholder, one name or several).
    No parenthetical yet: appends ' (Owner: name)' after the text."""
    name = clean_owner_name(name)
    content, eol, m = split_line(line)
    if not m:
        raise TaskLineError("not a task line")
    body = m.group("body")
    g = _meta_group(body)
    if g:
        inner = g.group(0)[1:-1]
        base = g.start() + 1
        k = _OWNER_KEY_RE.search(inner)
        if k:
            rest = inner[k.end():]
            e = _OWNER_END_RE.search(rest)
            cut = e.start() if e else len(rest)
            raw = rest[:cut]
            new_inner = inner[:k.end()] + name + raw[len(raw.rstrip()):] + rest[cut:]
        else:
            new_inner = f"Owner: {name}, " + inner.lstrip()
        body = body[:base] + new_inner + body[base + len(inner):]
    else:
        stripped = body.rstrip()
        body = f"{stripped} (Owner: {name}){body[len(stripped):]}"
    return _rebuild(m, m.group("mark"), body, eol)


# Names inside one owner value, with the separators between them kept as written.
_OWNER_SEP_RE = re.compile(r"(\s*(?:&|\+|/|,)\s*|\s+and\s+)", re.I)


def _owner_value_span(body):
    """(start, end, value) of the text after 'Owner:' in the metadata parenthetical, or None."""
    g = _meta_group(body)
    if not g:
        return None
    inner = g.group(0)[1:-1]
    k = _OWNER_KEY_RE.search(inner)
    if not k:
        return None
    rest = inner[k.end():]
    e = _OWNER_END_RE.search(rest)
    raw = (rest[:e.start()] if e else rest).rstrip()
    start = g.start() + 1 + k.end()
    return start, start + len(raw), raw


def owner_text(line):
    """The raw text after 'Owner:' on a task line as written (for example 'Speaker 2'), or None
    when the line has no Owner field. Read only."""
    m = split_line(line)[2]
    span = _owner_value_span(m.group("body")) if m else None
    return span[2].strip() or None if span else None


def _owner_parts(value):
    """[[separator_before, name], ...]; the first separator is ''."""
    bits = _OWNER_SEP_RE.split(value)
    return [["" if i == 0 else bits[i - 1], bits[i]] for i in range(0, len(bits), 2) if bits[i].strip()]


def _is_name(raw, name, aliases):
    """Does the raw name in the note stand for the name the card shows?
    Case-insensitive; follows the alias map and the any-'Jason'-is-Jason rule."""
    want = name.strip().lower()
    return (raw.strip().lower() == want
            or apply_aliases([raw], aliases)[0].strip().lower() == want
            or owner_key(raw).strip().lower() == want)


def _rejoin(parts):
    """Join parts, dropping a name that already appeared (same person, any spelling)."""
    seen, out = set(), []
    for sep, name in parts:
        key = owner_key(name).strip().lower()
        if key in seen:
            continue
        seen.add(key)
        out.append((sep if out else "") + name)
    return "".join(out)


def _write_owner_value(line, m, eol, span, value):
    body = m.group("body")
    s, e, _ = span
    return _rebuild(m, m.group("mark"), body[:s] + value + body[e:], eol)


def replace_owner_line(line, old, new, aliases=None):
    """Change one name inside a (possibly shared) owner. 'Jason & Katie' with Katie -> 'Katie Pitz'
    gives 'Jason & Katie Pitz'. Other names and the separators stay. TaskLineError when the
    name is not in the line's Owner field (it changed, or the owner is only a **Name:** prefix)."""
    new = clean_owner_name(new)
    content, eol, m = split_line(line)
    if not m:
        raise TaskLineError("not a task line")
    span = _owner_value_span(m.group("body"))
    if not span:
        raise TaskLineError("no owner field on this line")
    parts = _owner_parts(span[2])
    hits = [p for p in parts if _is_name(p[1], old, aliases)]
    if not hits:
        raise TaskLineError("that owner is not on this line any more")
    for p in hits:
        p[1] = new
    value = _rejoin(parts)
    return line if value == span[2] else _write_owner_value(line, m, eol, span, value)


def add_owner_line(line, new):
    """Add a person to the Owner field ('Jason' + Mary -> 'Jason & Mary'). Already there: unchanged."""
    new = clean_owner_name(new)
    content, eol, m = split_line(line)
    if not m:
        raise TaskLineError("not a task line")
    span = _owner_value_span(m.group("body"))
    if not span or not span[2].strip():
        raise TaskLineError("no owner field on this line")
    parts = _owner_parts(span[2])
    if any(owner_key(p[1]).strip().lower() == owner_key(new).strip().lower() for p in parts):
        return line
    value = _rejoin(parts + [[" & ", new]])
    return _write_owner_value(line, m, eol, span, value)


def set_done_line(line):
    content, eol, m = split_line(line)
    if not m:
        raise TaskLineError("not a task line")
    return _rebuild(m, "x", m.group("body"), eol)


# ── Finding the line in a note body ───────────────────────────────────────────

def locate_line(body, tid, text=None):
    """Index (into body.splitlines(keepends=True)) of the task line.

    Tagged task (6-char tid): the line carrying that marker.
    Untagged (tid 'line-<note>-<index>'): the unchecked, untagged line whose
    text equals `text`; prefer the original index, else the only match.
    When `text` is given, the line's current text must equal it: otherwise the
    line was edited in Joplin since the dashboard read it.
    Raises TaskLineError when the line is not found or no longer matches."""
    lines = body.splitlines(keepends=True)
    parsed = []
    for i, raw in enumerate(lines):
        content, _, m = split_line(raw)
        if m:
            parsed.append((i, m, m.group("body").strip()))
    if tid.startswith("line-"):
        if not text:
            raise TaskLineError("untagged task needs its text")
        try:
            want_idx = int(tid.rsplit("-", 1)[1])
        except ValueError:
            want_idx = -1
        cands = [(i, m) for i, m, t in parsed if not m.group("tid") and t == text]
        hit = next((c for c in cands if c[0] == want_idx), None)
        if hit is None and len(cands) == 1:
            hit = cands[0]
        if hit is None:
            raise TaskLineError("line changed")
        return hit[0]
    for i, m, t in parsed:
        if m.group("tid") == tid:
            if text is not None and t != text:
                raise TaskLineError("line changed")
            return i
    raise TaskLineError("line not found")


# A due remark in its own parentheses, e.g. "(No due date specified.)" or "(Due before the meeting)".
_NO_DUE_PHRASE_RE = re.compile(r'^(?:no\s+due(?:\s+date)?(?:\s+(?:specified|mentioned|identified|given|set))?|due(?:\s+date)?\s+(?:not\s+(?:specified|mentioned|identified)|tbd|unknown|n/a|none))$', re.I)


def normalize_due_paren(line):
    """Fold a due remark that sits in its own parentheses into the metadata parenthetical.
    A placeholder ("No due date specified.") is dropped. Real text ("Due before the meeting")
    becomes 'due: before the meeting' inside '(Owner: ...)'. No metadata parenthetical, or one
    that already has a due: leaves the line alone."""
    content, eol, m = split_line(line)
    if not m:
        return line
    body = m.group("body")
    g = _meta_group(body)
    if not g:
        return line
    for lm in re.finditer(r'\(([^()]*)\)', body):
        if lm.start() == g.start():
            continue
        inner = lm.group(1).strip()
        core = inner.rstrip(".!").strip()
        if _NO_DUE_PHRASE_RE.match(core) or core.lower() in NO_DUE_WORDS:
            rest = body[:lm.start()].rstrip() + (" " if body[lm.end():].strip() else "") + body[lm.end():].lstrip()
            return _rebuild(m, m.group("mark"), rest, eol)
        dm = re.match(r'due(?:\s+date)?\s+(?!:)(.+)$', core, re.I)
        if dm and not _DUE_KEY_RE.search(g.group(0)):
            text = dm.group(1).strip()
            gi = g.group(0)[1:-1].rstrip()
            merged = f"({gi}, due: {text})"
            if lm.end() <= g.start():
                new = body[:lm.start()].rstrip() + " " + merged + body[g.end():]
            else:
                new = body[:g.start()] + merged + body[g.end():lm.start()].rstrip() + body[lm.end():]
            return _rebuild(m, m.group("mark"), new, eol)
    return line


def edit_body(body, tid, text, op, iso=None, owner=None, old=None, aliases=None):
    """Apply op ('due', 'clear', 'done', 'owner', 'owner_replace', 'owner_add') to one task line of a note body.
    Returns (new_body, new_line_text). Every other line is untouched.
    Raises TaskLineError when the line changed."""
    idx = locate_line(body, tid, text)
    lines = body.splitlines(keepends=True)
    old_line = lines[idx]
    if op == "due":
        new = set_due_line(old_line, iso)
    elif op == "clear":
        new = clear_due_line(old_line)
    elif op == "done":
        new = set_done_line(old_line)
    elif op == "owner":
        new = set_owner_line(old_line, owner)
    elif op == "owner_replace":
        new = replace_owner_line(old_line, old, owner, aliases)
    elif op == "owner_add":
        new = add_owner_line(old_line, owner)
    else:
        raise ValueError(op)
    if op != "done":
        new = normalize_due_paren(new)
    lines[idx] = new
    _, _, m = split_line(new)
    return "".join(lines), m.group("body").strip()


# ── Buckets ───────────────────────────────────────────────────────────────────

def bucket_for(due, today):
    """Board column for a due date: overdue, today, tomorrow, week (today+2 to
    today+6), later (today+7 on), nodate. Dates are calendar days in the
    caller's time zone; the caller passes that zone's today."""
    if due is None:
        return "nodate"
    n = (due - today).days
    if n < 0:
        return "overdue"
    if n == 0:
        return "today"
    if n == 1:
        return "tomorrow"
    if n <= 6:
        return "week"
    return "later"


def owner_field_names(line):
    """Raw names in a task line's Owner field, or None when the line has no Owner field."""
    m = split_line(line)[2]
    span = _owner_value_span(m.group("body")) if m else None
    return [p[1] for p in _owner_parts(span[2])] if span else None
