"""meeting_core.summarize: moved verbatim from meeting_gui.py (Phase 1.1). No GTK, no GLib."""

import datetime
import re
from meeting_core import actions
from meeting_core.config import CONFIG
from meeting_core.store import get_model
from meeting_core.profiles import ACTION_ITEM_RULES, ATTENDEES_KNOWN, ATTENDEES_UNKNOWN, TITLE_INSTRUCTION, USER_CONTEXT, USER_NAME_WORDS, WHO_RULE, load_profiles


def _format_transcript_note(audio_path: str, transcript: str, meeting_start=None) -> str:
    """
    Format a raw transcript as a Joplin note body.
    Used by the transcribe-only profile — no AI summarization involved.
    """
    from pathlib import Path as _P
    when      = meeting_start or datetime.datetime.now()
    date_str  = when.strftime("%Y-%m-%d")
    time_str  = when.strftime("%H:%M")
    filename  = _P(audio_path).name

    # Estimate duration from word count (rough: ~130 words/minute)
    word_count = len(transcript.split())
    mins       = word_count // 130
    secs       = (word_count % 130) * 60 // 130
    duration   = f"~{mins}m {secs:02d}s" if mins > 0 else f"~{secs}s"

    return (
        f"**Date:** {date_str}\n"
        f"**Time:** {time_str}\n"
        f"**Source:** {filename}\n"
        f"**Estimated Duration:** {duration}\n"
        f"**Words:** {word_count:,}\n\n"
        "---\n\n"
        "## Transcript\n\n"
        f"{transcript}\n"
    )

def attendees_context(attendees: str = "") -> str:
    """Prompt text for the free-text Attendees field (empty means unknown)."""
    names = " ".join((attendees or "").split())
    return ATTENDEES_KNOWN.format(names=names) if names else ATTENDEES_UNKNOWN

def build_prompt(profile: dict, transcript: str, date_str: str, attendees: str = "") -> str:
    """Fill a profile's prompt template. Placeholders a template lacks are ignored."""
    return profile.get("prompt", "{transcript}").format(
        transcript=transcript,
        date=date_str,
        user_context=USER_CONTEXT,
        attendees_context=attendees_context(attendees),
        title_instruction=TITLE_INSTRUCTION.format(date=date_str),
        action_item_rules=ACTION_ITEM_RULES.format(date=date_str, date_table=date_table(date_str)),
    )


def date_table(date_str: str, weeks: int = 3) -> str:
    """Monday of the meeting's week through `weeks` weeks, one week per line, the meeting day
    marked: 'Mon 2026-12-14, Tue 2026-12-15, Wed 2026-12-16 (meeting), ...'."""
    try:
        day = datetime.date.fromisoformat(date_str)
    except ValueError:
        return ""
    monday = day - datetime.timedelta(days=day.weekday())
    rows = []
    for w in range(weeks):
        cells = []
        for i in range(7):
            d = monday + datetime.timedelta(days=7 * w + i)
            cells.append(d.strftime("%a %Y-%m-%d") + (" (meeting)" if d == day else ""))
        rows.append(", ".join(cells))
    return "\n".join(rows)

_TITLE_LINE_RE  = re.compile(r"^\s*[*#_`\s]*TITLE\s*:[*_`\s]*(.*?)[*_`\s]*$", re.IGNORECASE)

_TITLE_VALUE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}) - (\S.*?) - (\S.*)$")

TITLE_MAX_LEN   = 150

