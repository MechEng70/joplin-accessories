"""Merge owner names: pure line and body helpers, no Flask, no storage.

Merging "Katie" and "Katie P" into "Katie Pitz" rewrites the Owner field of every
task line that names one of them (open and done lines). Other names in a shared
owner stay, separators stay, a name that ends up twice is kept once.
"""

from joplin_common import task_edit as te
from joplin_common import task_parser as tp


def _same(a, b):
    return te.owner_key(a).strip().lower() == te.owner_key(b).strip().lower()


def _norm(line):
    """A line compared loosely: non-breaking spaces and runs of spaces count as one space, ends trimmed.
    Joplin's editor can add a trailing non-breaking space to a line we wrote."""
    return " ".join(line.replace("\xa0", " ").split())


def _find(lines, want, used):
    """Index of the unused line equal to want: exact first, then equal ignoring space differences."""
    body = lambda l: l.rstrip("\r\n")  # noqa: E731
    for i, l in enumerate(lines):
        if i not in used and body(l) == want:
            return i
    w = _norm(want)
    for i, l in enumerate(lines):
        if i not in used and _norm(body(l)) == w:
            return i
    return None


def _tail(line):
    """Trailing spaces (and non-breaking spaces) of a line, line ending excluded."""
    c = line.rstrip("\r\n")
    return c[len(c.rstrip(" \xa0\t")):]


def clean_names(froms, to):
    """(froms, to): names cleaned, 'to' removed from froms, duplicates dropped. ValueError on bad input."""
    to = te.clean_owner_name(to)
    out, seen = [], set()
    for f in froms if isinstance(froms, list) else []:
        f = te.clean_owner_name(f)
        if f.lower() not in seen and f.lower() != to.lower():
            seen.add(f.lower())
            out.append(f)
    if not out:
        raise ValueError("Pick at least one name to merge")
    return out, to


def merge_line(line, froms, to, aliases=None):
    """The line with every name in froms replaced by to. TaskLineError when none of them is in
    the line's Owner field (the line changed, or the owner is only a **Name:** prefix)."""
    new, hit = line, False
    for f in froms:
        try:
            new = te.replace_owner_line(new, f, to, aliases)
            hit = True
        except te.TaskLineError:
            continue
    if not hit:
        raise te.TaskLineError("none of those names is on this line any more")
    return new


def matching_lines(body, froms, to, aliases=None):
    """[(index, old_line, new_line)] for every task line a merge would change."""
    out = []
    for i, line in enumerate((body or "").splitlines(keepends=True)):
        names = te.owner_field_names(line)
        if not names or not any(te._is_name(n, f, aliases) for n in names for f in froms):
            continue
        try:
            new = merge_line(line, froms, to, aliases)
        except te.TaskLineError:
            continue
        if new != line:
            out.append((i, line.rstrip("\r\n"), new.rstrip("\r\n")))
    return out


def prefix_only_count(body, froms):
    """Task lines owned by a from name only through a **Name:** prefix. A rewrite cannot change them."""
    n = 0
    for line in (body or "").splitlines():
        m = te.split_line(line)[2]
        if not m or te.owner_field_names(line) is not None:
            continue
        owners = tp.extract_owners(m.group("body"))
        if any(_same(o, f) for o in owners for f in froms):
            n += 1
    return n


def apply_to_body(body, expected_old_lines, froms, to, aliases=None):
    """Rewrite the lines the plan showed the user. (new_body, pairs[(old,new)], skipped[old_line]).
    A planned line that is no longer in the body, or no longer merges, is skipped, never guessed."""
    lines = (body or "").splitlines(keepends=True)
    pairs, skipped, used = [], [], set()
    for want in expected_old_lines:
        idx = _find(lines, want, used)
        if idx is None:
            skipped.append(want)
            continue
        try:
            new = merge_line(lines[idx], froms, to, aliases)
        except te.TaskLineError:
            skipped.append(want)
            continue
        used.add(idx)
        if new != lines[idx]:
            eol = lines[idx][len(lines[idx].rstrip("\r\n")):]
            lines[idx] = new.rstrip("\r\n") + eol
            pairs.append((want, new.rstrip("\r\n")))
    return "".join(lines), pairs, skipped


def undo_body(body, records):
    """Put old lines back where the line still equals what the merge wrote.
    records: [{old_line, new_line}] in write order. (new_body, restored count, skipped[new_line])."""
    lines = (body or "").splitlines(keepends=True)
    done, skipped, used = 0, [], set()
    for r in reversed(records):
        idx = _find(lines, r["new_line"], used)
        if idx is None:
            skipped.append(r["new_line"])
            continue
        used.add(idx)
        cur = lines[idx]
        eol = cur[len(cur.rstrip("\r\n")):]
        exact = cur.rstrip("\r\n") == r["new_line"]
        lines[idx] = (r["old_line"] if exact else r["old_line"].rstrip(" \xa0\t") + _tail(cur)) + eol
        done += 1
    return "".join(lines), done, skipped
