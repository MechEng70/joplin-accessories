"""Branding: dashboard title, subtitle and logo. Pure, no Flask.

Text is stored exactly as typed (only the ends are trimmed) and is always
inserted as text, never as HTML. Logos are checked by magic bytes; SVGs are
rejected, not repaired, if they could run code or load anything external.
"""

import re
import xml.etree.ElementTree as ET

DEFAULT_TITLE = "Joplin tasks"
MAX_TITLE = 40
MAX_SUBTITLE = 60
MAX_LOGO_BYTES = 200 * 1024
LOGO_TYPES = {"png": "image/png", "webp": "image/webp", "svg": "image/svg+xml"}

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class BrandingError(ValueError):
    """Input is not acceptable. The message is safe to show the user."""


def clean_text(value, limit, label):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise BrandingError(f"{label} must be text")
    v = value.strip()
    if _CONTROL.search(v):
        raise BrandingError(f"{label} cannot contain control characters")
    if len(v) > limit:
        raise BrandingError(f"{label} is too long (max {limit} characters)")
    return v


def validate_texts(title, subtitle):
    """(title, subtitle). An empty title means the default; subtitle is optional."""
    t = clean_text(title, MAX_TITLE, "Title") or DEFAULT_TITLE
    return t, clean_text(subtitle, MAX_SUBTITLE, "Subtitle")


# ── Logo ──────────────────────────────────────────────────────────────────────

def sniff_logo(data):
    """'png', 'webp', 'svg' or None, from the bytes alone."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    head = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith((b"<?xml", b"<svg", b"<!--")) and b"<svg" in data[:4096]:
        return "svg"
    return None


_SVG_TAGS = {
    "svg", "g", "path", "circle", "ellipse", "rect", "line", "polyline", "polygon", "defs",
    "lineargradient", "radialgradient", "stop", "clippath", "mask", "title", "desc",
    "text", "tspan", "use", "style", "symbol", "pattern",
}
_BAD_VALUE = re.compile(r"javascript:|data:|vbscript:|expression\(|@import|<script|&#", re.I)
_URL_REF = re.compile(r"url\(\s*(['\"]?)([^)'\"]*)\1\s*\)", re.I)


def _local(name):
    return name.rsplit("}", 1)[-1].lower()


def _check_value(value):
    if _BAD_VALUE.search(value):
        raise BrandingError("The SVG contains active or external content")
    for m in _URL_REF.finditer(value):
        if not m.group(2).startswith("#"):
            raise BrandingError("The SVG refers to an external file")


def check_svg(data):
    """Return data if it is a safe SVG, else raise BrandingError."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise BrandingError("The SVG is not valid UTF-8") from None
    if re.search(r"<!DOCTYPE|<!ENTITY", text, re.I):
        raise BrandingError("The SVG contains a DOCTYPE or entity")
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise BrandingError("The SVG is not valid XML") from None
    if _local(root.tag) != "svg":
        raise BrandingError("The file is not an SVG")
    for el in root.iter():
        tag = el.tag if isinstance(el.tag, str) else ""
        if _local(tag) not in _SVG_TAGS:
            raise BrandingError(f"The SVG uses a tag that is not allowed: {_local(tag)}")
        for name, value in el.attrib.items():
            n = _local(name)
            if n.startswith("on"):
                raise BrandingError("The SVG contains an event handler")
            if n == "href" and not value.startswith("#"):
                raise BrandingError("The SVG refers to an external file")
            _check_value(value)
        if _local(tag) == "style":
            _check_value(el.text or "")
    return data


def validate_logo(data):
    """(ext, bytes) for an acceptable logo. Raises BrandingError."""
    if not data:
        raise BrandingError("No file received")
    if len(data) > MAX_LOGO_BYTES:
        raise BrandingError("Logo is too large (max 200 KB)")
    kind = sniff_logo(data)
    if kind is None:
        raise BrandingError("Logo must be an SVG, PNG or WebP file")
    if kind == "svg":
        check_svg(data)
    return kind, data