def split_title(text: str, user_words: tuple = USER_NAME_WORDS) -> tuple[str | None, str]:
    """
    Parse and strip a first line "TITLE: YYYY-MM-DD - <who> - <topic>".
    Returns (title, body). title is None when the line is missing or malformed, or when <who>
    names the user (user_words), so the caller falls back to "Meeting Notes - <timestamp>".
    A TITLE line that is present but rejected is still removed from the body. A reply that opens
    with prose instead of a TITLE line comes back untouched with no title.
    """
    lines = text.lstrip().split("\n")
    m = _TITLE_LINE_RE.match(lines[0]) if lines and lines[0].strip() else None
    if not m:
        return None, text.strip()
    body = "\n".join(lines[1:]).strip()
    value = m.group(1)
    vm = _TITLE_VALUE_RE.match(value)
    if not vm:
        return None, body
    try:
        datetime.datetime.strptime(vm.group(1), "%Y-%m-%d")
    except ValueError:
        return None, body
    if user_words and re.search(r"\b(?:" + "|".join(map(re.escape, user_words)) + r")\b", vm.group(2), re.IGNORECASE):
        return None, body
    return value[:TITLE_MAX_LEN], body

_ACTION_ITEM_RE = re.compile(
    r"^- \[ \] (?P<text>\S.*) \(Owner: (?P<owner>[^;,()]+?), due: (?P<due>\d{4}-\d{2}-\d{2})\)$"
)

def action_item_problems(line: str) -> list[str]:
    """
    Check one action item line against "- [ ] Text (Owner: Name, due: YYYY-MM-DD)".
    Returns a list of problems; empty means the line is well formed.
    """
    problems = []
    if ";" in line:
        problems.append("semicolon")
    if re.search(r"not identified", line, re.IGNORECASE):
        problems.append("Not identified")
    if re.search(r"\bTBD\b", line, re.IGNORECASE):
        problems.append("TBD")
    m = _ACTION_ITEM_RE.match(line.strip())
    if not m:
        problems.append("format")
    elif m.group("due"):
        try:
            datetime.datetime.strptime(m.group("due"), "%Y-%m-%d")
        except ValueError:
            problems.append("bad date")
    return problems

_ACTION_SECTION_RE = re.compile(r"^## Action Items[ \t]*\n(.*?)(?=^## |^---[ \t]*$|\Z)", re.M | re.S)


def action_section_problems(body: str) -> list[str]:
    """
    Check the Action Items section of a finished note: either the single word None, or lines
    that each pass action_item_problems. Returns a list of problems; empty means fine.
    """
    m = _ACTION_SECTION_RE.search(body)
    if not m:
        return ["no Action Items section"]
    lines = [ln.strip() for ln in m.group(1).splitlines() if ln.strip()]
    if not lines:
        return ["empty Action Items section"]
    if lines in (["None"], ["None."]):
        return []
    return [f"{p}: {ln[:60]}" for ln in lines for p in action_item_problems(ln)]


def summarize(transcript: str, profile: dict | None = None, attendees: str = "",
              meeting_date: str | None = None) -> str:
    """
    Summarize transcript using the given profile. Returns the raw model text
    (including any TITLE line; see summarize_note for the parsed form).
    Falls back to the Medical Device Meeting profile if none provided.
    """
    import anthropic

    if profile is None:
        profiles = load_profiles()
        profile  = next((p for p in profiles if p["id"] == "medical_device_meeting"), profiles[0])

    date_str      = meeting_date or datetime.datetime.now().strftime("%Y-%m-%d")
    system_prompt = profile.get("system", "")
    user_prompt   = build_prompt(profile, transcript, date_str, attendees)

    client  = anthropic.Anthropic(api_key=CONFIG["anthropic_api_key"])
    message = client.messages.create(
        model=get_model(),
        max_tokens=2048,
        system=system_prompt,
        messages=[{"role": "user", "content": user_prompt}],
    )
    return message.content[0].text.strip()

RETITLE_BODY_MAX_CHARS = 6000
_BODY_DATE_RE = re.compile(r"\*\*Date:\*\*\s*(\d{4}-\d{2}-\d{2})")
_OLD_TITLE_DATE_RE = re.compile(r"Meeting Notes - (\d{4}-\d{2}-\d{2})")


