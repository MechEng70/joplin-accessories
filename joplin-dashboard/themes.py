"""Theme files: validate and load. Pure, no Flask.

A theme is JSON: {"id", "name", "scheme": "light"|"dark", "tokens": {...}}.
Token keys become CSS custom properties (--key). Every value is checked against
a strict pattern for its kind, so a theme file can never inject CSS.
"""

import json
import re
from pathlib import Path

MAX_FILE_BYTES = 200_000

_COLOR = re.compile(
    r"^(#[0-9a-fA-F]{3,4}|#[0-9a-fA-F]{6}|#[0-9a-fA-F]{8}"
    r"|(?:rgb|rgba|hsl|hsla)\(\s*[0-9.]+%?(?:\s*[, ]\s*[0-9.]+%?){2}(?:\s*[,/]\s*[0-9.]+%?)?\s*\))$"
)
_LENGTH = re.compile(r"^(0|[0-9]+(\.[0-9]+)?(px|rem|em))$")
_WEIGHT = re.compile(r"^[1-9]00$")
_FONT = re.compile(r"^[A-Za-z0-9 ,'\"-]{1,200}$")
# Shadow list: "none" or lengths and colors only. No url(), no ; { } : @ \
_SHADOW = re.compile(r"^(none|[0-9a-zA-Z#.,()%\s/-]{1,300})$")
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def _color(v):
    return bool(_COLOR.match(v))


def _length(v):
    return bool(_LENGTH.match(v))


def _weight(v):
    return bool(_WEIGHT.match(v))


def _font(v):
    return bool(_FONT.match(v))


def _shadow(v):
    return bool(_SHADOW.match(v)) and "url" not in v.lower() and "image" not in v.lower()


def _bgmode(v):
    return v in ("solid", "gradient", "glow")


KINDS = {
    "color": _color, "length": _length, "weight": _weight, "font": _font, "shadow": _shadow, "bgmode": _bgmode,
}

_COLORS = (
    "bg panel card ink body mute rule accent accent-ink red amber knob overlay "
    "undo-bg undo-ink undo-hover tag-bg tag-ink note-bg note-ink "
    "header-bg header-ink header-mute header-rule header-btn header-active-bg "
    "header-active-ink header-ok header-bad header-warn "
    "glass-bg glass-border bg-solid bg-grad-a bg-grad-b"
).split()

REQUIRED_TOKENS = {
    **{k: "color" for k in _COLORS},
    "font-text": "font", "font-display": "font", "font-num": "font",
    "display-weight": "weight",
    "radius-panel": "length", "radius-card": "length", "radius-ctl": "length",
    "radius-sm": "length", "radius-chip": "length", "border-w": "length",
    "glass-blur": "length",
    "shadow-card": "shadow", "shadow-panel": "shadow", "shadow-float": "shadow",
    "glow": "shadow",
}


# Optional tokens: glass and glow themes set them, other themes leave them out (the app has fallbacks).
OPTIONAL_TOKENS = {
    "glass-panel": "color", "glass-card": "color", "glass-edge": "color", "glass-shadow": "shadow",
    "glow-base": "color", "glow-1": "color", "glow-2": "color", "glow-3": "color",
    "bg-mode": "bgmode",
    # Header status tiles (Joplin, Sync): tint and text per state. A theme without them gets the dark-header set.
    "st-ok-bg": "color", "st-ok-ink": "color", "st-warn-bg": "color", "st-warn-ink": "color",
    "st-bad-bg": "color", "st-bad-ink": "color",
}


def validate_theme(obj):
    """Return (theme, warnings). theme is None when the file must be skipped.
    Warnings are plain strings; a skipped theme always has at least one."""
    if not isinstance(obj, dict):
        return None, ["not a JSON object"]
    tid, name, scheme, tokens = obj.get("id"), obj.get("name"), obj.get("scheme"), obj.get("tokens")
    problems = []
    if not isinstance(tid, str) or not _ID.match(tid):
        problems.append("id must be lowercase letters, digits and dashes (max 40)")
    if not isinstance(name, str) or not name.strip() or len(name) > 40:
        problems.append("name must be 1 to 40 characters")
    if scheme not in ("light", "dark"):
        problems.append('scheme must be "light" or "dark"')
    if not isinstance(tokens, dict):
        problems.append("tokens must be an object")
        return None, problems
    clean, extra = {}, []
    for key, val in tokens.items():
        kind = REQUIRED_TOKENS.get(key) or OPTIONAL_TOKENS.get(key)
        if kind is None:
            extra.append(f"unknown token ignored: {key}")
        elif not isinstance(val, str) or not KINDS[kind](val.strip()):
            problems.append(f"token {key}: bad {kind} value")
        else:
            clean[key] = val.strip()
    missing = [k for k in REQUIRED_TOKENS if k not in tokens]
    if missing:
        problems.append("missing tokens: " + ", ".join(missing))
    if problems:
        return None, problems
    return {"id": tid, "name": name.strip(), "scheme": scheme, "tokens": clean}, extra


def _read(path):
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("file too large")
    return json.loads(path.read_text(encoding="utf-8"))


def load_themes(builtin_dir, custom_dir):
    """Built-ins first, then valid custom themes. Bad files are skipped and
    reported as [{file, problem}]. Never raises."""
    out, warns, seen = [], [], set()
    for custom, folder in ((False, Path(builtin_dir)), (True, Path(custom_dir))):
        try:
            files = sorted(folder.glob("*.json")) if folder.is_dir() else []
        except OSError:
            files = []
        for f in files:
            try:
                theme, notes = validate_theme(_read(f))
            except (OSError, ValueError, UnicodeDecodeError) as e:
                warns.append({"file": f.name, "problem": f"unreadable: {e}"})
                continue
            if theme is None:
                warns.append({"file": f.name, "problem": "; ".join(notes)})
                continue
            if theme["id"] in seen:
                warns.append({"file": f.name, "problem": f"id {theme['id']} already in use"})
                continue
            seen.add(theme["id"])
            theme["custom"] = custom
            out.append(theme)
            warns.extend({"file": f.name, "problem": n} for n in notes)
    return out, warns


# ── Background images ─────────────────────────────────────────────────────────

MAX_BG_BYTES = 3 * 1024 * 1024
BG_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
BG_NAME_RE = re.compile(r"^bg-[0-9a-f]{16}\.(jpg|png|webp)$")


class BackgroundError(ValueError):
    """Upload is not acceptable. The message is safe to show the user."""


def sniff_image(data):
    """'jpg', 'png', 'webp' or None, from the bytes alone."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def background_name(data):
    """(file name, ext) for acceptable image bytes. The name is a content hash,
    so the same photo uploaded twice is one file and no name comes from the client."""
    import hashlib
    if not data:
        raise BackgroundError("No file received")
    if len(data) > MAX_BG_BYTES:
        raise BackgroundError("Image is too large (max 3 MB)")
    ext = sniff_image(data)
    if ext is None:
        raise BackgroundError("Use a JPG, PNG or WebP image (phone photos in HEIC are not supported)")
    return f"bg-{hashlib.sha256(data).hexdigest()[:16]}.{ext}", ext
