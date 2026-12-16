"""
meeting_core.cli: the command line front end (Phase 1.5). No GTK.

  python -m meeting_core summarize [--history N] [--profile ID] [--attendees TEXT] [--meeting-date D]
                                   [--parts title,attendees,actions] [--save --notebook PATH]
  python -m meeting_core reprocess --retitle [--limit N] [--since D] [--notebook TEXT]      (dry run)
  python -m meeting_core reprocess --retitle --apply FILE [--yes]                          (writes titles)
  python -m meeting_core reprocess --retitle --undo FILE [--yes]                           (puts old titles back)

summarize runs the summary step on a stored transcript and prints the result. It writes nothing to
Joplin unless --save is given. reprocess --retitle proposes new titles for old notes titled
"Meeting Notes - <timestamp>"; the dry run changes nothing in Joplin, and applying changes the title
field only, never a note body.

Run it from the folder that holds meeting_core (the install folder, or meeting-recorder/linux).
"""

import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path

from meeting_core.actions import save_step_label
from meeting_core import joplin, store, summarize
from meeting_core.context import fallback_title, history_meeting_start
from meeting_core.profiles import load_profiles

OLD_TITLE_RE = re.compile(r"^Meeting Notes - \d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
DEFAULT_LIMIT = 20


# ── Helpers ─────────────────────────────────────────────────────────────────

def retitle_dir() -> Path:
    """Proposals and undo files live in the data folder, never in the repo (they hold note titles)."""
    return store.SETTINGS_FILE.parent / "retitle"


def _write_private_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _stamp() -> str:
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def excluded_tops(args) -> set[str]:
    """Lower-cased top-level notebook titles to leave alone: settings.json list plus --exclude."""
    return {n.strip().lower() for n in store.get_retitle_excludes() + (args.exclude or []) if n.strip()}


def is_excluded(notebooks, folder_id: str, excluded: set[str]) -> bool:
    """True when the note's top-level notebook (any depth below it) is excluded."""
    chain = joplin.folder_chain(notebooks, folder_id)
    return bool(chain) and chain[0].strip().lower() in excluded


def _title_ok(title) -> bool:
    """A proposed title must be one line in the TITLE shape and must not name the user."""
    return (isinstance(title, str) and "\n" not in title and "\r" not in title
            and summarize.split_title("TITLE: " + title)[0] == title.strip())


# ── summarize ───────────────────────────────────────────────────────────────

def _cmd_summarize(args, out) -> int:
    rows = store.load_history()
    if not rows:
        out("The transcript history is empty.")
        return 1
    try:
        entry = rows[args.history]
    except IndexError:
        out(f"No history entry {args.history} (there are {len(rows)}; use -1 for the newest).")
        return 1
    started = history_meeting_start(entry)
    meeting_date = args.meeting_date or started.strftime("%Y-%m-%d")
    attendees = args.attendees if args.attendees is not None else entry.get("attendees", "")

    profiles = load_profiles()
    profile = next((p for p in profiles if p["id"] == args.profile), None)
    if profile is None:
        out("Unknown profile. Choose one of: " + ", ".join(p["id"] for p in profiles))
        return 2

    out(f"entry {args.history}: {entry.get('audio_name', '?')}, meeting date {meeting_date}, "
        f"attendees: {attendees or '(unknown)'}, profile: {profile['id']}")
    title, body = summarize.summarize_note(entry["transcript"], profile=profile, attendees=attendees,
                                           meeting_date=meeting_date)
    shown_title = title or fallback_title(started) + "   (fallback: no usable TITLE line)"
    parts = {p.strip() for p in args.parts.split(",")}
    if "all" in parts or "title" in parts:
        out(f"TITLE: {shown_title}")
    if "all" in parts:
        out("")
        out(body)
    else:
        if "attendees" in parts:
            out(_section(body, r"\*\*Attendees:\*\*", r"\n\*\*Location|\n\*\*Agenda|\n## "))
        if "actions" in parts:
            out(_section(body, r"## Action Items", r"\n## "))
            proposed = _section(body, r"## Proposed", r"\n## ")
            if proposed.strip():
                out(proposed)
    if profile.get("title_line"):
        problems = summarize.action_section_problems(body)
        out("action items check: " + ("ok" if not problems else "; ".join(problems)))
    label = save_step_label(body)
    if label:
        out(f"items: {label}")

    if args.save:
        if not args.notebook:
            out("--save needs --notebook (a full path like 'Parent / Child', or an id).")
            return 2
        nb = joplin.find_notebook(joplin.get_notebooks(), args.notebook)
        if nb is None:
            out(f"No notebook {args.notebook!r}. Nothing was saved.")
            return 1
        joplin.create_joplin_note(title or fallback_title(started), body, nb["id"])
        out(f"Saved to notebook {args.notebook!r}.")
    else:
        out("(dry run: nothing was written to Joplin)")
    return 0


def _section(body: str, start: str, stop: str) -> str:
    m = re.search(start + r".*?(?=" + stop + r"|\Z)", body, re.S)
    return m.group(0).strip() if m else "(section not found)"


# ── reprocess --retitle ─────────────────────────────────────────────────────

def _find_old_notes(args, notebooks):
    """
    Notes whose title is exactly the old pattern, newest first, narrowed by --since and --notebook.
    Returns (found, skipped_by_exclusion); excluded notes do not count toward --limit.
    """
    excluded = excluded_tops(args)
    skipped = 0
    since_ms = None
    if args.since:
        since_ms = datetime.datetime.strptime(args.since, "%Y-%m-%d").timestamp() * 1000
    found = []
    for note in joplin.list_notes():
        if since_ms is not None and note.get("created_time", 0) < since_ms:
            break                                       # newest first: everything after is older
        if not OLD_TITLE_RE.match(note.get("title", "")):
            continue
        if is_excluded(notebooks, note.get("parent_id", ""), excluded):
            skipped += 1
            continue
        path = joplin.folder_path(notebooks, note.get("parent_id", ""))
        if args.notebook and args.notebook.lower() not in path.lower():
            continue
        found.append((note, path))
        if len(found) >= args.limit:
            break
    return found, skipped


def _retitle_dry_run(args, out) -> int:
    notebooks = joplin.get_notebooks()
    found, skipped = _find_old_notes(args, notebooks)
    if skipped:
        out(f"Skipped {skipped} note(s) in excluded notebooks ({', '.join(sorted(excluded_tops(args)))}).")
    if not found:
        out("No notes with an old 'Meeting Notes - <timestamp>' title were found.")
        return 0
    generics = store.get_retitle_generics()
    out(f"Found {len(found)} note(s). Asking the model for one title each ({len(found)} API call(s)). "
        "Nothing in Joplin will change.\n")
    entries = []
    for i, (note, path) in enumerate(found, 1):
        old = note["title"]
        new, why = None, ""
        try:
            body = joplin.get_note(note["id"], fields="id,title,body")["body"]
            date = summarize.note_meeting_date(body, old)
            if date is None:
                why = "no meeting date found"
            else:
                chain = joplin.folder_chain(notebooks, note.get("parent_id", ""))
                new = summarize.propose_title(body, date, chain, generics)
                if new is None or not _title_ok(new):
                    new, why = None, "the model's title did not pass the title rules"
        except Exception as e:                            # one bad note must not stop the list
            why = f"error: {type(e).__name__}"
        entries.append({"id": note["id"], "old_title": old, "new_title": new, "notebook": path})
        out(f"{i}. {old}")
        out(f"   -> {new if new else '(no proposal: ' + why + ')'}")
        out(f"   in {path or '(unknown notebook)'}")
    target = retitle_dir() / f"proposal-{_stamp()}.json"
    _write_private_json(target, entries)
    n_new = sum(1 for e in entries if e["new_title"])
    out(f"\n{n_new} proposal(s) saved to {target}")
    out("Edit that file to skip a note (delete its entry). Nothing in Joplin was changed.")
    out(f"To apply after you approve:  python -m meeting_core reprocess --retitle --apply {target}")
    return 0


def _load_entries(path: str, out):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ValueError("not a list")
        return [e for e in data if isinstance(e, dict)]
    except (OSError, ValueError) as e:
        out(f"Could not read {path}: {e}")
        return None


def _confirm(prompt: str, args, input_fn, out) -> bool:
    if args.yes:
        return True
    return input_fn(prompt).strip().lower() == "yes"


def _retitle_apply(args, out, input_fn) -> int:
    entries = _load_entries(args.apply, out)
    if entries is None:
        return 1
    todo = [e for e in entries
            if e.get("id") and OLD_TITLE_RE.match(str(e.get("old_title", ""))) and _title_ok(e.get("new_title"))]
    skipped = len(entries) - len(todo)
    excluded = excluded_tops(args)
    notebooks = joplin.get_notebooks() if todo else []
    if not todo:
        out(f"Nothing to apply ({skipped} entr{'y' if skipped == 1 else 'ies'} without a valid proposal).")
        return 0
    for e in todo:
        out(f"{e['old_title']}\n   -> {e['new_title']}\n   in {e.get('notebook') or '(unknown notebook)'}")
    if not _confirm(f"\nType 'yes' to change the title of {len(todo)} note(s) (titles only, bodies are never touched): ",
                    args, input_fn, out):
        out("Cancelled. Nothing was changed.")
        return 0
    undo_path = retitle_dir() / f"undo-{_stamp()}.json"
    done, changed_meanwhile, failed, excluded_now = [], 0, 0, 0
    for e in todo:
        try:
            current = joplin.get_note(e["id"], fields="id,title,parent_id")
            if is_excluded(notebooks, current.get("parent_id", ""), excluded):
                excluded_now += 1
                out(f"refused (note is in an excluded notebook): {e['old_title']!r}")
                continue
            if current.get("title") != e["old_title"]:
                changed_meanwhile += 1
                out(f"skipped (title changed since the dry run): {current.get('title')!r}")
                continue
            joplin.update_note_title(e["id"], e["new_title"])
            done.append({"id": e["id"], "old_title": e["old_title"], "new_title": e["new_title"]})
            _write_private_json(undo_path, done)            # after each change, so a crash still leaves an undo file
        except Exception as ex:
            failed += 1
            out(f"failed: {e['old_title']!r}: {type(ex).__name__}")
    out(f"\nRetitled {len(done)}; skipped {skipped + changed_meanwhile}; refused (excluded notebook) {excluded_now}; failed {failed}.")
    if done:
        out(f"Undo file: {undo_path}\nTo put the old titles back:  python -m meeting_core reprocess --retitle --undo {undo_path}")
    return 0 if not failed else 1


def _retitle_undo(args, out, input_fn) -> int:
    entries = _load_entries(args.undo, out)
    if entries is None:
        return 1
    entries = [e for e in entries if e.get("id") and e.get("old_title") and e.get("new_title")]
    if not entries:
        out("Nothing to undo.")
        return 0
    if not _confirm(f"Type 'yes' to put the old title back on {len(entries)} note(s): ", args, input_fn, out):
        out("Cancelled. Nothing was changed.")
        return 0
    restored = skipped = 0
    for e in entries:
        try:
            current = joplin.get_note(e["id"], fields="id,title")
            if current.get("title") != e["new_title"]:
                skipped += 1
                out(f"skipped (title changed since): {current.get('title')!r}")
                continue
            joplin.update_note_title(e["id"], e["old_title"])
            restored += 1
        except Exception as ex:
            skipped += 1
            out(f"failed: {e['old_title']!r}: {type(ex).__name__}")
    out(f"Restored {restored}; skipped {skipped}.")
    return 0


def _cmd_reprocess(args, out, input_fn) -> int:
    if not args.retitle:
        out("reprocess needs --retitle (the only reprocess action so far).")
        return 2
    if args.apply and args.undo:
        out("Use --apply or --undo, not both.")
        return 2
    if args.limit < 1:
        out("--limit must be at least 1.")
        return 2
    if args.since:
        try:
            datetime.datetime.strptime(args.since, "%Y-%m-%d")
        except ValueError:
            out("--since must look like 2026-12-01.")
            return 2
    if args.apply:
        return _retitle_apply(args, out, input_fn)
    if args.undo:
        return _retitle_undo(args, out, input_fn)
    return _retitle_dry_run(args, out)


# ── Entry point ─────────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m meeting_core", description="Meeting Recorder command line.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("summarize", help="run the summary step on a stored transcript (dry run unless --save)")
    s.add_argument("--history", type=int, default=-1, help="history entry, -1 is the newest (default)")
    s.add_argument("--profile", default="medical_device_meeting")
    s.add_argument("--attendees", default=None, help="free text; default is the entry's own")
    s.add_argument("--meeting-date", default=None, help="YYYY-MM-DD; default is the entry's meeting date")
    s.add_argument("--parts", default="all", help="all, or a comma list of title,attendees,actions")
    s.add_argument("--save", action="store_true", help="file the note in Joplin (needs --notebook)")
    s.add_argument("--notebook", default=None)

    r = sub.add_parser("reprocess", help="fix up old notes")
    r.add_argument("--retitle", action="store_true", help="propose new titles for old 'Meeting Notes - <timestamp>' notes")
    r.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    r.add_argument("--since", default=None, help="only notes created on or after YYYY-MM-DD")
    r.add_argument("--notebook", default=None, help="only notes whose notebook path contains this text")
    r.add_argument("--apply", default=None, metavar="FILE", help="write the titles in a proposal file (after you approve it)")
    r.add_argument("--undo", default=None, metavar="FILE", help="put back the old titles listed in an undo file")
    r.add_argument("--exclude", action="append", metavar="NOTEBOOK",
                   help="top-level notebook to leave alone, repeatable, added to the list in settings.json "
                        "(retitle_exclude_notebooks; default Beekeeping and Personal)")
    r.add_argument("--yes", action="store_true", help="skip the typed confirmation")
    return ap


def main(argv=None, out=print, input_fn=input) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "summarize":
        return _cmd_summarize(args, out)
    return _cmd_reprocess(args, out, input_fn)


if __name__ == "__main__":
    sys.exit(main())