def note_meeting_date(body: str, old_title: str = "") -> str | None:
    """The meeting date of a finished note: its Date line, else the date in a timestamp title."""
    for rx, text in ((_BODY_DATE_RE, body), (_OLD_TITLE_DATE_RE, old_title)):
        m = rx.search(text or "")
        if m:
            try:
                datetime.datetime.strptime(m.group(1), "%Y-%m-%d")
                return m.group(1)
            except ValueError:
                pass
    return None


def meaningful_parts(notebook_parts, generic_parts=()) -> list[str]:
    """A notebook path (top level first) without the generic container names, case-insensitive."""
    generic = {g.strip().lower() for g in generic_parts}
    return [p for p in notebook_parts if p.strip().lower() not in generic]


def build_retitle_prompt(note_body: str, meeting_date: str, notebook_parts=(), generic_parts=()) -> str:
    """The prompt for a retitle. The notebook path (minus generic containers) is a hint for the who."""
    parts = meaningful_parts(notebook_parts, generic_parts)
    hint = ""
    if parts:
        hint = (
            f"This note is filed in {' / '.join(parts)}. If no outside person or organization is named in "
            "the note, use the most specific meaningful part of that path as the who (for example 'Acme'). "
            "Use Unknown only when neither the note nor the path names one. "
        )
    if generic_parts:
        hint += ("Never use a generic container name such as "
                 + ", ".join(f"'{g}'" for g in generic_parts) + " as the who. ")
    return (
        f"{USER_CONTEXT}\n\n"
        "Below are meeting notes that already exist. Write their title. Reply with exactly one line and "
        "nothing else:\n"
        "TITLE: YYYY-MM-DD - <who> - <topic, under 8 words>\n"
        f"Use {meeting_date} as the date. {WHO_RULE} {hint}\n\n"
        "NOTES:\n" + note_body[:RETITLE_BODY_MAX_CHARS]
    )


def who_of_title(title: str) -> str | None:
    """The who part of 'YYYY-MM-DD - who - topic', or None when the title is not in that shape."""
    m = _TITLE_VALUE_RE.match(title or "")
    return m.group(2).strip() if m else None


def propose_title(note_body: str, meeting_date: str, notebook_parts=(), generic_parts=()) -> str | None:
    """
    A title for an existing note under the current title rules, from the note's own text (the
    transcript is not needed). notebook_parts is the note's notebook path, top level first; its
    meaningful part is a hint for the who. Returns "YYYY-MM-DD - who - topic", or None when the reply
    does not pass split_title (wrong shape, bad date, names the user) or the who is a generic
    container notebook name.
    """
    import anthropic

    prompt = build_retitle_prompt(note_body, meeting_date, notebook_parts, generic_parts)
    client  = anthropic.Anthropic(api_key=CONFIG["anthropic_api_key"])
    message = client.messages.create(
        model=get_model(),
        max_tokens=100,
        system="You write short titles for meeting notes. Reply with the title line only.",
        messages=[{"role": "user", "content": prompt}],
    )
    title, _ = split_title(message.content[0].text.strip())
    if title and (who_of_title(title) or "").lower() in {g.strip().lower() for g in generic_parts}:
        return None
    return title


def summarize_note(transcript: str, profile: dict | None = None, attendees: str = "",
                   meeting_date: str | None = None) -> tuple[str | None, str]:
    """summarize() then split_title() for profiles flagged title_line, then, for profiles flagged
    enforce_actions (and the default), actions.enforce(): a checkbox without a stated owner and a
    due date on or after the meeting date moves to Proposed. Every path that files a summary
    (new recording, Resume Pending, history re-summarize, the CLI) comes through here.
    Returns (title, body)."""
    raw = summarize(transcript, profile=profile, attendees=attendees, meeting_date=meeting_date)
    if profile is None or profile.get("title_line"):
        title, body = split_title(raw)
    else:
        title, body = None, raw
    if profile is None or profile.get("enforce_actions"):
        date_str = meeting_date or datetime.datetime.now().strftime("%Y-%m-%d")
        body, _ = actions.enforce(body, date_str)
    return title, body
